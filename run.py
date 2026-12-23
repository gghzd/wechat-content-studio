#!/usr/bin/env python3
"""Cross-platform one-command launcher for WeChat Content Studio.

Works on macOS / Linux / Windows with a plain Python 3.10+ interpreter:

    python run.py                # prepare .venv, install deps, start on 127.0.0.1:8765, open browser
    python run.py --port 9000    # custom port
    python run.py --host 0.0.0.0 # expose on LAN (see DEPLOY.md for the security note)
    python run.py --no-open      # do not open the browser
    python run.py --reinstall    # force reinstall of requirements

Only the standard library is used here; project dependencies live inside .venv.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIRED_IMPORTS = "fastapi, uvicorn, httpx, bs4, lxml, markdownify, openpyxl, jieba"


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def venv_exe(name: str) -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / (name + ".exe")
    return VENV_DIR / "bin" / name


def _run(cmd: list[str]) -> int:
    return subprocess.call(cmd, cwd=str(ROOT))


def ensure_venv(*, reinstall: bool = False, extra_requirements: tuple[str, ...] = (), import_check: str | None = None) -> Path:
    """Create .venv when missing, install requirements when a dependency is absent."""
    py = venv_python()
    if not py.exists():
        print("[1/3] 创建虚拟环境 .venv ...")
        venv.EnvBuilder(with_pip=True, clear=False).create(str(VENV_DIR))
    check = import_check or REQUIRED_IMPORTS

    def deps_ok() -> bool:
        if not py.exists():
            return False
        probe = subprocess.run([str(py), "-c", f"import {check}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return probe.returncode == 0

    reqs = [str(ROOT / "requirements.txt"), *[str(ROOT / r) for r in extra_requirements]]
    if reinstall or not deps_ok():
        print("[2/3] 安装依赖（首次约 1-3 分钟，需要联网）...")
        _run([str(py), "-m", "pip", "install", "-q", "--upgrade", "pip"])
        for req in reqs:
            if Path(req).exists():
                code = _run([str(py), "-m", "pip", "install", "-q", "-r", req])
                if code != 0:
                    sys.exit(f"依赖安装失败：{req}。请检查网络后重试，或手动执行 pip install -r {Path(req).name}。")
    else:
        print("[2/3] 依赖已就绪")
    return py


def _wait_and_open(url: str, host: str, port: int, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    while time.time() < deadline:
        try:
            with socket.create_connection((probe_host, port), timeout=0.4):
                break
        except OSError:
            time.sleep(0.25)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="公众号研究台 · 本地服务启动器（跨平台）")
    parser.add_argument("--host", default=os.environ.get("WX_COLLECTOR_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WX_COLLECTOR_PORT", "8765")))
    parser.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--reinstall", action="store_true", help="强制重新安装依赖")
    args = parser.parse_args(argv)

    if sys.version_info < (3, 10):
        sys.exit(f"需要 Python 3.10 或更高版本，当前是 {sys.version.split()[0]}。")

    py = ensure_venv(reinstall=args.reinstall)
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"
    print(f"[3/3] 启动本地服务：{url}")
    print(f"      数据目录：{ROOT / 'data'}")
    print("      按 Ctrl+C 停止；浏览器会自动打开（可加 --no-open 关闭）。")

    no_open = args.no_open or os.environ.get("WX_COLLECTOR_NO_OPEN", "0") == "1"
    if not no_open:
        threading.Thread(target=_wait_and_open, args=(url, args.host, args.port), daemon=True).start()

    env = os.environ.copy()
    env.setdefault("WX_COLLECTOR_NO_OPEN", "1")
    try:
        return subprocess.call(
            [str(py), "-m", "uvicorn", "app:app", "--host", args.host, "--port", str(args.port)],
            cwd=str(ROOT), env=env,
        )
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
