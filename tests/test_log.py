import re
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import auth as auth_module
from app.activity import describe
from app.main import create_app
from tests.conftest import make_pdf, photo, to_bytes

PATTERN = "WORD_{date}_WORD"
PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Mobile/15E148 Safari/604.1"


def password():
    return PATTERN.replace("{date}", datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d_%m_%Y"))


@pytest.fixture
def app(tmp_path):
    return create_app(PATTERN, tmp_path, secure_cookie=False, timezone="Asia/Kolkata")


def device(app, agent=PC, ip="10.0.0.1"):
    web = TestClient(app, headers={"user-agent": agent}, client=(ip, 1), follow_redirects=False)
    assert web.post("/api/login", json={"password": password()}).status_code == 200
    return web


def texts(web, **params):
    return [e["text"] for e in web.get("/api/log", params=params).json()["events"]]


def freeze(monkeypatch, moment):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)
    monkeypatch.setattr(auth_module, "datetime", Clock)


def test_password_follows_the_date_in_the_chosen_timezone(app, monkeypatch):
    web = TestClient(app)
    try_ = lambda p: web.post("/api/login", json={"password": p}).status_code
    # 20:00 UTC on the 30th is already the 31st in India
    freeze(monkeypatch, datetime(2026, 12, 30, 20, 0, tzinfo=ZoneInfo("UTC")))
    assert try_("WORD_30_12_2026_WORD") == 401
    assert try_("WORD_31_12_2026_WORD") == 200
    assert web.get("/api/files").status_code == 200
    freeze(monkeypatch, datetime(2027, 1, 1, 20, 0, tzinfo=ZoneInfo("UTC")))
    assert web.get("/api/files").status_code == 200  # a new day doesn't interrupt a signed-in device
    assert try_("WORD_31_12_2026_WORD") == 401 and try_("WORD_02_01_2027_WORD ") == 200
    assert try_(PATTERN) == 401


def test_bad_settings_refuse_to_start(tmp_path):
    for args in (("{date}", None), ("short", None), (PATTERN, "Mars/Base")):
        with pytest.raises(RuntimeError):
            create_app(args[0], tmp_path, timezone=args[1])


def test_devices_are_listed_named_and_signed_out(app):
    pc, phone, tab = device(app), device(app, PHONE, "10.0.0.2"), device(app, PC, "10.0.0.3")
    seen = pc.get("/api/devices").json()["devices"]
    assert [d["ip"] for d in seen] == ["10.0.0.1", "10.0.0.3", "10.0.0.2"] and seen[0]["current"]
    assert seen[2]["about"] == "Safari on iPhone" and seen[2]["kind"] == "phone" and "token" not in seen[0]
    pid = seen[2]["id"]
    pc.patch(f"/api/devices/{pid}", json={"name": "My\x00 phone"})
    out = pc.post(f"/api/devices/{pid}/end").json()["devices"]
    assert out[-1]["name"] == "My phone" and out[-1]["ended"]
    assert phone.get("/api/files").status_code == 401 and tab.get("/api/files").status_code == 200
    pc.post("/api/devices/end-others")
    assert tab.get("/api/files").status_code == 401 and pc.get("/api/files").status_code == 200


def test_signing_out_ends_the_session_for_a_copied_cookie(app):
    web = device(app)
    copy = dict(web.cookies)
    web.post("/api/logout")
    thief = TestClient(app, cookies=copy)
    assert thief.get("/api/files").status_code == 401


def test_every_action_is_recorded(app):
    web = device(app)
    src = web.post("/api/upload", files={"file": ("a.png", to_bytes(photo(60, 40)))}).json()["id"]
    f = web.post("/api/run/convert", json={"files": [src], "options": {"format": "pdf", "min_kb": 20, "target_kb": 50, "page_size": "a4"}}).json()["files"][0]
    web.get(f"/api/files/{f['id']}/download")
    web.patch(f"/api/files/{f['id']}", json={"name": "b"})
    web.patch(f"/api/files/{f['id']}", json={"favourite": True})
    pdf = web.post("/api/upload", files={"file": ("r.pdf", make_pdf(2))}).json()["id"]
    s = web.post("/api/edit", json={"file": pdf}).json()
    piece = web.get(f"/api/edit/{s['id']}/page/1").json()["pieces"][0]
    web.post(f"/api/edit/{s['id']}/apply", data={"change": '{"type":"text","page":1,"id":"%s","text":"private words"}' % piece["id"], "version": 0})
    web.post(f"/api/edit/{s['id']}/undo")
    web.post(f"/api/edit/{s['id']}/redo")
    web.post(f"/api/edit/{s['id']}/save")
    web.delete(f"/api/files/{f['id']}")
    web.post("/api/upload", files={"file": ("bad.pdf", b"nope")})
    assert texts(web)[::-1] == [
        "Signed in", "Uploaded a.png", "Converted a.png to PDF", "Downloaded a.pdf", "Renamed a.pdf to b.pdf", "Added b.pdf to favourites", "Uploaded r.pdf",
        "Opened r.pdf in the editor", "Changed text on page 1", "Undid a change", "Redid a change", "Saved r-edited.pdf", "Deleted b.pdf", "Couldn't add a file"]
    detail = next(e["detail"] for e in web.get("/api/log", params={"kind": "tool"}).json()["events"])
    assert detail == "Made a.pdf (20 KB), min 20 KB, max 50 KB, page size a4"
    assert "private words" not in str(web.get("/api/log").json())


