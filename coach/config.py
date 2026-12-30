import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def number(key, default, low, high):
    try:
        v = int(os.getenv(key, str(default)))
        if low <= v <= high:
            return v
    except ValueError:
        pass
    raise ValueError(f"{key} — целое число от {low} до {high}")


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False, default="")
    key: str = field(repr=False, default="")
    speech_key: str = field(repr=False, default="")
    region: str = ""
    voice: str = "en-GB-SoniaNeural"
    text_model: str = "gpt-5.4-mini"
    audio_model: str = "gpt-6.3-astra"
    stt_model: str = "gpt-transcribe"
    db: str = "data/coach.sqlite3"
    allowed: frozenset[int] = frozenset()
    public: bool = False
    max_seconds: int = 210
    max_bytes: int = 8 * 1024**2
    ttl: int = 900
    cache_bytes: int = 64 * 1024**2
    limit: int = 100
    timeout: int = 75

    @classmethod
    def load(cls):
        load_dotenv(ROOT / ".env", interpolate=False)
        def val(key, default=""):
            return os.getenv(key, default).strip()

        required = ("TELEGRAM_BOT_TOKEN", "OPENAI_API_KEY", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION")
        missing = [k for k in required if not val(k)]
        if missing:
            raise ValueError("Заполните в .env " + ", ".join(missing))
        ids = [s.strip() for s in val("ALLOWED_USER_IDS").split(",") if s.strip()]
        if any(not s.isdecimal() or not 0 < int(s) < 2**63 for s in ids):
            raise ValueError("ALLOWED_USER_IDS должен содержать числовые Telegram ID")
        cfg = cls(
            token=val(required[0]), key=val(required[1]), speech_key=val(required[2]),
            region=val(required[3]).lower(), voice=val("AZURE_VOICE", cls.voice),
            stt_model=val("OPENAI_STT_MODEL", cls.stt_model),
            text_model=val("OPENAI_TEXT_MODEL", cls.text_model),
            audio_model=val("OPENAI_AUDIO_MODEL", cls.audio_model),
            db=val("DB_PATH", cls.db), allowed=frozenset(map(int, ids)),
            public=val("PUBLIC_BOT").lower() == "true",
            max_seconds=number("MAX_VOICE_SECONDS", 210, 1, 600),
            max_bytes=number("MAX_VOICE_MB", 8, 1, 19) * 1024**2,
            ttl=number("AUDIO_TTL_MINUTES", 15, 0, 60) * 60,
            cache_bytes=number("AUDIO_CACHE_MB", 64, 1, 512) * 1024**2,
            limit=number("HOURLY_LIMIT", 100, 1, 1000),
            timeout=number("SERVICE_TIMEOUT", 75, 10, 300),
        )
        if not re.fullmatch(r"[a-z0-9-]+", cfg.region):
            raise ValueError("Укажите сокращённый регион Azure, например westeurope")
        if not re.fullmatch(r"en-GB-[a-zA-Z0-9]+Neural", cfg.voice):
            raise ValueError("Нужен голос en-GB, например en-GB-SoniaNeural")
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", cfg.token):
            raise ValueError("Проверьте TELEGRAM_BOT_TOKEN")
        return cfg
