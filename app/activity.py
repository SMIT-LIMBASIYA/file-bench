"""Who is signed in, and a record of what each device did. Passwords and file contents are never recorded."""
import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from .errors import UserError

SESSION_DAYS = 30
KEEP_DAYS = 180
MAX_FAILED = 2000  # so a stranger guessing passwords can't push out or bloat the real history
PAGE = 60
KINDS = ("signin", "file", "tool", "edit", "problem", "system")


def clean(text, limit=300) -> str:
    return re.sub(r"[\s\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", str(text or "")).strip()[:limit]


def describe(agent: str, model: str = "") -> tuple[str, str]:
    """A browser's own description, as a readable name and a kind: phone, tablet or computer."""
    agent, model = agent or "", clean(model).strip('" ')
    android = re.search(r"Android [\d.]+; ([^;)]+)", agent)
    if "iPhone" in agent:
        kind, what = "phone", "iPhone"
    elif "iPad" in agent:
        kind, what = "tablet", "iPad"
    elif "Android" in agent:
        kind = "phone" if "Mobile" in agent else "tablet"
        found = model or (android[1].split(" Build")[0].strip() if android else "")
        what = found if found and found != "K" else f"Android {kind}"
    else:
        kind = "computer"
        what = next((n for k, n in (("Windows", "Windows PC"), ("CrOS", "Chromebook"), ("Macintosh", "Mac"), ("Linux", "Linux PC")) if k in agent), "Unknown device")
    browser = next((n for k, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox", "Firefox"), ("FxiOS", "Firefox"),
                                   ("Electron/", "Desktop app"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in agent), "")
    return clean(f"{browser} on {what}" if browser else what, 80), kind


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Activity:
    def __init__(self, root: Path):
        path = root / "log.db"
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        os.chmod(path, 0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, lock TEXT NOT NULL, name TEXT, about TEXT NOT NULL,
                kind TEXT NOT NULL, ip TEXT NOT NULL, created REAL NOT NULL, seen REAL NOT NULL, ended REAL, reason TEXT);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, device TEXT, kind TEXT NOT NULL,
                text TEXT NOT NULL, detail TEXT, ip TEXT, about TEXT);
            CREATE INDEX IF NOT EXISTS events_device ON events (device, id);
            CREATE INDEX IF NOT EXISTS events_at ON events (at);
        """)

    # ---------- devices ----------

    def sign_in(self, lock: str, ip: str, agent: str, model: str = "", make=None) -> str:
        """Start a session. Only a hash of its token is stored, so the database alone can't be used to sign in."""
        did, now = secrets.token_hex(8), time.time()
        about, kind = describe(agent, model)
        token = make(lock, did, about, kind, now) if make else secrets.token_urlsafe(32)
        with self.lock, self.db:
            self.db.execute("INSERT INTO devices (id, token, lock, about, kind, ip, created, seen) VALUES (?,?,?,?,?,?,?,?)",
                            (did, _hash(token), lock, about, kind, ip, now, now))
        self.record("signin", "Signed in", device=did, ip=ip)
        return token

    def welcome(self, token: str, lock: str, ip: str, card: dict):
        """Note a device that signed in on another copy of a temporary site."""
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO devices (id, token, lock, about, kind, ip, created, seen) VALUES (?,?,?,?,?,?,?,?)",
                            (card["id"], _hash(token), lock, card["about"], card["kind"], ip, card["created"], time.time()))

    def current(self, token: str | None, lock: str, ip: str) -> dict | None:
        """The signed-in device this token belongs to, if it still is."""
        if not token:
            return None
        now = time.time()
        with self.lock:
            row = self.db.execute("SELECT * FROM devices WHERE token=? AND lock=? AND ended IS NULL AND created>?",
                                  (_hash(token), lock, now - SESSION_DAYS * 86400)).fetchone()
            if not row:
                return None
            if row["ip"] != ip or now - row["seen"] > 15:
                with self.db:
                    self.db.execute("UPDATE devices SET seen=?, ip=? WHERE id=?", (now, ip, row["id"]))
        if row["ip"] != ip and not self._recent(row["id"], ip):
            self.record("signin", "Moved to another network", f"From {row['ip']} to {ip}", row["id"], ip)
        return dict(row)

    def _recent(self, did, ip):
        """Phones can switch between two addresses all the time. Say so once an hour, not on every request."""
        with self.lock:
            return self.db.execute("SELECT 1 FROM events WHERE device=? AND ip=? AND at>? LIMIT 1", (did, ip, time.time() - 3600)).fetchone()

    def devices(self, current: str) -> list[dict]:
        """This device first, then the most recently active, then those signed out."""
        with self.lock:
            rows = [dict(r) for r in self.db.execute("SELECT id, name, about, kind, ip, created, seen, ended, reason FROM devices")]
        for r in rows:
            r["current"] = r["id"] == current
        rows.sort(key=lambda r: (not r["current"], r["ended"] is not None, -(r["ended"] or r["seen"])))
        live = [r for r in rows if not r["ended"]]
        return live + [r for r in rows if r["ended"]][:50]

    def _device(self, did):
        with self.lock:
            row = self.db.execute("SELECT * FROM devices WHERE id=?", (did,)).fetchone()
        if not row:
            raise UserError("That device is no longer in the log.")
        return row

    def rename(self, did: str, name: str):
        old = self._device(did)
        name = clean(name, 60) or None
        with self.lock, self.db:
            self.db.execute("UPDATE devices SET name=? WHERE id=?", (name, did))
        return old["name"] or old["about"], name or old["about"]

    def end(self, did: str, reason: str) -> str:
        row = self._device(did)
        with self.lock, self.db:
            self.db.execute("UPDATE devices SET ended=?, reason=? WHERE id=? AND ended IS NULL", (time.time(), reason, did))
        return row["name"] or row["about"]

    def end_others(self, keep: str, reason: str) -> int:
        with self.lock, self.db:
            return self.db.execute("UPDATE devices SET ended=?, reason=? WHERE id<>? AND ended IS NULL", (time.time(), reason, keep)).rowcount

    def end_old_locks(self, lock: str):
        """After the password setting changes, no earlier sign-in counts."""
        with self.lock, self.db:
            self.db.execute("UPDATE devices SET ended=?, reason='The password setting changed' WHERE lock<>? AND ended IS NULL", (time.time(), lock))

    # ---------- events ----------

    def record(self, kind: str, text: str, detail: str | None = None, device: str | None = None, ip: str | None = None, about: str | None = None):
        with self.lock, self.db:
            self.db.execute("INSERT INTO events (at, device, kind, text, detail, ip, about) VALUES (?,?,?,?,?,?,?)",
                            (time.time(), device, kind, clean(text), clean(detail, 600) or None, ip, about))

    def events(self, device: str | None = None, kind: str | None = None, before: int | None = None) -> dict:
        where, args = ["1=1"], []
        for clause, value in (("e.device=?", device), ("e.kind=?", kind if kind in KINDS else None), ("e.id<?", before)):
            if value:
                where.append(clause)
                args.append(value)
        with self.lock:
            rows = self.db.execute("SELECT e.id, e.at, e.device, e.kind, e.text, e.detail, COALESCE(e.ip, '') ip, COALESCE(d.name, d.about, e.about, 'File bench') who"
                                   f" FROM events e LEFT JOIN devices d ON d.id=e.device WHERE {' AND '.join(where)} ORDER BY e.id DESC LIMIT ?",
                                   (*args, PAGE + 1)).fetchall()
        return {"events": [dict(r) for r in rows[:PAGE]], "more": len(rows) > PAGE}

    def tidy(self):
        now = time.time()
        with self.lock, self.db:
            self.db.execute("UPDATE devices SET ended=created+?, reason='Expired after 30 days' WHERE ended IS NULL AND created<?",
                            (SESSION_DAYS * 86400, now - SESSION_DAYS * 86400))
            self.db.execute("DELETE FROM events WHERE at<?", (now - KEEP_DAYS * 86400,))
            self.db.execute("DELETE FROM devices WHERE ended<?", (now - KEEP_DAYS * 86400,))
            self.db.execute("DELETE FROM events WHERE device IS NULL AND kind='problem' AND id NOT IN"
                            " (SELECT id FROM events WHERE device IS NULL AND kind='problem' ORDER BY id DESC LIMIT ?)", (MAX_FAILED,))


