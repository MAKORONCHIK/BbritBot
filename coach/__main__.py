import argparse
import asyncio
import logging
import os
import time
from contextlib import suppress

import httpx

from .app import Bot
from .audio import ServiceError, Speech
from .config import Config
from .course import photo_path, SETS, TOPICS
from .menu import COMMANDS
from .storage import Storage
from .telegram import Telegram, TelegramError
from .tutor import Tutor


async def housekeeping(bot):
    while True:
        now = int(time.time())
        bot.records.clean(now)
        bot.db.clean(now)
        await asyncio.sleep(10)


async def probe(bot):
    print("1/4 · Telegram getMe")
    me = await bot.tg.api("getMe")
    print("@" + me["username"])
    print("2/4 · Azure Speech, синтез OGG/Opus")
    recording = await bot.speech.speak("I went to the park on Saturday.", "normal")
    print("3/4 · OpenAI, распознавание")
    text = await bot.speech.transcribe(recording)
    print("Получено — " + text)
    if not {"went", "park"}.issubset(text.lower().replace(".", "").split()):
        raise ServiceError("probe.transcript")
    print("4/4 · OpenAI, анализ текста и звука")
    payload = {"level": "B1", "task": {"part": "free", "prompt": "Where did you go?"},
               "current_drill": None, "feedback_language": "Russian", "mock": False,
               "confirmed_answer": text, "known_skills": {}, "recent_dialogue": []}
    await bot.lessons.tutor.assess(payload, None)
    review = await bot.lessons.tutor.assess(payload, recording)
    if review.sound != "clear":
        raise ServiceError("probe.audio_unconfirmed")
    print("Сервисы ответили. Для проверки доставки напишите боту /start.")


async def safe_handle(bot, raw):
    try:
        await bot.handle(raw)
    except TelegramError as exc:
        logging.warning("Не удалось доставить ответ (%d). Текущий шаг доступен в /resume.", exc.status)
    except Exception as exc:
        # Never log user data, URLs, payloads, secrets, or exception messages.
        logging.error("Сбой обработки обновления %s (%s)", raw.get("update_id"), type(exc).__name__)


async def serve(bot):
    me = await bot.tg.api("getMe")
    if (await bot.tg.api("getWebhookInfo")).get("url"):
        raise SystemExit("Для этого токена настроен webhook. Используйте отдельного бота для long polling.")
    await bot.tg.api("setMyCommands", {"commands": [
        {"command": k, "description": v} for k, v in COMMANDS.items()]})
    logging.info("Бот @%s запущен", me["username"])
    if not bot.cfg.allowed and not bot.cfg.public:
        logging.info("Личный режим. Получите свой /id, задайте ALLOWED_USER_IDS и перезапустите бота.")
    cleaner = asyncio.create_task(housekeeping(bot))
    offset, delay = 0, 1
    try:
        while True:
            try:
                updates = await bot.tg.api("getUpdates", {
                    "offset": offset, "limit": 16, "timeout": 25,
                    "allowed_updates": ["message", "callback_query"]})
            except TelegramError as exc:
                if exc.status in (401, 404, 409):
                    raise SystemExit("Проверьте токен и убедитесь, что запущен один экземпляр бота.")
                logging.warning("Telegram временно недоступен. Повтор через %d с.", delay)
                await asyncio.sleep(delay)
                delay = min(delay*2, 30)
                continue
            delay = 1
            if updates:
                # Serialise by chat, including slow acknowledgements, preserve received order.
                groups = {}
                for raw in updates:
                    cb = raw.get("callback_query", {})
                    uid = (cb or raw.get("message", {})).get("from", {}).get("id", 0)
                    groups.setdefault(uid, []).append(raw)

                async def sequence(batch):
                    for raw in batch:
                        await safe_handle(bot, raw)

                await asyncio.gather(*(sequence(group) for group in groups.values()))
                offset = updates[-1]["update_id"] + 1
    finally:
        cleaner.cancel()
        with suppress(asyncio.CancelledError):
            await cleaner


async def run(args):
    cfg = Config.load()
    db = Storage(cfg.db)
    try:
        if args.check:
            print(f"Настройки и SQLite доступны. Тем — {len(TOPICS)}. "
                  f"Иллюстраций — {sum(bool(photo_path(v['photo'])) for v in SETS)}.")
            return
        async with httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout, connect=10), trust_env=False) as http:
            bot = Bot(cfg, db, Telegram(cfg, http), Speech(cfg, http), Tutor(cfg, http))
            if args.probe:
                await probe(bot)
            else:
                await serve(bot)
    finally:
        db.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="English Coach")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Проверить настройки и SQLite без сети")
    group.add_argument("--probe", action="store_true", help="Реальные запросы к API, могут тарифицироваться")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        pass
    except (ValueError, ServiceError) as exc:
        raise SystemExit(f"Остановка · {exc}") from None


if __name__ == "__main__":
    main()
