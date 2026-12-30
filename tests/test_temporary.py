"""The temporary site: no lasting disk, and any request may reach a different copy of the server."""
import base64
import json
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import temporary as temp
from app.main import create_app
from tests.conftest import make_pdf, photo, to_bytes

PASSWORD, SECRET = "correct horse battery", "s" * 40
AT = {"x-forwarded-for": "9.9.9.9"}


def copy(folder, secret=SECRET, password=PASSWORD):
    folder.mkdir(exist_ok=True)
    return TestClient(create_app(password, folder, secure_cookie=False, temporary=True, secret=secret), follow_redirects=False, headers=AT)


@pytest.fixture
def pair(tmp_path):
    """Two copies of the site. The visitor signed in on the first only."""
    a, b = copy(tmp_path / "a"), copy(tmp_path / "b")
    assert a.post("/api/login", json={"password": PASSWORD}).status_code == 200
    b.cookies.update(a.cookies)
    return a, b


def up(web, data, name):
    r = web.post("/api/upload", files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()


def test_needs_a_real_secret(tmp_path, monkeypatch):
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    for bad in (None, "short"):
        with pytest.raises(RuntimeError, match="SESSION_SECRET"):
            create_app(PASSWORD, tmp_path, temporary=True, secret=bad)


def test_sign_in_works_on_every_copy(pair, tmp_path):
    a, b = pair
    assert b.get("/api/files").status_code == 200
    assert [d["current"] for d in b.get("/api/devices").json()["devices"]] == [True]
    for other in (copy(tmp_path / "c", secret="x" * 40), copy(tmp_path / "d", password="another password")):
        other.cookies.update(a.cookies)
        assert other.get("/api/files").status_code == 401


def test_changed_old_and_made_up_passes_fail(pair):
    a, b = pair
    token = a.cookies["session"]
    body, _, mark = token.partition(".")
    did, about, kind, made = json.loads(base64.urlsafe_b64decode(body))
    longer = base64.urlsafe_b64encode(json.dumps([did, about, kind, made + 9]).encode()).decode()
    lock = "l" * 64
    assert temp.read_pass(lock, temp.make_pass(lock, "d", "PC", "computer", time.time()))["id"] == "d"
    assert temp.read_pass(lock, temp.make_pass(lock, "d", "PC", "computer", time.time() - 25 * 3600)) is None
    for bad in (f"{longer}.{mark}", f"{body}.", body, "a.b", ".", "é.é", ""):
        assert temp.read_pass(lock, bad) is None
        b.cookies.clear()
        r = b.get("/api/files", headers={"cookie": f"session={bad}".encode()})
        assert r.status_code == 401, bad


def test_guessers_are_slowed_by_their_own_address(pair):
    _, b = pair
    for _ in range(5):
        assert b.post("/api/login", json={"password": "nope"}, headers={"x-forwarded-for": "6.6.6.6"}).status_code == 401
    assert b.post("/api/login", json={"password": PASSWORD}, headers={"x-forwarded-for": "6.6.6.6"}).status_code == 429
    assert b.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_size_limit_and_about(pair):
    a, _ = pair
    assert a.get("/api/about").json() == {"temporary": True, "max_mb": 4}
    assert a.post("/api/upload", files={"file": ("big.png", b"x" * (4 * 1024 * 1024 + 1))}).status_code == 400


def test_no_favourites_or_remote_sign_out(pair):
    a, _ = pair
    f = up(a, to_bytes(photo(200, 200)), "a.png")
    done = a.post("/api/run/convert", json={"files": [f["id"]], "options": {"format": "jpg"}}).json()["files"][0]
    r = a.patch(f"/api/files/{done['id']}", json={"favourite": True})
    assert r.status_code == 400 and "own server" in r.json()["error"]
    assert a.patch(f"/api/files/{done['id']}", json={"name": "New"}).json()["name"] == "New.jpg"
    assert a.post("/api/devices/end-others").status_code == 400


def test_a_file_can_be_handed_back(pair):
    a, b = pair
    data = to_bytes(photo(300, 200))
    f = up(a, data, "Trip.png")
    ask = {"files": [f["id"]], "options": {"format": "jpg"}}
    r = b.post("/api/run/convert", json=ask)
    assert r.status_code == 410 and r.json()["gone"] == f["id"]
    give = lambda **k: b.post("/api/restore", data={"id": f["id"], "name": f["name"], "kind": "upload", **k}, files={"file": ("file", data)})
    assert give().json()["id"] == f["id"] and give().status_code == 200
    assert b.post("/api/run/convert", json=ask).json()["files"][0]["name"] == "Trip.jpg"
    assert give(id="../../secret").status_code == 422 and give(kind="x").status_code == 422
    assert b.post("/api/restore", data={"id": "0" * 24, "name": "x.png", "kind": "upload"}, files={"file": ("file", b"not a picture")}).status_code == 400


def test_an_edit_carries_on_elsewhere(pair):
    a, b = pair
    f = up(a, make_pdf(2), "Report.pdf")
    s = a.post("/api/edit", json={"file": f["id"]}).json()
    url = f"/api/edit/{s['id']}"

    def write(web, text, version):
        return web.post(url + "/apply", data={"change": json.dumps({"type": "add_text", "page": 1, "x": 80, "y": 300, "text": text, "size": 14, "color": "#000000", "like": ""}), "version": version})

    def hand_over(src, dst, v):
        data = src.get(f"{url}/backup?v={v}").content
        assert dst.post(url + "/restore", data={"name": s["name"], "version": v}, files={"file": ("file", data)}).status_code == 200

    v = write(a, "first words", 0).json()["version"]
    r = write(b, "second words", v)
    assert r.status_code == 410 and r.json()["gone"] == f"edit/{s['id']}"
    hand_over(a, b, v)
    v2 = write(b, "second words", v).json()["version"]
    # the first copy is now behind, and must say so instead of showing the old page
    for path in (f"{url}?v={v2}", f"{url}/page/1?v={v2}", f"{url}/page/1/image?v={v2}"):
        assert a.get(path).status_code == 410, path
    assert a.post(f"{url}/save?v={v2}").status_code == 410
    hand_over(b, a, v2)
    text = " ".join(p["text"] for p in a.get(f"{url}/page/1?v={v2}").json()["pieces"])
    assert "first words" in text and "second words" in text


def test_big_replies_stay_under_the_limit(pair, monkeypatch):
    a, _ = pair
    f = up(a, to_bytes(photo(900, 700), "JPEG", quality=90), "a.jpg")
    assert a.get(f"/api/files/{f['id']}/preview?width=900").headers["content-type"] == "image/png"
    monkeypatch.setattr(temp, "MAX_PICTURE", 1000)
    assert a.get(f"/api/files/{f['id']}/preview?width=900").headers["content-type"] == "image/jpeg"
    part = a.get(f"/api/files/{f['id']}/download?keep=true", headers={"range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100


def test_the_full_site_is_unchanged(tmp_path):
    web = TestClient(create_app(PASSWORD, tmp_path, secure_cookie=False, max_mb=5), follow_redirects=False)
    web.post("/api/login", json={"password": PASSWORD})
    assert web.get("/api/about").json() == {"temporary": False, "max_mb": 5}
    f = up(web, to_bytes(photo(200, 200)), "a.png")
    done = web.post("/api/run/convert", json={"files": [f["id"]], "options": {"format": "jpg"}}).json()["files"][0]
    assert web.patch(f"/api/files/{done['id']}", json={"favourite": True}).json()["favourite"] is True
    assert web.get("/api/files/" + "0" * 24 + "/download").status_code == 400
    assert web.post("/api/restore", data={"id": "0" * 24, "name": "a.png", "kind": "upload"}, files={"file": ("file", b"x")}).status_code == 400
    assert web.get("/api/edit/" + "0" * 24 + "/backup?v=0").status_code == 400


ROOT = Path(__file__).parent.parent
VERCEL = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_vercel_installs_the_same_versions():
    assert sorted(VERCEL["project"]["dependencies"]) == sorted((ROOT / "requirements.txt").read_text(encoding="utf-8").split())


def test_nothing_needs_the_packages_vercel_leaves_out():
    left_out = VERCEL["tool"]["uv"]["exclude-dependencies"]
    code = f"""
import sys
for name in {left_out!r} + ["google.protobuf", "flatbuffers"]:
    sys.modules[name] = None  # importing it now fails, as it would there
from app import pdfs
from tests.conftest import make_pdf
assert pdfs.to_docx(make_pdf(2))[:2] == b"PK"
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
