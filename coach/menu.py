"""Text commands and the equivalent inline buttons."""
from datetime import datetime, timezone
import io
import json
import zipfile

from .course import GOALS, LEVELS, PARTS, TOPICS, YEARS
from .messages import Output, keyboard, lesson_title


def labels(items):
    return {x: x for x in items}


SETTINGS = {
    "level": ("Уровень английского", labels(LEVELS)),
    "goal": ("Цель", GOALS),
    "year": ("Год ЕГЭ", labels(YEARS)),
    "minutes": ("Длительность практики", {x: x+" мин" for x in ("5", "10", "15", "20", "30", "45")}),
    "lang": ("Язык объяснений", {"ru": "Русский", "en": "English"}),
    "topic": ("Тема беседы", {key: values[0] for key, values in TOPICS.items()}),
    "speed": ("Темп голоса", {"slow": "Медленнее · 0,8×", "normal": "Обычный · 1×", "fast": "Быстрее · 1,15×"}),
    "output": ("Ответ бота", {"voice": "Голос + текст", "text": "Только текст"}),
}
COMMANDS = {
    "start": "Главное меню", "practice": "Начать практику", "mock": "Пробный ЕГЭ или IELTS",
    "resume": "Продолжить занятие", "review": "Повторить ошибки", "settings": "Уровень, тема, голос и другие настройки",
    "confirm": "Подтвердить расшифровку", "edit": "Исправить расшифровку", "cancel": "Отменить ввод или удаление",
    "repeat": "Повторить текущее задание", "skip": "Пропустить задание в практике",
    "finish": "Завершить занятие с итогом", "history": "Прошлые занятия", "progress": "Навыки и повторения",
    "export": "Скачать свои данные", "delete": "Удалить свой профиль и историю",
    "privacy": "Обработка данных", "id": "Мой числовой Telegram ID", "help": "Список команд",
}
HELP = "\n".join(f"/{cmd} — {label}" for cmd, label in COMMANDS.items()) + """
    
С клавиатуры подойдут /practice free, /practice ege e3, /practice ielts i2, /mock ege, /mock ielts и /lesson ID.
Настройки меняются также через /set level B1, /set goal mix, /set year 2027, /set minutes 15, /set lang ru, /set topic travel, /set speed slow, /set output voice.
Новая практика или пробник завершает открытый урок с сохранением результатов. Кнопка «Продолжить» возвращает к текущему заданию."""


def missing(p):
    for k in ("level", "goal", "year", "minutes", "lang"):
        if k == "year" and p.get("goal") not in {"ege", "mix"}:
            continue
        if p.get(k) not in SETTINGS[k][1]:
            return k


def select(key, p):
    title, options = SETTINGS[key]
    return Output(title, buttons=keyboard(
        (("✓ " if p.get(key) == val else "") + label, f"/set {key} {val}")
        for val, label in options.items()))


def settings(p):
    pairs = [(f"{title} · {options.get(p.get(k), '—')}", "/option " + k)
             for k, (title, options) in SETTINGS.items()]
    return Output("Голос, темп и язык объяснений меняются сразу. Для новой темы, уровня и режима начните урок.",
                  buttons=keyboard(pairs+[("Назад", "/start")], 1))


def main_menu(a):
    p = a.profile
    title = f"{p['level']} · {GOALS[p['goal']]} · {TOPICS[p['topic']][0]} · {p['minutes']} мин"
    if a.lesson:
        title += "\nОткрыто занятие · " + lesson_title(a.lesson)
    return Output(title+"\n\nОтвечайте голосом или текстом на английском.",
                  buttons=keyboard([("▶ Продолжить", "/resume"), ("Практика", "/practice"),
                                    ("Пробный экзамен", "/mock"), ("Мои ошибки", "/review"),
                                    ("Темы", "/option topic"), ("Настройки", "/settings"),
                                    ("История", "/history"), ("Прогресс", "/progress")]))


def choose_mode(p, mock):
    options = [("ЕГЭ", "/mock ege"), ("IELTS", "/mock ielts")] if mock else [
        (("✓ " if p["goal"] == goal else "") + label, f"/practice {goal}") for goal, label in GOALS.items()]
    return Output(("Пробный экзамен · Разбор в конце блока" if mock else
                   "Практика · Обратная связь после каждого ответа") +
                  "\nЗапуск нового занятия завершит открытое.", buttons=keyboard(options+[("В меню", "/start")]))


def sections(goal):
    options = [("Весь блок", f"/practice {goal} all")]
    options += [(f"{k[1]} · {label}", f"/practice {goal} {k}") for k, label in PARTS.items() if k[0] == goal[0]]
    return Output("Какую часть отработаем?", buttons=keyboard(options, 2))


def draft(pending):
    code = pending["code"]
    return Output("Распознано · Проверьте текст перед разбором\n\n" + pending["text"],
                  buttons=keyboard([("✓ Верно", "/confirm "+code), ("Изменить", "/edit "+code),
                                    ("Записать заново", "/cancel "+code)]))


def date(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d.%m.%Y %H:%M UTC")


def history(db, a, offset):
    items = db.history(a.uid, 9, offset)
    links = [(f"{date(s['started'])} · {lesson_title(s)}", "/lesson "+s["id"]) for s in items[:8]]
    if offset:
        links.append(("← Новее", f"/history {max(0,offset-8)}"))
    if len(items) > 8:
        links.append(("Раньше →", f"/history {offset+8}"))
    return Output("История занятий" if links else "История пока пуста.", buttons=keyboard(links, 1))


def lesson_page(db, a, sid, start):
    s = db.get_lesson(a.uid, sid)
    if not s:
        return Output("Занятие не найдено.")
    turns = db.turns(a.uid, sid)
    rows = [date(s["started"]) + "\n" + lesson_title(s)]
    for t in turns[start:start+3]:
        rows.append(f"#{t['seq']} · {t['task']['prompt']}\nВы · {t['answer'] or 'пропуск'}")
        if t["reaction"]:
            rows.append(t["reaction"])
        if not s["mock"] or s.get("ended"):
            rows.append(t["feedback"])
            if t["next_drill"]:
                rows.append("🎯 " + t["next_drill"]["prompt"])
            if t["outcome"] in ("passed", "retry"):
                rows.append("✓ Выполнено" if t["outcome"] == "passed" else "Нужно повторить")
    links = []
    if start:
        links.append(("← Назад", f"/lesson {sid} {max(0,start-3)}"))
    if start+3 < len(turns):
        links.append(("Дальше →", f"/lesson {sid} {start+3}"))
    elif s.get("summary"):
        rows.append(s["summary"])
    if not s.get("ended"):
        links.append(("Продолжить", "/resume"))
    return Output("\n\n".join(rows), buttons=keyboard(links+[("История", "/history")]))


def progress(a):
    rows = ["Прогресс · Три успешные отработки подряд отмечают навык как освоенный."]
    for skill in sorted(a.skills.values(), key=lambda x: -x["count"]):
        label = "✓" if skill["mastered"] else "○"
        rows.append(f"{label} {skill['issue']['skill_label']} · ошибок {skill['count']}, "
                    f"успехов подряд {skill['streak']}")
    if not a.skills:
        rows.append("Пока нет сохранённых ошибок.")
    return Output("\n\n".join(rows), buttons=keyboard([("Повторить", "/review"), ("Меню", "/start")]))


def export_file(db, a):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("history.json", json.dumps(db.export(a), ensure_ascii=False, indent=2))
    return Output("english-history.zip", "document", payload=buf.getvalue())
