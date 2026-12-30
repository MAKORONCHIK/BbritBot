import unittest

from coach.lesson import current
from demo.fixtures import Sandbox, ANSWER, CORRECT, ISSUE, LINES, result
from tests.test_lessons import contents


class Recovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t = Sandbox()
        await self.t.configure()

    async def asyncTearDown(self):
        await self.t.close()

    async def test_unavailable_speech_and_transcription(self):
        t = self.t
        t.fail.add("v1")
        out = await t.send("/practice free")
        self.assertIn(LINES[0], contents(out))
        self.assertIn("Озвучка", contents(out))
        self.assertNotIn("sendVoice", [n for n, _ in out])
        t.fail.add("transcriptions")
        self.assertIn("Не удалось", contents(await t.send(voice=True)))
        self.assertIsNone(t.db.load(101).pending)
        self.assertFalse(t.requests)
        t.fail.clear()
        self.assertIn("Лимит", contents(await t.send(voice=True, duration=220)))
        self.assertFalse(t.bot.records.items)
        self.assertIn("sendVoice", [n for n, _ in await t.send("/repeat")])

    async def test_failed_grading_keeps_draft(self):
        t = self.t
        await t.send("/practice free")
        await t.send(voice=True)
        t.fail.add("responses")
        out = await t.send("/confirm")
        self.assertIn("Прогресс сохранён", contents(out))
        self.assertEqual(t.db.load(101).pending["text"], ANSWER)
        self.assertFalse(t.db.load(101).skills)
        t.fail.clear()
        self.assertIn("I went", contents(await t.send("/confirm")))

    async def test_expired_recording_no_phonetic_claims(self):
        t = self.t
        await t.send("/practice free")
        await t.send(voice=True)
        t.now += t.cfg.ttl+1
        r = result(True, audio=True)
        r["errors"].append(dict(ISSUE, kind="pronunciation", skill="sounds", skill_label="SOUNDS"))
        r["sound_note"] = "NO_AUDIO_CLAIM"
        t.reviews.append(r)
        out = contents(await t.send("/confirm"))
        self.assertNotIn("NO_AUDIO_CLAIM", out)
        self.assertNotIn("SOUNDS", out)
        self.assertIn("только текст", out)
        self.assertEqual(len(t.requests[0]["input"][0]["content"]), 1)

    async def test_no_invented_quotes(self):
        t = self.t
        await t.send("/practice free")
        invalid = result(wrong=True)
        invalid["errors"][0]["before"] = "I has went"
        t.reviews.extend([invalid, invalid])
        out = await t.send(CORRECT)
        self.assertNotIn("I has went", contents(out))
        self.assertFalse(t.db.load(101).skills)
        self.assertEqual(t.db.load(101).lesson["answered"], 0)

    async def test_unclear_audio_allows_text_instead_of_wrong_assessment(self):
        t = self.t
        await t.send("/practice free")
        bad = result(audio=True)
        bad.update(sound="unclear", sound_note="Повторите последнюю фразу.")
        t.reviews.append(bad)
        await t.send(voice=True)
        out = contents(await t.send("/confirm"))
        self.assertIn("Повторите", out)
        self.assertEqual(t.db.load(101).lesson["answered"], 0)
        self.assertIn("I went", contents(await t.send("/astext")))
        self.assertIsNone(t.db.load(101).pending)

    async def test_voice_only_drill_requires_sound_and_stores_outcome(self):
        t = self.t
        await t.send("/set output text")
        await t.send("/practice free")
        bad = result(True, audio=True)
        bad["errors"] = [dict(ISSUE, kind="pronunciation", skill="vowel",
                              skill_label="Vowel", before="park", after="park /pɑːk/",
                              drill_en="Please repeat the word park.", why="Test hint")]
        t.reviews.append(bad)
        await t.send(voice=True)
        self.assertIn("pɑːk", contents(await t.send("/confirm")))
        self.assertIn("нужна новая запись", contents(await t.send("park")))
        self.assertEqual(len(t.requests), 1)
        t.transcript = "park"
        await t.send(voice=True)
        await t.send("/confirm")
        self.assertEqual(t.db.load(101).skills["pronunciation.vowel"]["success"], 1)

    async def test_automatic_finish_of_last_drill_and_session_duration(self):
        t = self.t
        await t.send("/set output text")
        await t.send("/set minutes 5")
        await t.send("/practice ege e4")
        await t.send(ANSWER)
        self.assertEqual(current(t.db.load(101).lesson)["part"], "drill")
        self.assertIn("Итог занятия", contents(await t.send(CORRECT)))
        await t.send("/practice free")
        for _ in range(2):
            t.now += 160
            out = await t.send(CORRECT)
        self.assertIn("Итог занятия", contents(out))

    async def test_service_text_fallback_is_explicit(self):
        t = self.t
        await t.send("/practice free")
        await t.send(voice=True)
        t.fail.add("audio")
        out = contents(await t.send("/confirm"))
        self.assertIn("только текст", out)
        self.assertEqual(len(t.requests), 2)
        self.assertEqual(len(t.requests[1]["input"][0]["content"]), 1)
