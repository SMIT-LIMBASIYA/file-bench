"""Running without a disk that lasts, as on Vercel.

Any request may reach a fresh copy of the server that has never seen this visitor or their files.
So the sign-in is a signed pass every copy can check, and the browser hands back files a copy lacks.
"""
import base64
import hashlib
import hmac
import json
import time

MAX_MB = 4  # Vercel refuses requests over 4.5 MB
MAX_PICTURE = 4 * 1024 * 1024  # and replies over the same size
PASS_HOURS = 24  # short, because a pass can't be cancelled on every copy at once


def _sign(lock: str, body: str) -> str:
    return hmac.new(lock.encode(), b"pass:" + body.encode(), hashlib.sha256).hexdigest()


def make_pass(lock: str, did: str, about: str, kind: str, now: float) -> str:
    body = base64.urlsafe_b64encode(json.dumps([did, about, kind, int(now)]).encode()).decode()
    return f"{body}.{_sign(lock, body)}"


def read_pass(lock: str, token: str | None) -> dict | None:
    """What a pass says, if this site made it and it is recent."""
    body, _, mark = (token or "").partition(".")
    if not body or not hmac.compare_digest(mark.encode(), _sign(lock, body).encode()):
        return None
    did, about, kind, made = json.loads(base64.urlsafe_b64decode(body))
    return {"id": did, "about": about, "kind": kind, "created": made} if made > time.time() - PASS_HOURS * 3600 else None
