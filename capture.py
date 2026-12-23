#!/usr/bin/env python3
"""Cross-platform launcher for the optional local capture helper (mitmproxy plugin).

    python capture.py            # listen on 127.0.0.1:8899
    python capture.py 8899

Installs mitmproxy into .venv on first run (requirements-capture.txt).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run import ensure_venv, venv_exe  # noqa: E402


def main() -> int:
    port = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("WX_CAPTURE_PORT", "8899")
    if not str(port).isdigit():
        sys.exit("端口必须是数字，例如：python capture.py 8899")
    ensure_venv(extra_requirements=("requirements-capture.txt",), import_check="mitmproxy")
    mitmdump = venv_exe("mitmdump")
    if not mitmdump.exists():
        sys.exit(f"没有找到 mitmdump：{mitmdump}。请手动执行 .venv 内的 pip install -r requirements-capture.txt")

    print(f"[capture] 抓包助手监听 http://127.0.0.1:{port}")
    print(f"[capture] 请让电脑版微信走系统代理 127.0.0.1:{port}，并信任 mitmproxy 根证书（http://mitm.it）")
    print("[capture] 然后在微信里打开任意公众号文章，会话/指标/评论会自动写入本地库。Ctrl+C 退出。")
    cmd = [str(mitmdump), "-q", "--listen-host", "127.0.0.1", "--listen-port", str(port), "-s", str(ROOT / "collector" / "capture_proxy.py")]
    try:
        return subprocess.call(cmd, cwd=str(ROOT))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
