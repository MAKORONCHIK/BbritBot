"""Messages shared by Telegram and the offline demonstration."""
from dataclasses import dataclass

from .course import GOALS, TOPICS, PARTS


@dataclass
class Output:
    text: str
    kind: str = "info"  # info, speech, photo, document
    buttons: tuple = ()
    payload: object = None


def say(text, buttons=()):
    return Output(text, "speech", buttons)


def choose(ru, en, english):
    return en if english else ru


def keyboard(pairs, n=2):
    entries = list(pairs)
    return tuple(entries[j:j+n] for j in range(0, len(entries), n))


def lesson_title(s):
    suffix = " " + s["year"] if s["goal"] == "ege" else ""
    if s["part"] in PARTS:
        suffix += " · " + PARTS[s["part"]]
    return ("Пробник" if s["mock"] else "Практика") + " · " + GOALS[s["goal"]] + suffix + " · " + TOPICS[s["topic"]][0]


def prompt_outputs(task, mock=False):
    items = []
    if task.get("note"):
        items.append(Output(task["note"]))
    if task.get("photo"):
        items.append(Output(task["photo"], "photo", payload=task["scenes"]))
    if task.get("card"):
        items.append(Output(task["card"]))
    if task["part"] == "drill" and task.get("clue"):
        items.append(Output("💡 " + task["clue"]))
    buttons = [("Повторить", "/repeat"), ("Завершить", "/finish")]
    if not mock:
        buttons.insert(1, ("Пропустить", "/skip"))
    items.append(say(task["prompt"], (buttons,)))
    return items


def feedback(review, english, duration, task, had_voice):
    def tr(ru, en):
        return choose(ru, en, english)
    rows = []
    kinds = {"grammar": tr("Грамматика", "Grammar"), "lexis": tr("Лексика", "Vocabulary"),
             "pronunciation": tr("Произношение", "Pronunciation")}
    if review.errors:
        for i, err in enumerate(review.errors, 1):
            rows.append(f"{i}. {kinds[err.kind]} · {err.skill_label}\n"
                        f"«{err.before}» → {err.after}\n{err.why}\n"
                        f"{tr('Пример', 'Example')} · {err.example}")
    else:
        rows.append(tr("Языковых ошибок не найдено.", "No language errors detected."))
        if review.upgrade_en:
            rows.append(tr("Более сложный вариант", "An alternative") + " · " + review.upgrade_en)
    if review.content:
        rows.append(review.content)
    if had_voice and review.sound == "absent":
        rows.append(tr("Аудио недоступно для анализа. Проверен только текст. Для проверки произношения повторите фразу голосом.",
                       "Audio was unavailable. Only the text was checked. Record the phrase again for pronunciation feedback."))
    elif review.sound == "unclear":
        rows.append(tr("Не удалось надёжно оценить звучание. Повторите фразу голосом.",
                       "The audio was unclear. Please record the phrase again.") + " " + review.sound_note)
    elif review.sound == "clear" and review.sound_note:
        rows.append("🎙 " + review.sound_note)
    if task.get("seconds") and duration:
        target = task["seconds"]
        timing = f"{duration} / {target} " + tr("с", "s")
        if duration > target:
            timing += tr(" · Дольше ориентира", " · Over target")
        elif task["part"] == "i2" and duration < 60:
            timing += tr(" · Попробуйте говорить хотя бы минуту", " · Aim for at least a minute")
        rows.append("⏱ " + timing)
    return "\n\n".join(rows)


def short_summary(s, skills, english):
    def tr(ru, en):
        return choose(ru, en, english)
    head = tr("Итог занятия", "Lesson summary")
    lines = [head + " · " + TOPICS[s["topic"]][0],
             tr("Ответов", "Answers") + f" — {s['answered']}  ·  " +
             tr("Упражнений выполнено", "Exercises passed") + f" — {s['passed']}"]
    if s["skipped"]:
        lines.append(tr("Пропущено", "Skipped") + f" — {s['skipped']}")
    if s["strengths"]:
        lines.append(tr("Получилось", "Strength") + " · " + s["strengths"][-1])
    keys = sorted(s["seen"], key=lambda k: (skills[k]["mastered"], -s["seen"][k], -skills[k]["count"]))
    if keys:
        lines.append(tr("Стоит повторить", "Review") + " · " +
                     ", ".join(skills[k]["issue"]["skill_label"] for k in keys[:3]))
        lines.append(tr("Следующая разминка", "Next warm-up") + " · " +
                     skills[keys[0]]["issue"]["later_en"])
    elif s["answered"]:
        lines.append(tr("Следующая разминка · Перескажите последний ответ с конкретным примером.",
                        "Next warm-up · Retell your last answer with a specific example."))
    if s["mock"]:
        lines.append(tr("Тренировочный разбор. Официальная оценка не выставляется.",
                        "Practice feedback only. No official score."))
    return "\n\n".join(lines)
