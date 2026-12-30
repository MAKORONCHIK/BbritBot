"""Speech services. Recordings never touch the app's filesystem."""
import asyncio
import time
from xml.sax.saxutils import escape

import httpx

SPEEDS = {"slow": "-20%", "normal": "+0%", "fast": "+15%"}
TYPES = {"ogg": "audio/ogg", "mp3": "audio/mpeg", "wav": "audio/wav",
         "m4a": "audio/mp4", "webm": "audio/webm"}


class ServiceError(Exception):
    """Short service code only, never a request URL with a bot token."""


def supported(data):
    if data.startswith(b"OggS") and b"OpusHead" in data[:512]:
        return "ogg"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    if data.startswith(b"ID3") or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if data[4:8] == b"ftyp":
        return "m4a"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    raise ServiceError("audio.format")


class Recordings:
    def __init__(self, cfg):
        self.items = {}
        self.cfg = cfg

    def clean(self, now):
        for uid, (_, deadline, _) in list(self.items.items()):
            if now >= deadline:
                self.drop(uid)

    def put(self, uid, code, now, data):
        self.clean(now)
        self.drop(uid)
        if self.cfg.ttl and len(data) <= self.cfg.cache_bytes:
            while sum(len(i[2]) for i in self.items.values()) + len(data) > self.cfg.cache_bytes:
                self.drop(next(iter(self.items)))
            self.items[uid] = (code, now+self.cfg.ttl, data)

    def get(self, uid, code, now):
        self.clean(now)
        item = self.items.get(uid)
        if item and item[0] == code:
            return item[2]

    def drop(self, uid):
        self.items.pop(uid, None)

    def rekey(self, uid, old, new, now):
        if self.get(uid, old, now):
            _, deadline, audio = self.items[uid]
            self.items[uid] = (new, deadline, audio)


class Speech:
    def __init__(self, cfg, http):
        self.cfg, self.http = cfg, http
        self._lock = asyncio.Lock()
        self._expires, self._token = 0, ""

    async def transcribe(self, data):
        ext = supported(data)
        try:
            async with asyncio.timeout(self.cfg.timeout):
                r = await self.http.post(
                    "https://api.openai.com/v1/audio/transcriptions",
                    headers={"Authorization": "Bearer " + self.cfg.key},
                    data={"model": self.cfg.stt_model,
                          "prompt": "English learner. Transcribe verbatim, keeping grammatical "
                                    "errors, word choices, repetitions and false starts. "
                                    "Do not translate or correct the speaker."},
                    files={"file": (f"answer.{ext}", data, TYPES[ext])})
                r.raise_for_status()
                result = r.json()["text"].strip()
                if not result or len(result) > 4000:
                    raise ServiceError("stt.length")
                return result
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            raise ServiceError("stt.unavailable") from None

    async def _azure_token(self):
        async with self._lock:
            if time.monotonic() >= self._expires:
                r = await self.http.post(
                    f"https://{self.cfg.region}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                    headers={"Ocp-Apim-Subscription-Key": self.cfg.speech_key}, content=b"")
                r.raise_for_status()
                self._token = r.text.strip()
                self._expires = time.monotonic()+480
            return self._token

    async def speak(self, text, speed):
        markup = (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
            f'<voice name="{self.cfg.voice}"><prosody rate="{SPEEDS[speed]}">'
            f'{escape(text)}</prosody></voice></speak>')
        try:
            async with asyncio.timeout(min(25, self.cfg.timeout)):
                token = await self._azure_token()
                r = await self.http.post(
                    f"https://{self.cfg.region}.tts.speech.microsoft.com/cognitiveservices/v1",
                    headers={"Authorization": "Bearer " + token, "Content-Type": "application/ssml+xml",
                             "X-Microsoft-OutputFormat": "ogg-24khz-16bit-mono-opus",
                             "User-Agent": "EnglishCoach"},
                    content=markup.encode("utf-8"))
                if r.status_code == 401:
                    self._expires = 0
                r.raise_for_status()
                if supported(r.content) != "ogg":
                    raise ServiceError("tts.codec")
                return r.content
        except (httpx.HTTPError, TimeoutError):
            raise ServiceError("tts.unavailable") from None
