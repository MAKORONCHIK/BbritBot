"""python -m demo. No tokens, network, microphones, or real student data."""
import asyncio

from .fixtures import Sandbox, LINES, CORRECT


async def replay():
    s = Sandbox()
    try:
        print("ЛОКАЛЬНАЯ ДЕМОНСТРАЦИЯ · Вместо сетевых API используются контрольные ответы.")
        print("Звучат готовые примеры голоса. Расшифровка ученика задана сценарием.")
        await s.configure()
        for label, kwargs in [
            ("Начинаем занятие", dict(text="/practice free")),
            ("Входящее голосовое · тестовое событие", dict(voice=True)),
            ("Ученик подтверждает расшифровку", dict(text="/confirm", cb=True)),
            ("Ученик · " + CORRECT, dict(text=CORRECT)),
            ("Следующий день · перезапуск, /resume", dict(text="/resume")),
        ]:
            if kwargs.get("text") == "/resume":
                s.now += 86400
                s.restart()
            print("\n" + label)
            for method, data in await s.send(**kwargs):
                if method == "sendVoice":
                    print("  → sendVoice · OGG/Opus передан тестовому транспорту")
                if method == "sendMessage":
                    print("  → " + data["text"].replace("\n", "\n    "))
        a = s.db.load(101)
        turns = s.db.turns(101, a.lesson["id"])
        assert [x[0] for x in s.ssml] == LINES + [LINES[-1]]
        assert len(turns) == 2 and turns[1]["outcome"] == "passed"
        assert a.skills["grammar.past_simple"]["success"] == 1
        print("\nПроверка пройдена. Ответ и успешная отработка восстановлены из SQLite.")
    finally:
        await s.close()


if __name__ == "__main__":
    asyncio.run(replay())
