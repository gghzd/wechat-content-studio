"""Paths and runtime configuration for the local collector."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("WX_COLLECTOR_DATA", BASE_DIR / "data")).resolve()
MEDIA_DIR = DATA_DIR / "media"
EXPORT_DIR = Path(os.environ.get("WX_COLLECTOR_EXPORT_DIR", DATA_DIR / "exports")).resolve()
DB_PATH = DATA_DIR / "collector.db"
LOG_DIR = DATA_DIR / "logs"

HOST = os.environ.get("WX_COLLECTOR_HOST", "127.0.0.1")
PORT = int(os.environ.get("WX_COLLECTOR_PORT", "8765"))

APP_NAME = "WeChat Article Collector"
APP_VERSION = "0.5.0"

# Author / maintainer metadata (shown in README, UI footer and API meta).
AUTHOR_NAME = "刚刚好知道"
AUTHOR_HANDLE = "gghzd"
AUTHOR_NAME_EN = "Gavin"
AUTHOR = f"{AUTHOR_NAME}（{AUTHOR_HANDLE}）"


def ensure_dirs() -> None:
    for path in (DATA_DIR, MEDIA_DIR, EXPORT_DIR, LOG_DIR):
        path.mkdir(parents=True, exist_ok=True)
