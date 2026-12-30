"""State machine for a practice question, targeted drill, retry and mock blocks."""
from .audio import ServiceError
from .course import TOPICS, LEVELS, build_plan, task
from .messages import Output, say, keyboard, feedback, short_summary, prompt_outputs, lesson_title


def current(s):
    return s["drill"] or s["plan"][s["position"]]


def key_for(e):
    return e.kind + "." + e.skill


def drill(skill, later=False):
    e = skill["issue"]
    return task("drill", e["later_en"] if later else e["drill_en"],
                ("🔁 Повторение · " if later else "🎯 Отработка · ") + e["skill_label"],
                kind=e["kind"], target=e["kind"]+"."+e["skill"], source=skill["source"],
                example=e["example"], answer_model=e["after"], attempt=1,
                clue="" if later else e["hint"], voice_only=e["kind"] == "pronunciation")


def due_skills(a, now, force=False):
    choices = [x for x in a.skills.values() if force or (not x["mastered"] and x["due"] <= now)]
    return sorted(choices, key=lambda x: (x["mastered"], x["due"] > now, -x["count"], x["due"]))


def remember(a, s, review, now):
    for e in reversed(review.errors):
        key = key_for(e)
        skill = a.skills.setdefault(key, {"count": 0, "streak": 0, "success": 0})
        skill.update(issue=e.model_dump(), count=skill["count"]+1, streak=0, mastered=False,
                     due=now+86400, source=[s["id"], s["counter"]])
        s["seen"][key] = s["seen"].get(key, 0) + 1
    if review.strength:
        s["strengths"] = (s["strengths"] + [review.strength])[-3:]


def advance(s, next_en=""):
    idx = s["position"]
    if s["goal"] == "free":
        options = TOPICS[s["topic"]][1:6]
        new = next_en or options[s["answered"] % len(options)]
        if new == s["plan"][idx]["prompt"]:
            new = options[(options.index(new)+1) % len(options)] if new in options else options[0]
        s["plan"][idx] = task("free", new, "Свободная речь · " + TOPICS[s["topic"]][0], adaptive=True)
    else:
        s["position"] += 1
        if s["position"] < len(s["plan"]):
            item = s["plan"][s["position"]]
            if next_en and item.get("adaptive"):
                item["prompt"] = next_en


def next_seed(s):
    if s["goal"] == "free":
        return TOPICS[s["topic"]][0]
    idx = s["position"] + (0 if s["drill"] else 1)
    if idx < len(s["plan"]) and s["plan"][idx].get("adaptive"):
        return s["plan"][idx]["prompt"]
    return ""


def log_turn(a, s, now, entry):
    s["counter"] += 1
    a.turns.append(dict(lesson_id=s["id"], seq=s["counter"], at=now, **entry))