def test_automatic_removal_is_recorded(app):
    web = device(app)
    src = web.post("/api/upload", files={"file": ("a.png", to_bytes(photo(20, 20)))}).json()["id"]
    for _ in range(11):
        web.post("/api/run/convert", json={"files": [src], "options": {"format": "jpg"}})
    assert texts(web).count("Removed a.jpg automatically") == 1


def test_passwords_are_never_stored(app, tmp_path):
    web = device(app)
    web.post("/api/login", json={"password": "my-other-secret"})
    pdf = web.post("/api/upload", files={"file": ("r.pdf", make_pdf(1))}).json()["id"]
    web.post("/api/run/protect", json={"files": [pdf], "options": {"password": "pdf-secret"}})
    token = web.cookies["session"]
    dump = "\n".join(sqlite3.connect(tmp_path / "log.db").iterdump())
    for secret in ("my-other-secret", "pdf-secret", token, password()):
        assert secret not in dump
    assert "Wrong password" in dump and "Added a password to r.pdf" in dump


def test_failed_tries_and_lockout_are_recorded_once(app):
    web, bad = device(app), TestClient(app, headers={"user-agent": PHONE}, client=("6.6.6.6", 1))
    for _ in range(8):
        bad.post("/api/login", json={"password": "x"})
    events = web.get("/api/log", params={"kind": "problem"}).json()["events"]
    assert [e["text"] for e in events] == ["Locked out after 5 wrong passwords"] + ["Wrong password"] * 4
    assert events[0]["ip"] == "6.6.6.6" and events[0]["who"] == "Safari on iPhone"


def test_log_filters_pages_and_cannot_be_changed(app):
    web, phone = device(app), device(app, PHONE, "10.0.0.2")
    src = web.post("/api/upload", files={"file": ("a.png", to_bytes(photo(20, 20)))}).json()["id"]
    f = web.post("/api/run/convert", json={"files": [src], "options": {"format": "jpg"}}).json()["files"][0]["id"]
    for _ in range(70):
        web.get(f"/api/files/{f}/download")
    first = web.get("/api/log").json()
    rest = web.get("/api/log", params={"before": first["events"][-1]["id"]}).json()
    assert len(first["events"]) == 60 and first["more"] and not rest["more"]
    assert len({e["id"] for e in first["events"] + rest["events"]}) == 60 + len(rest["events"]) == 74
    me = next(d for d in web.get("/api/devices").json()["devices"] if not d["current"])
    assert texts(web, device=me["id"]) == ["Signed in"]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert web.request(method, "/api/log").status_code == 405
    assert web.get("/api/log", params={"device": "' OR 1=1 --"}).json()["events"] == []


def test_address_change_is_noted_once(app):
    web = device(app)
    for ip in ("10.9.9.9", "10.0.0.1", "10.9.9.9", "10.0.0.1"):
        TestClient(app, cookies=dict(web.cookies), client=(ip, 1)).get("/api/files")
    assert texts(web).count("Moved to another network") == 1


def test_old_sessions_and_events_are_tidied(app, tmp_path):
    web = device(app)
    db = sqlite3.connect(tmp_path / "log.db")
    db.execute("UPDATE devices SET created=?", (time.time() - 31 * 86400,))
    db.commit()
    assert web.get("/api/files").status_code == 401


@pytest.mark.parametrize("agent, model, want", [
    (PC, "", ("Chrome on Windows PC", "computer")), (PHONE, "", ("Safari on iPhone", "phone")),
    ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36", "", ("Chrome on Android phone", "phone")),
    ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36", '"Pixel 9"', ("Chrome on Pixel 9", "phone")),
    ("Mozilla/5.0 (Linux; Android 15; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/27.0 Chrome/125.0.0.0 Safari/537.36", "", ("Samsung Internet on SM-X710", "tablet")),
    (PC + " Edg/140.0.0.0", "", ("Edge on Windows PC", "computer")), ("curl/8.0", "", ("Unknown device", "computer")), ("", "", ("Unknown device", "computer"))])
def test_device_names(agent, model, want):
    assert describe(agent, model) == want
