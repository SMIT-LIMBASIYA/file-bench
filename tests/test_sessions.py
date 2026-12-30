import os
import time
from pathlib import Path

import pytest

from app import editor
from app.errors import UserError
from app.sessions import Sessions

WORD = (Path(__file__).parent / "samples" / "word.pdf").read_bytes()


def line(s, sid):
    return next(p for p in editor.read_page(s.document(sid), 1)["pieces"] if p["text"].startswith("Total"))


def change(s, sid, version, text):
    return s.apply(sid, {"type": "text", "page": 1, "id": line(s, sid)["id"], "text": text}, version)


def test_undo_redo_and_branching(tmp_path):
    s = Sessions(tmp_path)
    st = s.open(WORD, "w.pdf")
    sid = st["id"]
    st = change(s, sid, st["version"], "Total amount: 1")
    st = change(s, sid, st["version"], "Total amount: 2")
    assert st["can_undo"] and not st["can_redo"]
    st = s.step(sid, -1)
    assert line(s, sid)["text"] == "Total amount: 1" and st["can_redo"]
    st = s.step(sid, -1)
    assert line(s, sid)["text"] == "Total amount: 12,500" and not st["can_undo"]
    st = s.step(sid, 1)
    st = change(s, sid, st["version"], "Total amount: 5")
    assert not st["can_redo"] and line(s, sid)["text"] == "Total amount: 5"


def test_stale_change_is_refused(tmp_path):
    s = Sessions(tmp_path)
    st = s.open(WORD, "w.pdf")
    change(s, st["id"], st["version"], "Total amount: 1")
    with pytest.raises(UserError, match="another tab"):
        change(s, st["id"], st["version"], "Total amount: 2")


@pytest.mark.parametrize("sid", ["../../etc", "", "a" * 24])
def test_unknown_session(tmp_path, sid):
    with pytest.raises(UserError):
        Sessions(tmp_path).document(sid)


def test_old_sessions_are_removed(tmp_path):
    s = Sessions(tmp_path)
    st = s.open(WORD, "w.pdf")
    s.clean()
    assert (tmp_path / st["id"]).exists()
    old = time.time() - 72 * 3600
    os.utime(tmp_path / st["id"] / "meta.json", (old, old))
    s.clean()
    assert not (tmp_path / st["id"]).exists()
