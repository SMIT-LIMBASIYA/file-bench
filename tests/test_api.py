import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_pdf, photo, to_bytes

PASSWORD = "correct horse battery"
WORD = (Path(__file__).parent / "samples" / "word.pdf").read_bytes()


@pytest.fixture
def anon(tmp_path):
    return TestClient(create_app(PASSWORD, tmp_path, secure_cookie=False, max_mb=5), follow_redirects=False)


@pytest.fixture
def web(anon):
    assert anon.post("/api/login", json={"password": PASSWORD}).status_code == 200
    return anon


def up(web, data, name):
    r = web.post("/api/upload", files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def run(web, tool, ids, **options):
    r = web.post(f"/api/run/{tool}", json={"files": ids, "options": options})
    assert r.status_code == 200, r.text
    return r.json()["files"]


def test_every_route_is_locked(anon):
    skip = {"/login", "/api/login", "/health", "/static"}
    checked = 0
    for route in anon.app.routes:
        if route.path in skip:
            continue
        path = route.path.replace("{number}", "1").replace("{fid}", "x").replace("{sid}", "x").replace("{tool}", "convert").replace("{action}", "undo")
        for method in route.methods - {"HEAD"}:
            r = anon.request(method, path)
            assert r.status_code in (401, 303), (method, path, r.status_code)
            checked += 1
    assert checked >= 15
    assert anon.get("/static/app.js").status_code == 303
    assert anon.get("/openapi.json").status_code == 303


def test_wrong_password_and_throttle(anon):
    for _ in range(5):
        assert anon.post("/api/login", json={"password": "nope"}).status_code == 401
    assert anon.post("/api/login", json={"password": PASSWORD}).status_code == 429


def test_forged_and_logged_out_cookies(web):
    assert web.get("/api/files").status_code == 200
    web.post("/api/logout")
    assert web.get("/api/files").status_code == 401
    web.cookies.set("session", "9999999999.aa.bb")
    assert web.get("/api/files").status_code == 401


def test_changing_the_password_signs_out(web, tmp_path):
    other = TestClient(create_app("another long password", tmp_path, secure_cookie=False))
    other.cookies = web.cookies
    assert other.get("/api/files").status_code == 401


def test_short_password_refuses_to_start(tmp_path):
    with pytest.raises(RuntimeError):
        create_app("short", tmp_path)


def test_other_sites_cannot_post(web):
    assert web.post("/api/logout", headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/logout", headers={"origin": "http://testserver"}).status_code == 200


def test_eleventh_result_removes_the_oldest(web):
    src = up(web, to_bytes(photo(40, 30)), "a.png")
    made = [run(web, "convert", [src], format="jpg")[0]["id"] for _ in range(11)]
    ids = [f["id"] for f in web.get("/api/files").json()["files"]]
    assert ids == made[:0:-1] and len(ids) == 10
    assert web.get(f"/api/files/{made[0]}/download").status_code == 400
    assert web.get(f"/api/files/{src}/preview").status_code == 200


def test_favourites_are_extra_and_unstarring_keeps_the_file(web):
    src = up(web, to_bytes(photo(40, 30)), "a.png")
    first = run(web, "convert", [src], format="jpg")[0]["id"]
    assert web.patch(f"/api/files/{first}", json={"favourite": True}).json()["favourite"]
    later = [run(web, "convert", [src], format="jpg")[0]["id"] for _ in range(12)]
    files = web.get("/api/files").json()["files"]
    assert len(files) == 11 and first in [f["id"] for f in files]
    web.patch(f"/api/files/{first}", json={"favourite": False})
    ids = [f["id"] for f in web.get("/api/files").json()["files"]]
    assert ids[0] == first and len(ids) == 10 and later[2] not in ids


def test_rename_and_delete(web):
    f = run(web, "convert", [up(web, to_bytes(photo(40, 30)), "a.png")], format="jpg")[0]
    assert web.patch(f"/api/files/{f['id']}", json={"name": "../my photo"}).json()["name"] == "_my photo.jpg"
    assert web.delete(f"/api/files/{f['id']}").status_code == 200
    assert web.get("/api/files").json()["files"] == []


def test_convert_options_reach_the_engine(web):
    ids = [up(web, to_bytes(photo(900, 700, s)), f"{s}.png") for s in (1, 2)]
    out = run(web, "convert", ids, format="pdf", page_size="a4", target_kb=120, merge=True)[0]
    assert out["pages"] == 2 and out["size"] <= 120 * 1024 and out["note"] is None
    out = run(web, "convert", ids, format="webp", width=100, target_kb=5)[0]
    assert out["name"] == "converted.zip"
    data = web.get(f"/api/files/{out['id']}/download").content
    assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["___1___1KB___.webp", "___2___1KB___.webp"]


def test_missed_target_is_said(web):
    out = run(web, "convert", [up(web, make_pdf(3), "r.pdf")], format="pdf", target_kb=1)[0]
    assert "wasn't possible" in out["note"]


def test_download_name_is_safe(web):
    f = run(web, "convert", [up(web, to_bytes(photo(40, 30)), 'रिपोर्ट "x".png')], format="jpg")[0]
    head = web.get(f"/api/files/{f['id']}/download").headers["content-disposition"]
    assert head.startswith("attachment; filename*=UTF-8''%E0")


@pytest.mark.parametrize("data,name", [(b"", "a.png"), (b"hello", "a.png"), (b"%PDF-1.4 junk", "a.pdf"), (b"x" * (5 * 1024 * 1024 + 10), "big.png"), (b"MZ\x90", "a.exe")])
def test_bad_uploads(web, data, name):
    r = web.post("/api/upload", files={"file": (name, data)})
    assert r.status_code in (400, 413) and r.json()["error"]


def test_misnamed_file_still_works(web):
    fid = up(web, make_pdf(1), "really-a-pdf.png")
    assert run(web, "convert", [fid], format="png")[0]["name"] == "really-a-pdf-1.png"


@pytest.mark.parametrize("tool,options", [
    ("split", {}), ("organise", {"order": [{"page": 2, "rotate": 90}]}), ("compress", {"level": "high"}), ("resize", {"page_size": "a5"}),
    ("watermark", {"text": "Draft"}), ("number", {}), ("protect", {"password": "abc"}), ("unlock", {}), ("convert", {"format": "docx"}), ("convert", {"format": "txt"}),
])
def test_every_pdf_tool_runs(web, tool, options):
    assert run(web, tool, [up(web, make_pdf(2), "r.pdf")], **options)[0]["size"] > 0


@pytest.mark.parametrize("tool,options", [
    ("nope", {}), ("convert", {"format": "exe"}), ("convert", {"format": "png", "width": "abc"}), ("convert", {"format": "pdf", "page_size": "b9"}),
    ("convert", {"format": "pdf", "page_size": "custom"}), ("organise", {"order": [{"x": 1}]}), ("split", {"groups": "7-9"}), ("watermark", {}), ("merge", {}),
])
def test_bad_options_are_explained(web, tool, options):
    r = web.post(f"/api/run/{tool}", json={"files": [up(web, make_pdf(2), "r.pdf")], "options": options})
    assert r.status_code == 400 and r.json()["error"]


def test_locked_pdf(web):
    locked = run(web, "protect", [up(web, make_pdf(1), "r.pdf")], password="abc")[0]["id"]
    r = web.post("/api/run/split", json={"files": [locked], "options": {}})
    assert r.status_code == 400 and "locked" in r.json()["error"]
    assert run(web, "unlock", [locked], password="abc")


def test_edit_flow(web):
    st = web.post("/api/edit", json={"file": up(web, WORD, "letter.pdf")}).json()
    base = f"/api/edit/{st['id']}"
    page = web.get(f"{base}/page/1").json()
    line = next(p for p in page["pieces"] if p["text"].startswith("Total"))
    font = web.get(f"{base}/page/1/font", params={"name": line["font"]})
    assert font.status_code == 200 and len(font.content) > 1000
    r = web.post(f"{base}/apply", data={"version": st["version"], "change": '{"type":"text","page":1,"id":"%s","text":"Total amount: 15,000"}' % line["id"]})
    assert r.status_code == 200 and r.json()["can_undo"]
    assert web.get(f"{base}/page/1/image", params={"v": r.json()["version"]}).content[:4] == b"\x89PNG"
    saved = web.post(f"{base}/save").json()
    assert saved["name"] == "letter-edited.pdf" and web.get("/api/files").json()["files"][0]["id"] == saved["id"]
    import pymupdf
    assert "15,000" in pymupdf.open(stream=web.get(f"/api/files/{saved['id']}/download").content)[0].get_text()
    assert not web.post(f"{base}/undo").json()["can_undo"]
