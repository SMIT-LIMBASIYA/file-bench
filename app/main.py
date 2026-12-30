"""Web routes. Everything needs the password except signing in and the health check."""
import asyncio
import json
import logging
import mimetypes
import os
import re
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import activity, editor, fonts, imaging, pdfs, temporary as temp, tools
from .auth import COOKIE, Auth
from .errors import Missing, UserError
from .sessions import Sessions
from .store import Store, safe_name

STATIC = Path(__file__).parent / "static"
OPEN_PATHS = {"/login", "/api/login", "/health", "/static/style.css", "/static/login.js", "/static/light.js", "/static/icon.svg"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; font-src 'self';"
       " connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
log = logging.getLogger("file-tool")
who: ContextVar[dict | None] = ContextVar("who", default=None)  # the signed-in device making this request


def create_app(password=None, data_dir=None, secure_cookie=None, max_mb=None, timezone=None, temporary=False, secret=None) -> FastAPI:
    """temporary is for hosts with no lasting disk: smaller files, no favourites, and passes signed with secret."""
    root = Path(data_dir or os.environ.get("DATA_DIR", "data"))
    root.mkdir(parents=True, exist_ok=True)
    secret = (secret or os.environ.get("SESSION_SECRET", "")) if temporary else None
    if temporary and len(secret) < 32:
        raise RuntimeError("Set SESSION_SECRET to at least 32 random characters.")
    auth = Auth(password or os.environ.get("APP_PASSWORD", ""), root, timezone or os.environ.get("TIMEZONE"), secret)
    history = activity.Activity(root)
    history.end_old_locks(auth.lock)

    def record(kind, text, detail=None):
        me = who.get()
        history.record(kind, text, detail, me and me["id"], me and me["ip"])

    secure = secure_cookie if secure_cookie is not None else os.environ.get("COOKIE_SECURE", "true").lower() != "false"
    limit = temp.MAX_MB * 1024 * 1024 if temporary else int(max_mb or os.environ.get("MAX_UPLOAD_MB", "100")) * 1024 * 1024
    store, sessions = Store(root, lambda name, why: record("file", f"Removed {name} automatically", why)), Sessions(root / "edit")
    work = threading.Lock()  # PyMuPDF must not run on two threads at once

    async def tidy():
        while True:
            try:
                await asyncio.to_thread(store.clean)
                await asyncio.to_thread(sessions.clean)
                await asyncio.to_thread(history.tidy)
            except Exception:
                log.exception("clean-up failed")
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(_):
        # Listing the fonts takes a few seconds, so do it before the first edit needs it
        record("system", "File bench started")
        jobs = [asyncio.create_task(tidy()), asyncio.create_task(asyncio.to_thread(fonts.installed))]
        yield
        for job in jobs:
            job.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        allowed = path in OPEN_PATHS or path.startswith("/static/fonts/")
        token = request.cookies.get(COOKIE)
        if temporary and not allowed:
            card = temp.read_pass(auth.lock, token)
            if card:
                history.welcome(token, auth.lock, _ip(request), card)
            else:
                token = None
        me = None if allowed else history.current(token, auth.lock, _ip(request))
        who.set(me)
        if not allowed and not me:
            if path.startswith("/api/"):
                response = JSONResponse({"error": "Sign in again to continue."}, 401)
            else:
                response = RedirectResponse("/login", 303)
        elif request.method not in ("GET", "HEAD") and not _same_site(request):
            response = JSONResponse({"error": "That request came from another site."}, 403)
            if me:
                record("problem", "Blocked a request from another site", request.headers.get("origin"))
        elif int(request.headers.get("content-length") or 0) > limit + 1024 * 1024:
            response = JSONResponse({"error": f"Files can be at most {limit // 1024 // 1024} MB."}, 413)
            if me:
                record("problem", "Refused a file that was too big")
        else:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("request failed: %s", path)
                record("problem", "Something went wrong", f"{request.method} {re.sub(r'[0-9a-f]{16,}', '...', path)}")
                response = JSONResponse({"error": "Something went wrong with that file. It hasn't been changed."}, 500)
        response.headers.update({
            "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY"})
        response.headers.setdefault("Cache-Control", "no-cache" if path.startswith("/static/") else "no-store")
        return response

    def _ip(request):
        if temporary:  # Vercel sets this itself, so a visitor can't fake it
            return request.headers.get("x-forwarded-for", "?").split(",")[0].strip()[:60]
        return request.client.host if request.client else "?"

    def _same_site(request):
        origin = request.headers.get("origin")
        return not origin or urlsplit(origin).netloc == request.headers.get("host")

    @app.exception_handler(UserError)
    async def user_error(request, exc):
        if temporary and isinstance(exc, Missing):
            return JSONResponse({"error": str(exc), "gone": exc.what}, 410)
        if who.get() and request.method == "POST":
            path = request.url.path
            doing = "Couldn't add a file" if path == "/api/upload" else f"Couldn't finish: {tools.NAMES.get(path.split('/')[-1], 'a tool')}" if "/run/" in path else "Couldn't make an edit" if "/edit" in path else "An action was refused"
            record("problem", doing, str(exc))
        return JSONResponse({"error": str(exc)}, 400)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/login")
    def login_page():
        # Asks phones that support it to say which model they are, for the device list
        return FileResponse(STATIC / "login.html", headers={"Accept-CH": "Sec-CH-UA-Model"})

    @app.post("/api/login")
    def login(request: Request, password: str = Body(embed=True, max_length=500)):
        ip, agent, model = _ip(request), request.headers.get("user-agent", ""), request.headers.get("sec-ch-ua-model", "")
        wait = auth.wait(ip)
        if wait:
            return JSONResponse({"error": f"Too many tries. Wait {wait // 60 + 1} minutes."}, 429)
        if not auth.check(ip, password):
            locked = auth.wait(ip)
            history.record("problem", "Locked out after 5 wrong passwords" if locked else "Wrong password", ip=ip, about=activity.describe(agent, model)[0])
            return JSONResponse({"error": "That password isn't right."}, 401)
        response = JSONResponse({"ok": True})
        response.set_cookie(COOKIE, history.sign_in(auth.lock, ip, agent, model, temp.make_pass if temporary else None),
                            max_age=temp.PASS_HOURS * 3600 if temporary else activity.SESSION_DAYS * 86400, httponly=True, secure=secure, samesite="strict")
        return response

    @app.post("/api/logout")
    def logout():
        record("signin", "Signed out")
        history.end(who.get()["id"], "Signed out")
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/about")
    def about():
        return {"temporary": temporary, "max_mb": limit // 1024 // 1024}

    # ---------- log ----------

    @app.get("/api/devices")
    def devices():
        return {"devices": history.devices(who.get()["id"])}

    @app.patch("/api/devices/{did}")
    def rename_device(did: str, name: str = Body(embed=True, max_length=200)):
        old, new = history.rename(did, name)
        record("signin", f"Renamed a device to {new}", f"It was {old}")
        return devices()

    @app.post("/api/devices/end-others")
    def end_others():
        _lasting("Sign-ins here end by themselves within a day.")
        n = history.end_others(who.get()["id"], "Signed out from another device")
        record("signin", f"Signed out {n} other device{'s' * (n != 1)}")
        return devices()

    @app.post("/api/devices/{did}/end")
    def end_device(did: str):
        _lasting("Sign-ins here end by themselves within a day.")
        name = history.end(did, "Signed out from another device")
        record("signin", f"Signed out {name}")
        return devices()

    @app.get("/api/log")
    def events(device: str | None = None, kind: str | None = None, before: int | None = None):
        return history.events(device, kind, before)

    def _lasting(why):
        if temporary:
            raise UserError(f"This isn't available on the temporary site. {why}")

    def _temporary_only():
        if not temporary:
            raise UserError("That action isn't available.")

    # ---------- files ----------

    def _describe(data, name):
        """Check an upload really opens, and say what it is."""
        if b"%PDF-" in data[:1024]:
            import pymupdf
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
                if doc.needs_pass:
                    return tools.PDF, None
            except Exception:
                pass
            return tools.PDF, pdfs.open_pdf(data, name).page_count
        frames = imaging.open_image(data, name)
        ext = name.rpartition(".")[2].lower()
        ext = {"jpeg": "jpg", "jfif": "jpg", "tif": "tiff", "heif": "heic"}.get(ext, ext)
        return imaging.FORMATS.get(ext, ("", "image/*"))[1], len(frames)

    @app.post("/api/upload")
    def upload(file: UploadFile = File()):
        name = safe_name(file.filename)
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise UserError(f"{name} is over {limit // 1024 // 1024} MB.")
        if not data:
            raise UserError(f"{name} is empty.")
        with work:
            mime, pages = _describe(data, name)
        f = store.add(data, name, mime, kind="upload", pages=pages)
        record("file", f"Uploaded {f['name']}", activity.size_text(len(data)) + (f", {pages} pages" if pages and pages > 1 else ""))
        return f

    @app.post("/api/restore")
    def restore(file: UploadFile = File(), id: str = Form(pattern="^[0-9a-f]{24}$"), name: str = Form(max_length=300), kind: str = Form(pattern="^(upload|result)$")):
        """The browser gives back a file this copy of a temporary site doesn't have."""
        _temporary_only()
        data, name = file.file.read(limit + 1), safe_name(name)
        if len(data) > limit:
            raise UserError(f"{name} is over {limit // 1024 // 1024} MB, too big for the temporary site to use again. You can still download it.")
        other = mimetypes.guess_type(name)[0] if name.lower().endswith((".zip", ".docx", ".txt")) else None
        with work:
            mime, pages = (other, None) if other else _describe(data, name)
        return store.add(data, name, mime, kind=kind, pages=pages, fid=id)

    @app.get("/api/files")
    def files():
        return {"files": store.results()}

    @app.get("/api/files/{fid}/download")
    def download(fid: str, request: Request, keep: bool = False):
        f = store.get(fid)
        if not keep and request.headers.get("range", "bytes=0-").startswith("bytes=0-"):  # not the later parts of one download
            record("file", f"Downloaded {f['name']}", activity.size_text(f["size"]))
        return FileResponse(store.path(fid), media_type=f["mime"], headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f['name'])}"})

    def _picture(png, **headers):
        """A redrawn page. A temporary site can't send big replies, so there it may become a JPEG."""
        kind = "image/png"
        if temporary and len(png) > temp.MAX_PICTURE:
            png, kind = imaging.encode(imaging.open_image(png, "page.png")[0], "jpg", quality=85).data, "image/jpeg"
        return Response(png, media_type=kind, headers={"Cache-Control": "private, max-age=3600", **headers})

    @app.get("/api/files/{fid}/preview")
    def preview(fid: str, page: int = 1, width: int = 400):
        """A picture of one page. Files are never shown in their own format, only redrawn."""
        f, width = store.get(fid), max(40, min(width, 2000))
        if f["mime"] == tools.PDF:
            with work:
                return _picture(pdfs.page_png(store.read(fid), page, width))
        if not f["mime"].startswith("image/"):
            raise UserError("There's no preview for this kind of file.")
        with work:
            frames = imaging.open_image(store.read(fid), f["name"])
        img = frames[min(max(page, 1), len(frames)) - 1]
        size = img.size
        img = imaging._scaled(img, min(1, width / img.width))
        return _picture(imaging.encode(img, "png").data, **{"X-Image-Size": f"{size[0]}x{size[1]}"})

    @app.patch("/api/files/{fid}")
    def change(fid: str, favourite: bool | None = Body(None), name: str | None = Body(None, max_length=300)):
        if favourite is not None:
            _lasting("Favourites need your own server.")
        old = store.get(fid)["name"]
        if name is not None:
            record("file", f"Renamed {old} to {store.rename(fid, name)['name']}")
        if favourite is not None:
            f = store.set_favourite(fid, favourite)
            record("file", f"Added {f['name']} to favourites" if favourite else f"Removed {f['name']} from favourites")
        return store.get(fid)

    @app.delete("/api/files/{fid}")
    def delete(fid: str):
        name = store.get(fid)["name"]
        store.delete(fid)
        record("file", f"Deleted {name}")
        return {"ok": True}

    # ---------- tools ----------

    @app.post("/api/run/{tool}")
    def run(tool: str, files: list[str] = Body(max_length=200), options: dict = Body({})):
        sources = [tools.Source(store.get(fid)["name"], store.read(fid)) for fid in files]
        with work:
            made = tools.run(tool, sources, options)
            pages = [pdfs.open_pdf(o.data).page_count if o.mime == tools.PDF and tool != "protect" else None for o in made]
        record("tool", *activity.tool_text(tool, [s.name for s in sources], options, made))
        return {"files": [{**store.add(o.data, o.name, o.mime, pages=n, tool=tool), "note": o.note} for o, n in zip(made, pages)]}

    # ---------- editor ----------

    @app.post("/api/edit")
    def edit_open(file: str = Body(embed=True)):
        f = store.get(file)
        if f["mime"] != tools.PDF:
            raise UserError("Only PDFs can be edited. Convert this file to PDF first.")
        with work:
            state = sessions.open(store.read(file), f["name"])
        record("edit", f"Opened {f['name']} in the editor")
        return state

    def _expect(sid, version):
        if temporary:
            sessions.expect(sid, version)

    @app.get("/api/edit/{sid}")
    def edit_state(sid: str, v: int | None = None):
        _expect(sid, v)
        return sessions.state(sid)

    @app.get("/api/edit/{sid}/backup")
    def edit_backup(sid: str, v: int):
        """The PDF as it is now, for the browser to hold on a temporary site."""
        _temporary_only()
        with work:
            _expect(sid, v)
            data = sessions.current_path(sid).read_bytes()
        if len(data) > limit:
            raise UserError("This PDF is too big to hold.")
        return Response(data, media_type="application/octet-stream")

    @app.post("/api/edit/{sid}/restore")
    def edit_restore(sid: str, file: UploadFile = File(), name: str = Form(max_length=300), version: int = Form()):
        _temporary_only()
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise UserError(f"This PDF has grown past {limit // 1024 // 1024} MB, too big for the temporary site.")
        with work:
            return sessions.restore(sid, data, safe_name(name), version)

    @app.get("/api/edit/{sid}/page/{number}")
    def edit_page(sid: str, number: int, v: int | None = None):
        with work:
            _expect(sid, v)
            return editor.read_page(sessions.document(sid), number)

    @app.get("/api/edit/{sid}/page/{number}/image")
    def edit_image(sid: str, number: int, v: int, width: int = 1000):
        with work:
            _expect(sid, v)
            return _picture(pdfs.page_png(sessions.document(sid), number, max(40, min(width, 3000))))

    @app.get("/api/edit/{sid}/page/{number}/font")
    def edit_font(sid: str, number: int, name: str):
        """The PDF's own font, so typing in the editor looks like the page."""
        with work:
            doc = sessions.document(sid)
            own = fonts.embedded(doc, editor._page(doc, number), name)
        if not own:
            return Response(status_code=404)
        return Response(own.data, media_type="font/otf" if own.data[:4] == b"OTTO" else "font/ttf",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/edit/{sid}/apply")
    def edit_apply(sid: str, change: str = Form(), version: int = Form(), picture: UploadFile | None = File(None)):
        try:
            op = json.loads(change)
            assert isinstance(op, dict)
        except (ValueError, AssertionError):
            raise UserError("That change isn't valid.")
        data = picture.file.read(limit + 1) if picture else None
        if data and len(data) > limit:
            raise UserError(f"Pictures can be at most {limit // 1024 // 1024} MB.")
        with work:
            _expect(sid, version)
            state = sessions.apply(sid, op, version, data)
        record("edit", activity.edit_text(op), state["name"])
        return state

    @app.post("/api/edit/{sid}/{action}")
    def edit_step(sid: str, action: str, v: int | None = None):
        with work:
            _expect(sid, v)
        if action in ("undo", "redo"):
            with work:
                state = sessions.step(sid, -1 if action == "undo" else 1)
            record("edit", "Undid a change" if action == "undo" else "Redid a change", state["name"])
            return state
        if action != "save":
            raise UserError("That action isn't available.")
        with work:
            data, state = sessions.export(sid), sessions.state(sid)
        stem = re.sub(r"-edited$", "", state["name"].rpartition(".")[0] or state["name"])
        f = store.add(data, f"{stem}-edited.pdf", tools.PDF, pages=state["pages"], tool="edit")
        record("edit", f"Saved {f['name']}", activity.size_text(len(data)))
        return f

    return app
