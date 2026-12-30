"""The one password, and slowing down anyone who guesses it. Signed-in devices are in activity.py."""
import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

COOKIE = "session"
TRIES = 5
WAIT = 300
DATE = "{date}"


class Auth:
    def __init__(self, password: str, root: Path, timezone: str | None = None, secret: str | None = None):
        """password may contain {date}, which stands for today's date as 30_12_2026.
        Without a secret, one is made and kept in root."""
        self.pattern = password or ""
        try:
            self.zone = ZoneInfo(timezone) if timezone else None
        except Exception:
            raise RuntimeError(f"TIMEZONE {timezone!r} isn't known. Use a name such as Asia/Kolkata.")
        if len(self.today()) < 10 or self.pattern.strip() == DATE:
            raise RuntimeError("Set APP_PASSWORD to a password of at least 10 characters.")
        path = root / "secret.key"
        if not secret and not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        # Sign-ins are tied to the password setting, so changing it signs every device out. A new day doesn't.
        self.lock = hmac.new(secret.encode() if secret else path.read_bytes(), self.pattern.encode(), hashlib.sha256).hexdigest()
        self.failed: dict[str, list[float]] = {}

    def today(self) -> str:
        return self.pattern.replace(DATE, datetime.now(self.zone).strftime("%d_%m_%Y"))

    def wait(self, ip: str) -> int:
        """Seconds until this address may try again."""
        now = time.time()
        recent = [t for t in self.failed.get(ip, []) if t > now - WAIT]
        self.failed[ip] = recent
        if len(self.failed) > 5000:
            self.failed = {k: v for k, v in self.failed.items() if v}
        return int(recent[0] + WAIT - now) + 1 if len(recent) >= TRIES else 0

    def check(self, ip: str, password: str) -> bool:
        ok = hmac.compare_digest(password.strip().encode(), self.today().encode())
        if ok:
            self.failed.pop(ip, None)
        else:
            self.failed.setdefault(ip, []).append(time.time())
        return ok
