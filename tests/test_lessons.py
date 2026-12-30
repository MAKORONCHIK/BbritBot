import io
import unittest
import zipfile

from coach.lesson import current
from demo.fixtures import Sandbox, ANSWER, CORRECT, LINES, result


def contents(messages):
    return "\n".join(d["text"] for kind, d in messages if kind == "sendMessage")


class BotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t = Sandbox()
        await self.t.configure()

    async def asyncTearDown(self):
        await self.t.close()

    async def test_confirmation_speech_followed_by_same_text_and_resume(self):
        t = self.t
        await t.send("/set speed slow")
        await t.send("/practice free")
        got = await t.send(voice=True)
        self.assertIn(ANSWER, contents(got))
        self.assertFalse(t.requests)
        code = t.db.load(101).pending["code"]
        await t.send("/confirm " + code, cb=True)
        self.assertNotIn(101, t.bot.records.items)
        self.assertEqual(len(t.requests), 1)
        self.assertTrue(t.requests[0]["input"][0]["content"][1]["audio_url"].startswith("data:audio/ogg;base64,"))
        self.assertIn("I went", contents(t.sent))
        await t.send(CORRECT)
        t.restart()
        t.now += 86400
        out = await t.send("/resume")
        self.assertEqual(out[-1][1]["text"], LINES[-1])
        pairs = [t.sent[i+1][1]["text"] for i, (m, _) in enumerate(t.sent) if m == "sendVoice"]
        self.assertEqual(pairs, LINES + LINES[-1:])
        self.assertEqual(t.ssml, [(line, "en-GB-SoniaNeural", "-20%") for line in pairs])
        self.assertTrue(all(b"OggS" in request and b"OpusHead" in request for request in t.files))
        a = t.db.load(101)
        turns = t.db.turns(101, a.lesson["id"])
        self.assertEqual(turns[1]["task"]["source"], [a.lesson["id"], 1])
        self.assertEqual(turns[1]["outcome"], "passed")
        self.assertEqual(turns[0]["source"], "voice")
        await t.send("/finish")
        self.assertIn("last holiday", contents(await t.send("/practice free")))

    async def test_edit_and_stale_buttons_and_duplicate_updates(self):
        t = self.t
        await t.send("/practice free")
        await t.send(voice=True)
        old = t.db.load(101).pending["code"]
        await t.send("/edit " + old, cb=True)
        await t.send(CORRECT)
        await t.send("/confirm " + old, cb=True)
        self.assertEqual(len(t.requests), 0)
        await t.send("/confirm")
        raw = t.last
        self.assertFalse(await t.send(raw=raw))
        self.assertFalse(await t.send(raw=dict(raw, update_id=88888)))
        self.assertEqual(len(t.requests), 1)
        saved = t.db.turns(101, t.db.load(101).lesson["id"])
        self.assertEqual(saved[0]["source"], "edited_voice")
        self.assertEqual(saved[0]["answer"], CORRECT)
        self.assertNotIn(ANSWER, str(t.db.export(t.db.load(101))))

    async def test_failed_drill_retries_once(self):
        t = self.t
        await t.send("/set output text")
        await t.send("/practice free")
        await t.send(ANSWER)
        out = await t.send(ANSWER)
        self.assertIn("начинается на w", contents(out))
        self.assertEqual(current(t.db.load(101).lesson)["attempt"], 2)
        await t.send(CORRECT)
        self.assertEqual(current(t.db.load(101).lesson)["part"], "free")
        self.assertEqual(t.db.load(101).skills["grammar.past_simple"]["count"], 2)
        self.assertFalse(t.ssml)

    async def test_ielts_mock_no_leaks_until_last_answer(self):
        t = self.t
        await t.send("/set output text")
        await t.send("/mock ielts")
        lesson = t.db.load(101).lesson
        self.assertEqual([x["part"] for x in lesson["plan"]], ["i1"]*6 + ["i2"]*2 + ["i3"]*4)
        for i in range(11):
            out = await t.send(ANSWER)
            self.assertNotIn("went", contents(out))
            self.assertNotIn("Грамматика", contents(out))
            self.assertIsNone(t.db.load(101).lesson["drill"])
            if i == 5:
                self.assertIn("Describe", contents(out))
            if i == 7:
                t.restart()
                hist = await t.send("/lesson "+lesson["id"])
                self.assertNotIn("Грамматика", contents(hist))
        final = contents(await t.send(ANSWER))
        self.assertIn("Грамматика", final)
        self.assertIn("#12", final)
        self.assertIsNone(t.db.load(101).lesson)

    async def test_ege_reading_interview_questions_and_real_photo_bytes(self):
        t = self.t
        await t.send("/set output text")
        await t.send("/mock ege")
        s = t.db.load(101).lesson
        self.assertEqual([q["part"] for q in s["plan"]], ["e1"] + ["e2"]*4 + ["e3"]*5 + ["e4"])
        self.assertIn("запись", contents(await t.send("just text")))
        self.assertFalse(t.requests)
        await t.send(voice=True)
        await t.send("/confirm")
        for _ in range(9):
            out = await t.send("My answer.")
        self.assertTrue(any(m == "sendPhoto" for m, _ in out))
        self.assertIn(b"\x89PNG", t.files[-1])
        t.fail.add("sendPhoto")
        self.assertIn("Текстовая адаптация", contents(await t.send("/repeat")))
        self.assertIn("Итог занятия", contents(await t.send("My project.")))

    async def test_isolation_download_and_erasure(self):
        t = self.t
        self.assertEqual([], await t.send("/start", chat="group"))
        self.assertIn("частный", contents(await t.send("/practice free", uid=303)))
        await t.send("/practice free")
        await t.send(ANSWER)
        sid = t.db.load(101).lesson["id"]
        await t.configure(uid=202)
        self.assertNotIn(ANSWER, contents(await t.send("/lesson "+sid, uid=202)))
        await t.send("/export", uid=202)
        self.assertNotIn(ANSWER, self.export(t))
        await t.send("/export")
        self.assertIn(ANSWER, self.export(t))
        await t.send("/delete")
        code = t.db.load(101).delete_code
        await t.send("/erase "+code, uid=202)
        self.assertTrue(t.db.load(101).lesson)
        await t.send("/erase "+code, cb=True)
        self.assertFalse(t.db.history(101))
        self.assertFalse(t.db.load(101).skills)
        self.assertFalse(t.db.turns(101, sid))
        self.assertTrue(t.db.load(202).profile.get("configured"))

    def export(self, t):
        file = t.files[-1]
        with zipfile.ZipFile(io.BytesIO(file[file.index(b"PK\x03\x04"):])) as z:
            return z.read("history.json").decode()