class Lessons:
    def __init__(self, db, tutor):
        self.db = db
        self.tutor = tutor

    def start(self, a, now, goal, part="all", mock=False, review=False):
        result = []
        if a.lesson:
            result.extend(self.finish(a, now, closing=True))
        variant = a.profile.get("variant", 0)
        plan = build_plan(a.profile, goal, part, variant, mock)
        a.begin(now, goal, part, mock, plan)
        s = a.lesson
        a.profile["variant"] = variant + 1
        description = lesson_title(s)
        if goal != "free":
            description += "\nАвторские задания по формату экзамена."
        if mock:
            description += "\nРазбор после блока. Следите за временем подготовки самостоятельно."
        else:
            description += f"\nЦель — {a.profile['minutes']} мин практики. /finish подведёт итог."
            due = due_skills(a, now, force=review)
            if due:
                s["drill"] = drill(due[0], later=True)
        if goal in {"ege", "mix"} and any(i["part"] == "e3" for i in plan):
            description += "\nВыбранная тема относится к интервью. Чтение, реклама и проект идут по комплекту."
        result.append(Output(description))
        return result + prompt_outputs(current(s), mock)

    def finish(self, a, now, closing=False):
        s = a.lesson
        if not s:
            return [Output("Активного занятия нет. /practice начнёт новое.")]
        english = a.profile["lang"] == "en"
        summary = short_summary(s, a.skills, english)
        result = []
        if s["mock"] and s["counter"]:
            result.append(say("That completes the test. Let's go through your answers."))
            turns = self.db.turns(a.uid, s["id"]) + [t for t in a.turns if t["lesson_id"] == s["id"]]
            entries = []
            for t in turns:
                entries.append(f"#{t['seq']} · {t['task']['prompt']}\n{t['answer']}\n\n{t['feedback']}")
            result.append(Output("\n\n────────\n\n".join(entries)))
        elif not closing and s["counter"]:
            result.append(say("Let's pause here. You can come back for another round of practice."))
        buttons = () if closing else keyboard([("Ещё урок", "/practice"), ("Мои ошибки", "/review"),
                                                ("Прогресс", "/progress"), ("История", "/history")])
        result.append(Output(summary, buttons=buttons))
        a.close(summary, now)
        return result

    def skip(self, a, now):
        s = a.lesson
        if s["mock"]:
            return [Output("В пробнике ответьте на задание или завершите блок командой /finish.")]
        item = current(s)
        log_turn(a, s, now, dict(task=item, answer="", source="skip", feedback="Пропуск",
                                  outcome="skipped", reaction="", review=None, next_drill=None))
        s["skipped"] += 1
        if s["drill"]:
            s["drill"] = None
        else:
            advance(s)
        return self._next(a, now)

    def _next(self, a, now):
        s = a.lesson
        if not s["drill"]:
            if s["position"] >= len(s["plan"]):
                return self.finish(a, now)
            if not s["mock"]:
                if s["elapsed"] >= int(a.profile["minutes"])*60:
                    return self.finish(a, now)
                # Revisit a different recurring pattern every fourth main answer.
                if s["answered"] and s["answered"] % 4 == 0 and s.get("revisited") != s["answered"]:
                    s["revisited"] = s["answered"]
                    due = [x for x in due_skills(a, now, True)
                           if x["count"] >= 2 and not x["mastered"] and
                           (x["source"][0] != s["id"] or x["source"][1] <= s["counter"]-3)]
                    if due:
                        s["drill"] = drill(due[0], later=True)
        return prompt_outputs(current(s), s["mock"])

    async def answer(self, a, now, text, source, recording=None, duration=0):
        s, english = a.lesson, a.profile["lang"] == "en"
        item = current(s)
        had_voice = source in ("voice", "edited_voice")
        if item.get("voice_only") and not recording:
            return [Output("Для чтения или проверки произношения нужна новая запись. "
                           "Пришлите голосовое. В практике можно перейти дальше через /skip.",
                           buttons=keyboard([("Новая запись", "/cancel"), ("Завершить", "/finish")]))]
        data = {
            "feedback_language": "English" if english else "Russian", "level": s["level"],
            "topic": TOPICS[s["topic"]][0], "goal": s["goal"], "mock": s["mock"],
            "task": item, "current_drill": s["drill"], "confirmed_answer": text,
            "known_skills": {k: v["count"] for k, v in
                             sorted(a.skills.items(), key=lambda pair: -pair[1]["count"])[:40]},
            "recent_dialogue": s["context"], "next_seed_for_adaptive_followup": next_seed(s),
            "audio_duration_seconds": duration if recording else None,
        }
        try:
            r = await self.tutor.assess(data, recording)
        except ServiceError:
            if not recording or item.get("voice_only"):
                raise
            data["audio_duration_seconds"] = None
            r = await self.tutor.assess(data, None)
        if not recording:
            r.sound, r.sound_note = "absent", ""
        if r.sound != "clear":
            r.errors = [e for e in r.errors if e.kind != "pronunciation"]
        if recording and r.sound == "unclear" and not s["mock"]:
            options = [("Записать заново", "/cancel " + a.pending["code"])]
            a.pending["unclear"] = True
            if not item.get("voice_only"):
                options.append(("Проверить текст", "/astext " + a.pending["code"]))
            return [say("Please record that once more, a little closer to the microphone."),
                    Output(r.sound_note or ("The sound was unclear." if english else
                                            "Звук неразборчив. Запишите ещё раз или нажмите /skip."),
                           buttons=keyboard(options))]
        note = feedback(r, english, duration, item, had_voice)
        entry = dict(task=item, answer=text, source=source, duration=duration,
                     reaction=r.reaction_en if not s["mock"] else "", review=r.model_dump(),
                     feedback=note, outcome=r.verdict, next_drill=None)
        log_turn(a, s, now, entry)
        gap = now - s["last"]
        s["elapsed"] += min(240, gap) if 0 < gap <= 600 else min(duration, 240)
        s["last"] = now
        s["context"] = (s["context"] + [{"prompt": item["prompt"], "answer": text[:700]}])[-5:]
        remember(a, s, r, now)
        result = []
        if not s["mock"]:
            result = [say(r.reaction_en), Output(note)]
        if item["part"] == "drill":
            skill = a.skills[item["target"]]
            if r.verdict == "passed":
                skill["success"] += 1
                skill["streak"] += 1
                skill.update(mastered=skill["streak"] >= 3, due=now + 86400 * min(7, 2**(skill["streak"]-1)))
                s["passed"] += 1
                s["drill"] = None
                result.append(Output("✓ Exercise passed" if english else "✓ Упражнение выполнено"))
            else:
                skill.update(streak=0, mastered=False, due=now+86400)
                if item["attempt"] == 1:
                    s["drill"] = dict(item, attempt=2, prompt=r.retry_en or item["prompt"],
                                      clue=r.retry_hint or item["example"])
                else:
                    s["drill"] = None
                    result.append(Output(("Let's revisit this later. " if english else
                                          "Вернёмся к этой теме позже. ") + item["example"]))
            if not s["drill"] and s["goal"] == "free" and r.next_en:
                s["plan"][0]["prompt"] = r.next_en
        else:
            s["answered"] += 1
            if not s["mock"]:
                change = {"easier": -1, "same": 0, "harder": 1}[r.difficulty]
                base = LEVELS.index(a.profile["level"])
                idx = min(len(LEVELS)-1, base+1, LEVELS.index(s["level"])+change)
                s["level"] = LEVELS[max(0, base-1, idx)]
                if r.errors:
                    s["drill"] = drill(a.skills[key_for(r.errors[0])])
            advance(s, "" if s["mock"] else r.next_en)
        messages = self._next(a, now)
        if s["drill"]:
            a.turns[-1]["next_drill"] = s["drill"]
        return result + messages
