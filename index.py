"""Vercel starts here. It gives no lasting disk, so this is the temporary version: see app/temporary.py.

Your own server uses the Dockerfile instead, and keeps favourites, files and the log.
"""
import os
import tempfile
from pathlib import Path

from app.main import create_app

os.environ.setdefault("TIMEZONE", "Asia/Kolkata")
app = create_app(data_dir=Path(tempfile.gettempdir()) / "file-bench", temporary=True)