# ---------- wording ----------

def size_text(n):
    return f"{n} bytes" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def names(items) -> str:
    items = list(items)
    return ", ".join(items[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")


def _kb(v):
    v = float(v)
    return f"{v / 1024:g} MB" if v >= 1024 else f"{v:g} KB"


def tool_text(tool, files, opts, made) -> tuple[str, str]:
    """What a tool did, in words. Only known settings are written down, never a password or typed text."""
    files = list(files)
    given = names(files)
    fmt = str(opts.get("format", "")).upper().replace("DOCX", "Word").replace("TXT", "text")
    text = {"convert": f"Converted {given} to {fmt}", "merge": f"Merged {given}", "compress": f"Made {given} smaller", "organise": f"Arranged pages of {given}",
            "split": f"Split {given}", "resize": f"Changed page size of {given}", "number": f"Added page numbers to {given}", "watermark": f"Added a watermark to {given}",
            "protect": f"Added a password to {given}", "unlock": f"Removed the password from {given}"}.get(tool, tool)
    bits = [f"Made {', '.join(f'{o.name} ({size_text(len(o.data))})' for o in made)}"]
    try:
        if tool == "convert" and len(files) > 1:
            bits.append("merged into one file" if opts.get("merge") else "kept separate")
        if opts.get("min_kb"):
            bits.append(f"min {_kb(opts['min_kb'])}")
        if opts.get("target_kb"):
            bits.append(f"max {_kb(opts['target_kb'])}")
        if opts.get("page_size") and (tool == "resize" or fmt == "PDF"):
            bits.append(f"page size {opts['page_size']}")
        if fmt not in ("PDF", "Word", "text") and (opts.get("width") or opts.get("height")):
            bits.append(f"{opts.get('width') or 'auto'} x {opts.get('height') or 'auto'} pixels")
        if opts.get("pages") and tool == "convert":
            bits.append(f"pages {opts['pages']}")
    except (TypeError, ValueError):
        pass
    return text, ", ".join(bits)


EDITS = {"add_text": "Added text", "add_image": "Added a picture", "change_image": "Changed a picture", "delete_image": "Deleted a picture", "erase": "Erased an area"}


def edit_text(op) -> str:
    kind = op.get("type")
    done = ("Changed text" if str(op.get("text") or "").strip() else "Removed text") if kind == "text" else EDITS.get(kind, "Made a change")
    return f"{done} on page {op.get('page')}"
