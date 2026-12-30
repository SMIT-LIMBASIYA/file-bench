"""Editing sessions. Each change saves a full copy, so undo is exact and a crash loses nothing."""
import json
import re
import secrets
import shutil
import time
from pathlib import Path

import pymupdf

from . import editor, pdfs
from .errors import UserError

MAX_VERSIONS = 40
MAX_BYTES = 600 * 1024 * 1024
KEEP_HOURS = 48


class Sessions:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def open(self, data: bytes, name: str) -> dict:
        doc = pdfs.open_pdf(data, name)
        pdfs._flatten_rotation(doc)
        sid = secrets.token_hex(12)
        folder = self.root / sid
        folder.mkdir()
        doc.save(folder / "0.pdf", garbage=1, deflate=True)
        meta = {"name": name, "versions": [0], "at": 0, "next": 1, "pages": doc.page_count}
        self._write(sid, meta)
        return self.state(sid, meta)

    def _folder(self, sid) -> Path:
        folder = self.root / sid
        if not re.fullmatch(r"[0-9a-f]{24}", sid) or not (folder / "meta.json").exists():
            raise UserError("This editing session has ended. Open the PDF again.")
        return folder

    def _read(self, sid):
        return json.loads((self._folder(sid) / "meta.json").read_text("utf-8"))

    def _write(self, sid, meta):
        folder = self.root / sid
        tmp = folder / "meta.tmp"
        tmp.write_text(json.dumps(meta), "utf-8")
        tmp.replace(folder / "meta.json")

    def state(self, sid, meta=None) -> dict:
        meta = meta or self._read(sid)
        at = meta["at"]
        return {"id": sid, "name": meta["name"], "pages": meta["pages"], "version": meta["versions"][at],
                "can_undo": at > 0, "can_redo": at < len(meta["versions"]) - 1}

    def document(self, sid) -> pymupdf.Document:
        meta = self._read(sid)
        return pymupdf.open(stream=(self._folder(sid) / f"{meta['versions'][meta['at']]}.pdf").read_bytes(), filetype="pdf")

    def apply(self, sid, op, version, data=None) -> dict:
        folder, meta = self._folder(sid), self._read(sid)
        if version != meta["versions"][meta["at"]]:
            raise UserError("This PDF was changed in another tab. Reload the page to continue.")
        doc = self.document(sid)
        notes = editor.apply(doc, op, data)
        for old in meta["versions"][meta["at"] + 1:]:
            (folder / f"{old}.pdf").unlink(missing_ok=True)
        meta["versions"] = meta["versions"][: meta["at"] + 1]
        new = meta["next"]
        doc.save(folder / f"{new}.pdf", garbage=1, deflate=True)
        meta["versions"].append(new)
        meta["next"] = new + 1
        size = (folder / f"{new}.pdf").stat().st_size
        while len(meta["versions"]) > 2 and (len(meta["versions"]) > MAX_VERSIONS or size * len(meta["versions"]) > MAX_BYTES):
            (folder / f"{meta['versions'].pop(0)}.pdf").unlink(missing_ok=True)
        meta["at"] = len(meta["versions"]) - 1
        self._write(sid, meta)
        return {**self.state(sid, meta), "notes": notes}

    def step(self, sid, by) -> dict:
        meta = self._read(sid)
        meta["at"] = max(0, min(len(meta["versions"]) - 1, meta["at"] + by))
        self._write(sid, meta)
        return self.state(sid, meta)

    def export(self, sid) -> bytes:
        return pdfs.save(self.document(sid))

    def clean(self):
        limit = time.time() - KEEP_HOURS * 3600
        for folder in self.root.iterdir():
            meta = folder / "meta.json"
            if folder.is_dir() and (meta if meta.exists() else folder).stat().st_mtime < limit:
                shutil.rmtree(folder, ignore_errors=True)
