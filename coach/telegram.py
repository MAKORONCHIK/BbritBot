"""Small asynchronous Telegram Bot API adapter. The token must never reach logs."""
import asyncio
import time
from dataclasses import dataclass

import httpx

from .audio import ServiceError
from .course import photo_path


class TelegramError(ServiceError):
    def __init__(self, status=0):
        self.status = status
        super().__init__(f"telegram.{status}")


@dataclass(frozen=True)
class Event:
    uid: int
    update: int
    key: str
    text: str
    audio: dict | None
    callback: str = ""

    @classmethod
    def parse(cls, raw):
        cb = raw.get("callback_query", {})
        msg = cb.get("message", {}) if cb else raw.get("message", {})
        user = cb.get("from", {}) if cb else msg.get("from", {})
        chat = msg.get("chat", {})
        if (chat.get("type") != "private" or user.get("is_bot") or
                not user.get("id") or chat.get("id") != user["id"]):
            return None
        return cls(user["id"], raw["update_id"],
                   "c"+cb["id"] if cb else "m"+str(msg["message_id"]),
                   (cb.get("data") if cb else msg.get("text") or "").strip(),
                   None if cb else msg.get("voice") or msg.get("audio"), cb.get("id", ""))


def split_text(text):
    # Stay below Telegram's UTF-16 limit even when every character is an emoji.
    while len(text.encode("utf-16-le")) > 7900:
        edge = 3800
        while len(text[:edge].encode("utf-16-le")) > 7900:
            edge -= 200
        cut = text.rfind("\n", 0, edge)
        if cut < edge // 2:
            cut = edge
        yield text[:cut]
        text = text[cut:].lstrip("\n")
    if text:
        yield text


def markup(buttons):
    return {"inline_keyboard": [[{"text": label, "callback_data": value} for label, value in row]
                                 for row in buttons]}


class Telegram:
    def __init__(self, cfg, http, delay=1.05):
        self.cfg, self.http = cfg, http
        self.base = "https://api.telegram.org/bot" + cfg.token + "/"
        self.last = {}
        self.delay = delay

    async def api(self, name, data=None, files=None):
        data = data or {}
        for attempt in range(2):
            try:
                async with asyncio.timeout(45):
                    options = {"data": data, "files": files} if files else {"json": data}
                    r = await self.http.post(self.base + name, timeout=40, **options)
                    reply = r.json()
                    if reply.get("ok"):
                        return reply["result"]
                    retry = reply.get("parameters", {}).get("retry_after", 0)
                    if not attempt and reply.get("error_code") == 429 and 0 < retry <= 30:
                        await asyncio.sleep(retry+0.2)
                        continue
                    raise TelegramError(reply.get("error_code", r.status_code))
            except (TimeoutError, httpx.HTTPError, KeyError, ValueError, AttributeError):
                raise TelegramError() from None

    async def download(self, media):
        limit = self.cfg.max_bytes
        if not (0 < media.get("duration", 0) <= self.cfg.max_seconds) or media.get("file_size", 0) > limit:
            raise ServiceError("audio.limit")
        result = await self.api("getFile", {"file_id": media["file_id"]})
        path = result.get("file_path", "")
        if not path or ".." in path or result.get("file_size", 0) > limit:
            raise ServiceError("audio.file")
        try:
            async with asyncio.timeout(35):
                url = f"https://api.telegram.org/file/bot{self.cfg.token}/{path}"
                async with self.http.stream("GET", url, timeout=30) as resp:
                    resp.raise_for_status()
                    data = bytearray()
                    async for piece in resp.aiter_bytes(65536):
                        if len(data)+len(piece) > limit:
                            raise ServiceError("audio.limit")
                        data.extend(piece)
                    return bytes(data)
        except (TimeoutError, httpx.HTTPError):
            raise ServiceError("audio.download") from None

    async def _send(self, uid, method, data=None, files=None):
        pause = self.last.get(uid, 0) + self.delay - time.monotonic()
        if pause > 0:
            await asyncio.sleep(pause)
        self.last[uid] = time.monotonic()
        if len(self.last) > 1024:
            self.last = {k: v for k, v in self.last.items() if time.monotonic()-v < 3}
        return await self.api(method, {"chat_id": uid, **(data or {})}, files)

    async def text(self, uid, text, buttons=()):
        pieces = list(split_text(text))
        for n, part in enumerate(pieces):
            data = {"text": part}
            if buttons and n == len(pieces)-1:
                data["reply_markup"] = markup(buttons)
            await self._send(uid, "sendMessage", data)

    async def deliver(self, uid, outputs, profile, speech):
        voice = profile.get("output") == "voice"
        for item in outputs:
            if item.kind == "document":
                for n in range(0, len(item.payload), 40_000_000):
                    name = item.text if len(item.payload) <= 40_000_000 else item.text+f".{n//40_000_000+1:03}"
                    await self._send(uid, "sendDocument", files={
                        "document": (name, item.payload[n:n+40_000_000], "application/octet-stream")})
                continue
            if item.kind == "photo":
                path = photo_path(item.text)
                if path:
                    try:
                        await self._send(uid, "sendPhoto", {"caption": "Иллюстрации для практики · Созданы ИИ"},
                                         files={"photo": (path.name, path.read_bytes(), "image/png")})
                        continue
                    except (TelegramError, OSError):
                        pass
                await self.text(uid, "Текстовая адаптация · Изображения недоступны\n\n" + item.payload)
                continue
            failed = False
            if item.kind == "speech" and voice:
                try:
                    data = await speech.speak(item.text, profile["speed"])
                    await self._send(uid, "sendVoice", files={"voice": ("coach.ogg", data, "audio/ogg")})
                except ServiceError:
                    voice, failed = False, True
            # One immutable string goes both to the SSML encoder and to sendMessage.
            await self.text(uid, item.text, item.buttons)
            if failed:
                await self.text(uid, "Озвучка временно недоступна. Продолжим текстом. "
                                "Для повторного прослушивания задания нажмите /repeat.")
