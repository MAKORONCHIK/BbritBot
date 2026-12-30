"""HTTP boundary only: the production routing, storage, requests and state machine are real."""
import json
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

import httpx

from coach.app import Bot
from coach.audio import Speech
from coach.config import Config
from coach.storage import Storage
from coach.telegram import Telegram
from coach.tutor import Tutor

AUDIO = Path(__file__).parent / "audio"
LINES = [
    "What did you do last weekend?",
    "That sounds like a lovely Saturday.",
    "Tell me where you went on Sunday. Use the past tense of go.",
    "That's right. You used the past tense correctly.",
    "Which film did you see?"
]
ANSWER = "On Saturday I go to the park with my friends."
CORRECT = "On Sunday I went to the cinema."
ISSUE = dict(kind="grammar", skill="past_simple", skill_label="Past Simple · go → went",
             before="I go", after="I went", why="Событие уже произошло. У глагола go особая форма прошедшего времени — went.",
             example="We went to the library yesterday.", drill_en=LINES[2],
             later_en="Tell me where you went on your last holiday.",
             hint="Начните с On Sunday I… и используйте прошедшее время.")


def result(wrong=False, drill=False, audio=False):
    return dict(reaction_en=LINES[1] if wrong else LINES[3], strength="Вы указали время и место.",
                content="Вы ответили по существу.", errors=[ISSUE.copy()] if wrong else [],
                upgrade_en="" if wrong else "It was on Sunday that I went to the cinema.",
                sound="clear" if audio else "absent", sound_note="",
                verdict=("retry" if wrong else "passed") if drill else "none",
                retry_hint="У go форма прошедшего времени начинается на w.",
                retry_en="Tell me where you went yesterday.",
                next_en=LINES[4], difficulty="same")


class Sandbox:
    def __init__(self, **options):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "demo.sqlite")
        self.cfg = Config(token="1:dummy", key="fake", speech_key="fake", region="westeurope",
                          allowed=frozenset({101, 202}), db=self.path, **options)
        self.now, self.seq = 1800000000, 0
        self.transcript = ANSWER
        self.sent, self.ssml, self.requests, self.reviews = [], [], [], []
        self.fail = set()
        self.clips = {text: (AUDIO/f"{i}.ogg").read_bytes() for i, text in enumerate(LINES, 1)}
        self.files = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.start()

    def start(self):
        self.db = Storage(self.path)
        self.bot = Bot(self.cfg, self.db, Telegram(self.cfg, self.http, delay=0), Speech(self.cfg, self.http),
                       Tutor(self.cfg, self.http), clock=lambda: self.now)

    def restart(self):
        self.db.close()
        self.start()

    async def close(self):
        self.db.close()
        await self.http.aclose()
        self.temp.cleanup()

    def respond(self, request):
        path = request.url.path
        method = path.split("/")[-1]
        if method in self.fail:
            return httpx.Response(503, json={"ok": False, "error_code": 503})
        if request.url.host == "api.telegram.org":
            if path.startswith("/file/"):
                # Transport fixture only. It is not a recording of the example learner.
                return httpx.Response(200, content=self.clips[LINES[0]])
            data = True
            if method == "getFile":
                data = {"file_path": "voice/test.oga"}
            if method == "sendMessage":
                self.sent.append((method, json.loads(request.content)))
            if method in ("sendVoice", "sendDocument", "sendPhoto"):
                self.files.append(request.content)
                self.sent.append((method, {}))
            return httpx.Response(200, json={"ok": True, "result": data})
        if method == "transcriptions":
            assert b"OggS" in request.content and b"gpt-transcribe" in request.content
            return httpx.Response(200, json={"text": self.transcript})
        if method == "responses":
            body = json.loads(request.content)
            parts = body["input"][0]["content"]
            self.requests.append(body)
            user = json.loads(parts[0]["text"])
            if len(parts) == 2 and "audio" in self.fail:
                return httpx.Response(403)
            review = self.reviews.pop(0) if self.reviews else result(
                "I go " in user["confirmed_answer"], bool(user["current_drill"]), len(parts) == 2)
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(review)}]}]})
        if method == "issueToken":
            return httpx.Response(200, text="demo-token")
        if method == "v1" and request.url.host.endswith(".tts.speech.microsoft.com"):
            root = ET.fromstring(request.content)
            text = "".join(root.itertext())
            self.ssml.append((text, root[0].attrib["name"], root[0][0].attrib["rate"]))
            if text not in self.clips:
                return httpx.Response(503)
            return httpx.Response(200, content=self.clips[text])
        raise AssertionError("Unexpected HTTP request in demo")

    async def send(self, text="", uid=101, voice=False, cb=False, duration=4, chat="private", raw=None):
        self.seq += 1
        self.now += 3
        msg = {"chat": {"type": chat, "id": uid}, "message_id": self.seq, "from": {"id": uid}}
        if voice:
            msg["voice"] = {"duration": duration, "file_id": "file1", "file_size": len(self.clips[LINES[0]])}
        else:
            msg["text"] = text
        e = {"update_id": self.seq, "message": msg}
        if cb:
            e = {"update_id": self.seq, "callback_query": {
                "message": msg, "from": {"id": uid}, "id": str(self.seq), "data": text}}
        start = len(self.sent)
        await self.bot.handle(raw or e)
        self.last = raw or e
        return self.sent[start:]

    async def configure(self, uid=101, output="voice", goal="free"):
        await self.send("/start", uid)
        for k, v in (("level", "B1"), ("goal", goal), ("year", "2027"), ("minutes", "15"),
                     ("lang", "ru"), ("output", output)):
            await self.send(f"/set {k} {v}", uid, cb=True)
