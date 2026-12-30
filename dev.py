"""Run on this computer: python dev.py, then open http://localhost:8010.

The password comes from .env beside this file. Without one it is local-test-password.
"""
import os
import re
from pathlib import Path

import uvicorn

from app.main import create_app

here = Path(__file__).parent
if (here / ".env").exists():
    for key, value in re.findall(r"^([A-Z_]+)=(.+)$", (here / ".env").read_text("utf-8"), re.M):
        os.environ.setdefault(key, value.strip().strip("'\""))
os.environ.setdefault("APP_PASSWORD", "local-test-password")
# Beside this file, wherever it is started from, so it never mixes with another project's data folder
os.environ.setdefault("DATA_DIR", str(here / "data"))

if __name__ == "__main__":
    uvicorn.run(create_app(secure_cookie=False), host="127.0.0.1", port=8010)
