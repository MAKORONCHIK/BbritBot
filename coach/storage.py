"""Single-process SQLite. No transaction is held during network I/O."""
import json
import sqlite3
import time
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@dataclass
class Account:
    uid: int
    profile: dict = field(default_factory=lambda: {
        "topic": "hobbies", "year": "2027", "speed": "normal", "output": "voice"
    })
    lesson: dict | None = None
    skills: dict = field(default_factory=dict)
    pending: dict | None = None
    delete_code: str = ""
    remove: bool = False
    # Only new turns are held here. History is queried separately.
    turns: list = field(default_factory=list)
    closed: list = field(default_factory=list)

    def close(self, summary, now):
        self.lesson.update(ended=now, summary=summary)
        self.closed.append(self.lesson)
        self.lesson = None
        self.pending = None

    def begin(self, now, goal, part, mock, plan):
        self.lesson = {
            "id": secrets.token_hex(5), "started": now, "last": now, "elapsed": 0,
            "goal": goal, "mock": mock, "part": part, "topic": self.profile["topic"],
            "year": self.profile["year"], "plan": plan, "position": 0, "drill": None,
            "answered": 0, "skipped": 0, "counter": 0, "level": self.profile["level"],
            "seen": {}, "strengths": [], "passed": 0, "context": [], "followup": "",
        }


SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    uid INTEGER PRIMARY KEY, prefs TEXT NOT NULL, pending TEXT, delete_code TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons (
    uid INTEGER NOT NULL REFERENCES profiles(uid) ON DELETE CASCADE,
    id TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER, state TEXT NOT NULL,
    PRIMARY KEY (uid,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active ON lessons(uid) WHERE ended IS NULL;
CREATE INDEX IF NOT EXISTS history ON lessons(uid, started DESC);
CREATE TABLE IF NOT EXISTS turns (
    uid INTEGER NOT NULL, lesson_id TEXT NOT NULL, seq INTEGER NOT NULL,
    at INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY (uid, lesson_id, seq),
    FOREIGN KEY(uid,lesson_id) REFERENCES lessons(uid,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS skills (
    uid INTEGER NOT NULL REFERENCES profiles(uid) ON DELETE CASCADE,
    topic TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(uid,topic)
);
CREATE TABLE IF NOT EXISTS receipts (
    update_id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, event TEXT NOT NULL,
    at INTEGER NOT NULL, costly INTEGER NOT NULL, UNIQUE(uid,event)
);
CREATE INDEX IF NOT EXISTS recent ON receipts(uid,at);
CREATE INDEX IF NOT EXISTS expiry ON receipts(at);
"""


class Storage:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)

    def load(self, uid):
        a = Account(uid)
        row = self.db.execute("SELECT * FROM profiles WHERE uid=?", (uid,)).fetchone()
        if row:
            a.profile = json.loads(row["prefs"])
            a.pending = json.loads(row["pending"]) if row["pending"] else None
            a.delete_code = row["delete_code"]
            a.skills = {r["topic"]: json.loads(r["data"]) for r in
                        self.db.execute("SELECT * FROM skills WHERE uid=?", (uid,))}
            row = self.db.execute("SELECT state FROM lessons WHERE uid=? AND ended IS NULL", (uid,)).fetchone()
            if row:
                a.lesson = json.loads(row["state"])
        return a

    def processed(self, uid, update, event):
        return self.db.execute(
            "SELECT 1 FROM receipts WHERE update_id=? OR (uid=? AND event=?)",
            (update, uid, event)).fetchone() is not None

    def count_recent(self, uid, now):
        return self.db.execute(
            "SELECT count(*) FROM receipts WHERE uid=? AND at>? AND costly=1",
            (uid, now-3600)).fetchone()[0]

    def clean(self, now=None):
        with self.db:
            self.db.execute("DELETE FROM receipts WHERE at<?", ((now or int(time.time()))-172800,))

    def commit(self, a, update, event, now, costly):
        uid = a.uid
        with self.db as con:
            if a.remove:
                con.execute("DELETE FROM profiles WHERE uid=?", (uid,))
                con.execute("DELETE FROM receipts WHERE uid=?", (uid,))
            con.execute("INSERT INTO receipts VALUES (?,?,?,?,?)", (update, uid, event, now, costly))
            if a.remove:
                return
            con.execute("""INSERT INTO profiles VALUES (?,?,?,?)
                        ON CONFLICT(uid) DO UPDATE SET prefs=excluded.prefs,
                        pending=excluded.pending, delete_code=excluded.delete_code""",
                        (uid, dump(a.profile), dump(a.pending) if a.pending else None, a.delete_code))
            for s in a.closed + ([a.lesson] if a.lesson else []):
                con.execute("""INSERT INTO lessons VALUES (?,?,?,?,?)
                            ON CONFLICT(uid,id) DO UPDATE SET ended=excluded.ended,state=excluded.state""",
                            (uid, s["id"], s["started"], s.get("ended"), dump(s)))
            for t in a.turns:
                con.execute("INSERT INTO turns VALUES (?,?,?,?,?)",
                            (uid, t["lesson_id"], t["seq"], t["at"], dump(t)))
            con.executemany("INSERT OR REPLACE INTO skills VALUES(?,?,?)",
                            [(uid, k, dump(v)) for k, v in a.skills.items()])

    def history(self, uid, limit=8, offset=0):
        rows = self.db.execute(
            "SELECT state FROM lessons WHERE uid=? ORDER BY started DESC,rowid DESC LIMIT ? OFFSET ?",
            (uid, limit, offset))
        return [json.loads(r[0]) for r in rows]

    def get_lesson(self, uid, lesson_id):
        row = self.db.execute("SELECT state FROM lessons WHERE uid=? AND id=?",
                              (uid, lesson_id)).fetchone()
        return json.loads(row[0]) if row else None

    def turns(self, uid, lesson_id):
        rows = self.db.execute("SELECT data FROM turns WHERE uid=? AND lesson_id=? ORDER BY seq",
                               (uid, lesson_id))
        return [json.loads(r[0]) for r in rows]

    def export(self, a):
        # No Telegram file IDs, transient audio or unconfirmed drafts in exports.
        lessons = self.history(a.uid, -1)
        for s in lessons:
            s["turns"] = self.turns(a.uid, s["id"])
        return {"version": 1, "profile": a.profile, "skills": a.skills, "lessons": lessons}

    def close(self):
        self.db.close()
