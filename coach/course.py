"""Original prompts, with a fixed exam sequence and flexible practice."""
import json
from pathlib import Path
from .config import ROOT

DATA = ROOT / "materials"
PHOTOS = DATA / "photos"
TOPICS = json.loads((DATA / "topics.json").read_text(encoding="utf-8"))
SETS = json.loads((DATA / "ege.json").read_text(encoding="utf-8"))
YEARS = ("2027", "2026")  # Same speaking format. See materials/SOURCES.md.
GOALS = {"free": "Свободная речь", "ege": "ЕГЭ", "ielts": "IELTS", "mix": "Смешанный"}
PARTS = {"e1": "Чтение", "e2": "Вопросы", "e3": "Интервью", "e4": "Проект",
         "i1": "Интервью", "i2": "Карточка", "i3": "Дискуссия"}
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")


def task(part, prompt, note="", card="", seconds=0, **extra):
    return dict(part=part, prompt=prompt, note=note, card=card, seconds=seconds, **extra)


def ege_block(topic, year, variant):
    if year not in YEARS:
        raise ValueError("Год ЕГЭ не поддерживается")
    material = SETS[variant % len(SETS)]
    tests = [task("e1", "Read the passage aloud when you are ready.",
                  "ЕГЭ 1 · Подготовка 90 с, чтение до 90 с. Пришлите голосовое.",
                  material["reading"], 90, voice_only=True)]
    card = material["advert"] + "\n\n" + "\n".join(f"{n}. {c}" for n, c in enumerate(material["cues"], 1))
    for n, cue in enumerate(material["cues"], 1):
        article = "" if cue.startswith("discounts") else "the "
        tests.append(task("e2", f"Ask a direct question about {article}{cue}.",
                          f"ЕГЭ 2 · Вопрос {n}/4 · 90 с на подготовку ко всему заданию, до 20 с на вопрос.",
                          card, 20, cue=cue))
    for n, q in enumerate(TOPICS[topic][1:6], 1):
        tests.append(task("e3", q, f"ЕГЭ 3 · Интервью {n}/5 · 2–3 фразы, до 40 с.", seconds=40))
    tests.append(task(
        "e4", "Leave a voice message for your project partner. Follow the four points on the card.",
        "ЕГЭ 4 · Подготовка 2 мин 30 с, ответ до 3 минут, 12–15 фраз.",
        f"Project — {material['title']}\n"
        "You have found two photos but cannot send them to your friend. In one message,\n"
        "1. Explain your choice by describing both photos and pointing out their differences.\n"
        "2. Give one or two advantages of each option.\n"
        "3. Give one or two disadvantages of each option.\n"
        "4. Say which option you prefer and give your reasons.", 180,
        photo=material["photo"], scenes=material["scenes"]))
    return tests


def ielts_block(topic, variant):
    items = TOPICS[topic]
    topics = list(TOPICS)
    other = TOPICS[topics[(topics.index(topic)+1+variant % (len(topics)-1)) % len(topics)]]
    questions = items[1:4] + other[1:4]
    first = [task("i1", q, f"IELTS Part 1 · {n}/6 · Ориентир на всю часть 4–5 мин.")
             for n, q in enumerate(questions, 1)]
    card = items[6] + "\n\nYou should say\n" + "\n".join("• " + s for s in items[7:10])
    card += "\nand explain " + items[10] + "."
    middle = [task("i2", "Take a minute to prepare, then speak about the topic on your card.",
                   "IELTS Part 2 · Подготовка 1 мин, монолог 1–2 мин.", card, 120),
              task("i2", "Would you recommend a similar experience to someone else?",
                   "IELTS Part 2 · Короткое уточнение", context=card)]
    last = [task("i3", q, f"IELTS Part 3 · {n}/4 · Ориентир на всю часть 4–5 мин.",
                 context=items[6]) for n, q in enumerate(items[11:], 1)]
    return first + middle + last


def build_plan(profile, goal, part, variant, mock=False):
    key, year = profile["topic"], profile["year"]
    # Preserve the interview topic. The other EGE sections use complete, rotating sets.
    ege = ege_block(key, year, variant + int(key in {"friends", "hobbies", "nature", "culture", "health"}))
    ielts = ielts_block(key, variant)
    if goal in {"ege", "ielts"}:
        items = ege if goal == "ege" else ielts
        if part != "all":
            items = [i for i in items if i["part"] == part]
        if not items:
            raise ValueError("Нет заданий для выбранного раздела")
        if not mock:
            for i in items:
                i["adaptive"] = i["part"] in {"i1", "i3", "e3"}
        return items
    if goal == "mix":
        return [ege[5], ielts[1], ege[1], ielts[6], ielts[8], ege[0], ege[-1]]
    prompt = TOPICS[key][1 + variant % 5]
    return [task("free", prompt, "Свободная речь · " + TOPICS[key][0], adaptive=True)]


def photo_path(name):
    if name and Path(name).name == name:
        path = PHOTOS / name
        if path.is_file() and path.stat().st_size <= 10_000_000:
            return path
    return None
