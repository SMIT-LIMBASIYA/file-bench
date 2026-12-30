"""Files on disk with a small database. Results are history; uploads are temporary."""
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from .errors import Missing, UserError

HISTORY = 10
UPLOAD_HOURS = 24


def safe_name(name: str) -> str:
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', "_", (name or "").strip()).strip(". ")
    stem, dot, ext = name.rpartition(".")
    if dot and len(ext) <= 8:
        return f"{(stem or 'file')[:120]}.{ext}"
    return name[:120] or "file"


class Store:
    def __init__(self, root: Path, removed=lambda name, why: None):
        self.removed = removed
        self.files = root / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / "files.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS files (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, name TEXT NOT NULL,"
            " kind TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, pages INTEGER, created REAL NOT NULL,"
            " favourite INTEGER NOT NULL DEFAULT 0, tool TEXT)")
        self.db.commit()

    def add(self, data: bytes, name: str, mime: str, kind="result", pages=None, tool=None, fid=None) -> dict:
        """fid is for putting back a file that already had an id."""
        with self.lock:
            if fid and self.db.execute("SELECT 1 FROM files WHERE id=?", (fid,)).fetchone():
                return self.get(fid)
            fid = fid or secrets.token_hex(12)
            (self.files / fid).write_bytes(data)
            self.db.execute("INSERT INTO files (id, name, kind, mime, size, pages, created, tool) VALUES (?,?,?,?,?,?,?,?)",
                            (fid, safe_name(name), kind, mime, len(data), pages, time.time(), tool))
            self._trim()
            self.db.commit()
            return self.get(fid)

    def _trim(self):
        """Keep the newest results. Favourites are extra."""
        old = self.db.execute("SELECT id, name FROM files WHERE kind='result' AND favourite=0 ORDER BY seq DESC LIMIT -1 OFFSET ?", (HISTORY,)).fetchall()
        for row in old:
            self._drop(row["id"])
            self.removed(row["name"], f"Only the last {HISTORY} are kept")

    def _drop(self, fid):
        self.db.execute("DELETE FROM files WHERE id=?", (fid,))
        (self.files / fid).unlink(missing_ok=True)

    def get(self, fid: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not row:
            raise Missing("That file is no longer here. Add it again.", fid)
        return {**{k: row[k] for k in row.keys() if k != "seq"}, "favourite": bool(row["favourite"])}

    def path(self, fid: str) -> Path:
        path = self.files / self.get(fid)["id"]
        if not path.exists():
            raise Missing("That file is no longer here. Add it again.", fid)
        return path

    def read(self, fid: str) -> bytes:
        return self.path(fid).read_bytes()

    def results(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id FROM files WHERE kind='result' ORDER BY seq DESC").fetchall()
            return [self.get(r["id"]) for r in rows]

    def set_favourite(self, fid: str, on: bool) -> dict:
        with self.lock:
            now = self.get(fid)
            if now["kind"] != "result":
                raise UserError("Only finished files can be favourites.")
            if on:
                self.db.execute("UPDATE files SET favourite=1 WHERE id=?", (fid,))
            elif now["favourite"]:
                # It rejoins as the newest, so un-starring an old file doesn't delete that same file
                top = self.db.execute("SELECT MAX(seq) FROM files").fetchone()[0]
                self.db.execute("UPDATE files SET favourite=0, seq=? WHERE id=?", (top + 1, fid))
                self._trim()
            self.db.commit()
            return self.get(fid)

    def rename(self, fid: str, name: str) -> dict:
        with self.lock:
            now = self.get(fid)
            ext = now["name"].rpartition(".")[2]
            name = safe_name(name)
            if not name.lower().endswith("." + ext.lower()):
                name = safe_name(f"{name}.{ext}")
            self.db.execute("UPDATE files SET name=? WHERE id=?", (name, fid))
            self.db.commit()
            return self.get(fid)

    def delete(self, fid: str):
        with self.lock:
            self.get(fid)
            self._drop(fid)
            self.db.commit()

    def clean(self):
        """Remove old uploads, and any file the database doesn't know."""
        with self.lock:
            limit = time.time() - UPLOAD_HOURS * 3600
            for row in self.db.execute("SELECT id, name FROM files WHERE kind='upload' AND created<?", (limit,)).fetchall():
                self._drop(row["id"])
                self.removed(row["name"], f"Uploads are kept for {UPLOAD_HOURS} hours")
            self.db.commit()
            known = {r["id"] for r in self.db.execute("SELECT id FROM files")}
            for f in self.files.iterdir():
                if f.name not in known and f.stat().st_mtime < time.time() - 3600:
                    f.unlink(missing_ok=True)
