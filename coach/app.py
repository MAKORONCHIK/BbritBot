"""Private-chat routing. One lock per user stripe, one atomic commit per update."""
import asyncio
import logging
import secrets
import time
from contextlib import suppress

from . import menu
from .audio import Recordings, ServiceError
from .course import GOALS, PARTS
from .lesson import Lessons, current
from .messages import Output, keyboard, prompt_outputs
from .telegram import Event, TelegramError

log = logging.getLogger(__name__)


def parse(text):
    if not text.startswith("/"):
        return "", []
    cmd, *args = text.split()
    return cmd.split("@", 1)[0].lower(), args


def offset(args, i):
    if len(args) > i and args[i].isascii() and args[i].isdigit() and len(args[i]) < 8:
        return int(args[i])
    return 0


class Bot:
    def __init__(self, cfg, db, tg, speech, tutor, clock=time.time):
        self.cfg, self.db, self.tg, self.speech = cfg, db, tg, speech
        self.clock = clock
        self.lessons = Lessons(db, tutor)
        self.records = Recordings(cfg)
        self.locks = [asyncio.Lock() for _ in range(128)]
        self.limit = asyncio.Semaphore(8)

    async def handle(self, update):
        ev = Event.parse(update)
        if not ev:
            return
        if ev.callback:
            with suppress(TelegramError):
                await self.tg.api("answerCallbackQuery", {"callback_query_id": ev.callback})
        async with self.locks[ev.uid % len(self.locks)], self.limit:
            if self.db.processed(ev.uid, ev.update, ev.key):
                return
            cmd, args = parse(ev.text)
            if cmd == "/id":
                await self.tg.text(ev.uid, f"Ваш Telegram ID — {ev.uid}")
                return
            if not self.cfg.public and ev.uid not in self.cfg.allowed:
                await self.tg.text(ev.uid, "Это частный бот. Узнайте свой номер через /id и "
                                   "попросите владельца добавить его в список доступа.")
                return
            now = int(self.clock())
            a = self.db.load(ev.uid)
            costly = cmd in ("", "/confirm", "/astext", "/resume", "/practice", "/mock", "/repeat", "/review", "/skip")
            if costly and self.db.count_recent(a.uid, now) >= self.cfg.limit:
                result = [Output("Часовой лимит исчерпан. Возвращайтесь позже. История доступна через /history.")]
                costly = False
            else:
                try:
                    result = await self.route(a, ev, cmd, args, now)
                except ServiceError as exc:
                    log.warning("Assessment unavailable (%s)", str(exc))
                    a = self.db.load(ev.uid)
                    result = [Output("Сейчас не удалось проверить ответ. Прогресс сохранён. " +
                                     ("Нажмите /confirm ещё раз или запишите заново через /cancel."
                                      if a.pending else "Пришлите ответ ещё раз."))]
            self.db.commit(a, ev.update, ev.key, now, costly)
            if not a.pending or a.remove:
                self.records.drop(a.uid)
            await self.tg.deliver(a.uid, result, a.profile, self.speech)

    async def route(self, a, ev, cmd, args, now):
        p = a.profile
        arg = args[0] if args else ""
        if cmd == "/erase":
            if a.delete_code and secrets.compare_digest(a.delete_code.encode(), arg.encode()):
                a.remove = True
                return [Output("Профиль и история удалены из базы бота. Переписку в Telegram можно удалить в самом чате.")]
            return [Output("Подтверждение устарело. Для удаления используйте /delete.")]
        a.delete_code = ""
        if cmd == "/delete":
            a.delete_code = secrets.token_hex(5)
            return [Output("Удалить профиль, занятия и прогресс из базы бота? Восстановить их через бота нельзя.",
                           buttons=keyboard([("Удалить всё", "/erase "+a.delete_code), ("Оставить", "/start")]))]
        if cmd == "/help":
            return [Output(menu.HELP)]
        if cmd == "/privacy":
            return [Output(
                "Бот сохраняет профиль и переписку в своей базе до /delete. Незавершённая расшифровка хранится "
                "до её замены или отмены. /export выгружает ваши данные. Аудио для проверки хранится в памяти "
                f"до разбора, не более {self.cfg.ttl//60} мин. Запись и учебный контекст передаются OpenAI, "
                "английские реплики для озвучки — Azure Speech. Голос синтезирован. Сообщения и записи "
                "в Telegram и у поставщиков услуг обрабатываются по их собственным правилам.")]
        if cmd == "/history":
            return [menu.history(self.db, a, offset(args, 0))]
        if cmd == "/lesson":
            return [menu.lesson_page(self.db, a, arg, offset(args, 1))]
        if cmd == "/export":
            return [menu.export_file(self.db, a)]
        if cmd == "/set":
            if len(args) != 2 or arg not in menu.SETTINGS or args[1] not in menu.SETTINGS[arg][1]:
                return [Output("Проверьте значение. Все варианты доступны через /settings.")]
            p[arg] = args[1]
            if arg == "goal" and args[1] in ("ege", "mix") and not p.get("configured"):
                p.pop("year", None)
            if not menu.missing(p) and not p.get("configured"):
                p.setdefault("year", "2027")
                p["configured"] = True
                return [menu.main_menu(a)]
            if p.get("configured"):
                return [menu.settings(p)]
        need = menu.missing(p)
        if need:
            intro = []
            if cmd != "/set":
                intro = [Output("Привет! Я помогу подготовиться к устному английскому. "
                                "Отвечайте голосом или текстом. Голос преподавателя синтезирован. "
                                "Как хранится история — /privacy. Сначала настроим занятия.")]
            return intro+[menu.select(need, p)]
        if cmd == "/option" and arg in menu.SETTINGS:
            return [menu.select(arg, p)]
        if cmd == "/settings":
            return [menu.settings(p)]
        if cmd == "/start":
            return [menu.main_menu(a)]
        if cmd == "/progress":
            if a.lesson and a.lesson["mock"]:
                return [Output("Разбор текущего пробника появится после /finish.")]
            return [menu.progress(a)]
        if cmd == "/finish":
            return self.lessons.finish(a, now)
        if cmd in ("/mock", "/practice", "/review"):
            if a.pending:
                return [Output("Сначала подтвердите расшифровку или отмените её через /cancel."), menu.draft(a.pending)]
            if cmd == "/review":
                if not a.skills:
                    return [Output("Пока нет сохранённых ошибок. Начните через /practice.")]
                return self.lessons.start(a, now, "free", review=True)
            mock = cmd == "/mock"
            if arg not in GOALS or (mock and arg not in ("ege", "ielts")):
                return [menu.choose_mode(p, mock)]
            if not mock and arg in ("ege", "ielts") and len(args) == 1:
                return [menu.sections(arg)]
            part = args[1] if len(args) > 1 and not mock else "all"
            if part != "all" and (part not in PARTS or part[0] != arg[0]):
                return [menu.choose_mode(p, mock)]
            return self.lessons.start(a, now, arg, part, mock)
        if cmd == "/resume" and not a.lesson:
            return self.lessons.start(a, now, p["goal"])
        if not a.lesson:
            return [menu.main_menu(a)]
        if cmd in ("/cancel", "/confirm", "/edit", "/astext") and arg:
            if not a.pending or arg != a.pending["code"]:
                return [Output("Эта кнопка относится к старой записи. /resume покажет текущий шаг.")]
        if cmd == "/cancel":
            a.pending = None
            return [Output("Можно отправить новый ответ. /repeat повторит задание.")]
        if cmd in ("/resume", "/repeat"):
            a.lesson["last"] = now
            if a.pending and cmd == "/resume":
                return [menu.draft(a.pending)]
            return prompt_outputs(current(a.lesson), a.lesson["mock"])
        if cmd == "/skip":
            a.pending = None
            return self.lessons.skip(a, now)
        if cmd == "/edit":
            if not a.pending:
                return [Output("Нет записи для редактирования.")]
            a.pending["editing"] = True
            return [Output("Пришлите исправленную расшифровку целиком одним текстовым сообщением.")]
        if cmd in ("/confirm", "/astext"):
            if not a.pending:
                return [Output("Нет записи для подтверждения. /repeat повторит задание.")]
            d = a.pending
            audio = self.records.get(a.uid, d["code"], now) if cmd == "/confirm" else None
            if not audio and current(a.lesson).get("voice_only"):
                a.pending = None
                return [Output("Срок хранения аудио истёк. Для этого задания запишите ответ заново "
                               "или выберите другое задание через /practice.")]
            answer = await self.lessons.answer(a, now, d["text"], "edited_voice" if d["edited"] else "voice",
                                               audio, d["duration"])
            if not d.pop("unclear", False):
                a.pending = None
            return answer
        if cmd:
            return [Output("Посмотрите список команд через /help.")]
        if ev.audio:
            try:
                recording = await self.tg.download(ev.audio)
                transcript = await self.speech.transcribe(recording)
            except ServiceError as exc:
                log.warning("Voice input failed (%s)", str(exc))
                return [Output("Не удалось прочитать запись. Попробуйте ещё раз в тихом месте "
                               f"или ответьте текстом. Лимит {self.cfg.max_seconds} с и "
                               f"{self.cfg.max_bytes//1024**2} МБ. Для чтения вслух нужна запись.")]
            code = secrets.token_hex(6)
            a.pending = dict(code=code, text=transcript, edited=False, editing=False,
                             duration=ev.audio["duration"], at=now)
            self.records.put(a.uid, code, int(self.clock()), recording)
            return [menu.draft(a.pending)]
        if not ev.text or len(ev.text) > 4000:
            return [Output("Пришлите голосовое сообщение или текст до 4000 знаков.")]
        if a.pending:
            if a.pending["editing"]:
                a.pending.update(text=ev.text, editing=False, edited=True)
                # Revoke buttons attached to the original draft.
                old_code = a.pending["code"]
                a.pending["code"] = secrets.token_hex(6)
                self.records.rekey(a.uid, old_code, a.pending["code"], now)
            return [menu.draft(a.pending)]
        return await self.lessons.answer(a, now, ev.text, "text")
