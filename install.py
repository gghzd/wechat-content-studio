#!/usr/bin/env python3
"""Windows one-click installer for 公众号研究台 (WeChat Content Studio).

``install.bat`` finds a Python 3.10+ interpreter and runs this script:

1. check Python version / 64-bit
2. create ``.venv`` when missing and install requirements + mitmproxy
3. generate the mitmproxy root certificate in ``~/.mitmproxy``
4. create Desktop shortcuts (Windows)
5. optionally trust the root certificate for the current user (Windows)
6. self-check and print next steps

Everything runs as the current user: no administrator rights, no system
proxy changes, no autostart entries, no registry writes of our own.
"""
from __future__ import annotations

import argparse
import base64
import os
import shutil
import struct
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run  # noqa: E402  # reuse the launcher's .venv helpers
from collector.config import APP_VERSION, AUTHOR_HANDLE, AUTHOR_NAME  # noqa: E402

IS_WINDOWS = os.name == "nt"
MIN_PY = (3, 10)
MIRROR_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
IMPORT_NAMES = ("fastapi", "uvicorn", "httpx", "bs4", "lxml", "markdownify", "openpyxl", "jieba", "mitmproxy")
REQ_FILES = ("requirements.txt", "requirements-capture.txt")
SHORTCUTS = (
    ("公众号研究台.lnk", "start.bat", "启动公众号研究台（本地服务）"),
    ("公众号研究台（抓包助手）.lnk", "capture.bat", "启动抓包助手（用完请关闭）"),
)
TUTORIAL = ROOT / "docs" / "10分钟抓包教程.md"


# ---------------------------------------------------------------------------
# pure helpers (unit-tested without Windows)
# ---------------------------------------------------------------------------
def python_version_ok(version_info=None) -> bool:
    """Return True when the given (or current) interpreter is Python 3.10+."""
    v = sys.version_info if version_info is None else version_info
    try:
        return (int(v[0]), int(v[1])) >= MIN_PY
    except (TypeError, ValueError, IndexError):
        return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="install",
        description="公众号研究台 Windows 一键安装（由 install.bat 调用，也可直接 python install.py）",
    )
    parser.add_argument("--mirror", metavar="URL", help="pip 镜像源（默认先试官方源，失败后自动改用清华镜像）")
    parser.add_argument("--no-shortcuts", action="store_true", help="不创建桌面快捷方式")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--trust-cert", dest="trust_cert", action="store_true",
                       help="不询问，直接安装抓包根证书到当前用户受信任根")
    group.add_argument("--no-trust-cert", dest="trust_cert", action="store_false",
                       help="不安装抓包根证书")
    parser.set_defaults(trust_cert=None)
    parser.add_argument("--no-launch", action="store_true", help="安装完成后不询问是否启动")
    parser.add_argument("--untrust-cert", action="store_true", help="从当前用户受信任根删除 mitmproxy 证书后退出")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    return parser.parse_args(argv)


def pip_args(venv_py: Path, mirror: str | None = None) -> list[str]:
    """Build the pip install command for core + capture requirements."""
    cmd = [str(venv_py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    if mirror:
        cmd += ["-i", mirror]
    for name in REQ_FILES:
        cmd += ["-r", str(ROOT / name)]
    return cmd


def cert_path() -> Path:
    return Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.cer"


def _ps_single(text: object) -> str:
    """Quote a value as a PowerShell single-quoted string literal."""
    return "'" + str(text).replace("'", "''") + "'"


PS_OUT_UTF8 = "try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}"


def shortcuts_ps(project_root: Path, items=SHORTCUTS) -> str:
    """PowerShell script creating Desktop shortcuts for start.bat / capture.bat."""
    icon = f"{project_root / 'static' / 'favicon.ico'},0"
    lines = [
        "$ErrorActionPreference = 'Stop'",
        PS_OUT_UTF8,
        "$ws = New-Object -ComObject WScript.Shell",
        "$desktop = [Environment]::GetFolderPath('Desktop')",
    ]
    for name, target, desc in items:
        lines += [
            f"$lnk = Join-Path $desktop {_ps_single(name)}",
            "$s = $ws.CreateShortcut($lnk)",
            f"$s.TargetPath = {_ps_single(project_root / target)}",
            f"$s.WorkingDirectory = {_ps_single(project_root)}",
            f"$s.IconLocation = {_ps_single(icon)}",
            f"$s.Description = {_ps_single(desc)}",
            "$s.Save()",
            "Write-Output ('CREATED|' + $lnk)",
        ]
    lines.append("Write-Output 'DONE'")
    return "\n".join(lines)


def cert_present_ps() -> str:
    """PowerShell: print PRESENT|<thumbprint> when a mitmproxy cert is trusted by the current user."""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        PS_OUT_UTF8,
        "$found = @(Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object { $_.Subject -like '*mitmproxy*' })",
        "if ($found.Count -gt 0) { Write-Output ('PRESENT|' + $found[0].Thumbprint) } else { Write-Output 'ABSENT' }",
    ])


def cert_import_ps(cer: Path) -> str:
    """PowerShell: import the cert into CurrentUser\\Root (no admin needed) and verify."""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        PS_OUT_UTF8,
        "try {",
        f"  Import-Certificate -FilePath {_ps_single(cer)} -CertStoreLocation 'Cert:\\CurrentUser\\Root' | Out-Null",
        "} catch {",
        "  Write-Output ('ERROR|' + $_.Exception.Message)",
        "  exit 1",
        "}",
        "$found = @(Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object { $_.Subject -like '*mitmproxy*' })",
        "if ($found.Count -gt 0) { Write-Output 'INSTALLED' } else { Write-Output 'FAILED'; exit 1 }",
    ])


def cert_remove_ps() -> str:
    """PowerShell: remove mitmproxy certs from CurrentUser\\Root and report how many were removed."""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        PS_OUT_UTF8,
        "$certs = @(Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object { $_.Subject -like '*mitmproxy*' })",
        "foreach ($c in $certs) { Remove-Item -LiteralPath $c.PSPath -Force }",
        "Write-Output ('REMOVED|' + $certs.Count)",
    ])


# ---------------------------------------------------------------------------
# runtime steps
# ---------------------------------------------------------------------------
def _decode(data: bytes) -> str:
    for enc in ("utf-8", "mbcs" if IS_WINDOWS else "utf-8"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _run_ps(script: str, *, interactive: bool = False) -> tuple[int, list[str]]:
    """Run a PowerShell script via -EncodedCommand; returns (exit code, output lines)."""
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return 127, []
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    cmd = [exe, "-NoProfile"]
    if not interactive:
        cmd.append("-NonInteractive")
    cmd += ["-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
    try:
        proc = subprocess.run(cmd, capture_output=True)
    except OSError:
        return 127, []
    text = _decode(proc.stdout) + "\n" + _decode(proc.stderr)
    lines = [line.strip().lstrip("\ufeff") for line in text.splitlines() if line.strip()]
    return proc.returncode, lines


def deps_ok(venv_py: Path) -> bool:
    """True when the venv can import every core dependency plus mitmproxy."""
    code = "import " + ", ".join(IMPORT_NAMES)
    try:
        proc = subprocess.run([str(venv_py), "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return proc.returncode == 0


def ensure_venv() -> Path:
    py = run.venv_python()
    if py.exists():
        print("    虚拟环境已存在：.venv")
        return py
    print("    首次安装：创建虚拟环境 .venv …")
    venv.EnvBuilder(with_pip=True, clear=False).create(str(run.VENV_DIR))
    return py


def install_deps(venv_py: Path, mirror: str | None) -> bool:
    if deps_ok(venv_py):
        print("    核心依赖与抓包助手已安装，跳过")
        return True
    print("    正在安装依赖（约 2–5 分钟，取决于网速；会滚动输出 pip 日志，属正常现象）…")
    env = os.environ.copy()
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    sources: list[str | None] = [mirror] if mirror else [None, MIRROR_URL]
    for idx, url in enumerate(sources):
        if idx:
            print(f"    官方源不可用，改用镜像重试：{MIRROR_URL}")
        rc = subprocess.call(pip_args(venv_py, url), cwd=str(ROOT), env=env)
        if rc == 0 and deps_ok(venv_py):
            print("    依赖安装完成")
            return True
    return False


def ensure_root_cert(venv_py: Path) -> Path | None:
    """Ask mitmproxy to create ~/.mitmproxy (root CA certs) without starting a proxy."""
    path = cert_path()
    if path.exists():
        return path
    code = (
        "from pathlib import Path; from mitmproxy import certs; "
        "certs.CertStore.from_store(str(Path.home() / '.mitmproxy'), 'mitmproxy', 2048)"
    )
    try:
        subprocess.run([str(venv_py), "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    return path if path.exists() else None


def make_shortcuts() -> tuple[int, list[str]]:
    if not IS_WINDOWS:
        return 0, []
    items = tuple(item for item in SHORTCUTS if (ROOT / item[1]).exists())
    rc, lines = _run_ps(shortcuts_ps(ROOT, items))
    created = [line.split("|", 1)[1] for line in lines if line.startswith("CREATED|")]
    return rc, created


def is_cert_trusted() -> bool:
    if not IS_WINDOWS:
        return False
    rc, lines = _run_ps(cert_present_ps())
    return rc == 0 and any(line.startswith("PRESENT|") for line in lines)


def trust_cert(cer: Path) -> bool:
    if not IS_WINDOWS or not cer.exists():
        return False
    rc, lines = _run_ps(cert_import_ps(cer), interactive=True)
    return rc == 0 and ("INSTALLED" in lines or is_cert_trusted())


def untrust_cert() -> int:
    """Remove mitmproxy certs from CurrentUser\\Root. Returns removed count, or -1 on error."""
    if not IS_WINDOWS:
        return 0
    rc, lines = _run_ps(cert_remove_ps())
    for line in lines:
        if line.startswith("REMOVED|"):
            try:
                return int(line.split("|", 1)[1])
            except ValueError:
                return 0
    return -1 if rc != 0 else 0


def ask_yes_no(question: str, default: bool = True) -> bool:
    """Interactive yes/no prompt; non-interactive sessions always answer no."""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    hint = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"    {question} {hint} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not answer:
        return default
    return answer in ("y", "yes", "是")


def launch_studio() -> bool:
    bat = ROOT / "start.bat"
    if not IS_WINDOWS or not bat.exists():
        return False
    try:
        subprocess.Popen(["cmd", "/c", "start", "", str(bat)], cwd=str(ROOT))
        return True
    except OSError:
        return False


def banner() -> None:
    print("=" * 60)
    print(f" 公众号研究台 · Windows 一键安装（v{APP_VERSION}）")
    print(f" 作者：{AUTHOR_NAME}（{AUTHOR_HANDLE}）  https://github.com/gghzd/wechat-content-studio")
    print(f" 安装目录：{ROOT}")
    print("=" * 60)


def print_summary(*, cer: Path | None, trusted: bool, created: list[str]) -> None:
    print("\n" + "=" * 60)
    print(" 安装完成")
    print("=" * 60)
    print(f" 虚拟环境：{run.VENV_DIR}")
    print(f" 抓包证书：{cer if cer else '首次启动抓包助手时自动生成'}")
    if IS_WINDOWS:
        print(f" 证书信任：{'已安装到当前用户受信任根（教程 3.1 可跳过）' if trusted else '未安装（需要抓包时按教程 3.1 导入）'}")
        if created:
            print(f" 桌面快捷方式：{len(created)} 个")
        else:
            print(" 桌面快捷方式：未创建（可手动双击 start.bat / capture.bat）")
    print("\n 下一步")
    if IS_WINDOWS and created:
        print(" 1. 双击桌面「公众号研究台」→ 浏览器自动打开 http://127.0.0.1:8765")
        print(" 2. 要拿阅读 / 赞 / 在看 / 评论：双击桌面「公众号研究台（抓包助手）」，")
        if trusted:
            print("    再把系统代理设为 127.0.0.1:8899 即可（证书已装好，教程 3.1 可跳过，直接做 3.2）")
        else:
            print("    再按教程第 3 步装证书、开代理（127.0.0.1:8899）")
    else:
        print(" 1. 启动：Windows 双击 start.bat；macOS / Linux 执行 ./start.sh")
        print(" 2. 抓包：Windows 双击 capture.bat；macOS / Linux 执行 ./capture.sh（再按教程配置代理）")
    print(f" 3. 教程：{TUTORIAL}")
    if IS_WINDOWS:
        print(" 4. 想删掉根证书：在本目录执行 .venv\\Scripts\\python.exe install.py --untrust-cert")
    print("=" * 60)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = parse_args(argv)

    if args.untrust_cert:
        if not IS_WINDOWS:
            print("[跳过] --untrust-cert 只适用于 Windows 的当前用户证书存储。")
            return 0
        removed = untrust_cert()
        if removed < 0:
            print("[错误] 删除证书失败。可运行 certmgr.msc →「受信任的根证书颁发机构 → 证书」手动删除 mitmproxy 证书。")
            return 1
        if removed == 0:
            print("当前用户的受信任根里没有 mitmproxy 证书，无需删除。")
        else:
            print(f"已从「当前用户 → 受信任的根证书颁发机构」删除 {removed} 个 mitmproxy 证书。")
        print("提示：如果之前用管理员 PowerShell 装到了「本地计算机」，请用 certlm.msc 手动删除。")
        return 0

    banner()

    print("\n[1/6] 检查 Python 环境")
    if not python_version_ok():
        print(f"    [错误] 需要 Python 3.10 或更高版本，当前是 {sys.version.split()[0]}。")
        print("           请从 https://www.python.org/downloads/windows/ 安装后重新运行 install.bat。")
        return 1
    bits = struct.calcsize("P") * 8
    if IS_WINDOWS and bits != 64:
        print(f"    [错误] 需要 64 位 Python（当前为 {bits} 位）：mitmproxy 抓包助手没有 32 位安装包。")
        print("           请从 https://www.python.org/downloads/windows/ 安装「Windows installer (64-bit)」后重试。")
        return 1
    print(f"    通过：Python {sys.version.split()[0]}（{bits} 位）")

    print("\n[2/6] 准备运行环境（虚拟环境 + 依赖）")
    try:
        venv_py = ensure_venv()
    except Exception as exc:
        print(f"    [错误] 创建虚拟环境失败：{exc}")
        print("           可删除项目下的 .venv 文件夹后重试，或检查当前目录是否有写入权限。")
        return 1
    if not venv_py.exists():
        print(f"    [错误] 没有找到虚拟环境解释器：{venv_py}")
        return 1
    if not install_deps(venv_py, args.mirror):
        print("    [错误] 依赖安装失败。")
        print("           1) 检查网络后重新双击 install.bat；")
        print(f"           2) 国内网络可加镜像参数：install.bat --mirror {MIRROR_URL}")
        print("           3) 仍失败可手动执行：python run.py --reinstall")
        return 1

    print("\n[3/6] 生成抓包根证书")
    cer = ensure_root_cert(venv_py)
    if cer:
        print(f"    已就绪：{cer}")
    else:
        print("    [提示] 暂时没能生成证书；第一次启动抓包助手时会自动生成，不影响使用。")

    print("\n[4/6] 创建桌面快捷方式")
    created: list[str] = []
    if not IS_WINDOWS:
        print("    [跳过] 仅 Windows 需要桌面快捷方式；macOS / Linux 请用 ./start.sh 与 ./capture.sh。")
    elif args.no_shortcuts:
        print("    [跳过] 已指定 --no-shortcuts。")
    else:
        rc, created = make_shortcuts()
        if rc == 0 and created:
            for path in created:
                print(f"    已创建：{path}")
        else:
            print("    [提示] 快捷方式没有创建成功（不影响使用）：可手动双击 start.bat / capture.bat；")
            print("           若杀毒软件拦截了脚本创建快捷方式，允许后重新运行即可。")

    print("\n[5/6] 安装根证书（可选，用于抓包）")
    trusted = False
    if not IS_WINDOWS:
        print("    [跳过] macOS 请按教程「附：macOS 速查」用钥匙串信任证书。")
    elif args.trust_cert is False:
        print("    [跳过] 已指定 --no-trust-cert；需要抓包时按教程 3.1 手动导入。")
    elif cer is None:
        print("    [跳过] 还没有生成证书；首次启动抓包助手后按教程 3.1 导入。")
    elif is_cert_trusted():
        print("    已安装过 mitmproxy 根证书（当前用户），跳过")
        trusted = True
    else:
        do_trust = args.trust_cert is True or ask_yes_no(
            "把 mitmproxy 根证书装进「当前用户 → 受信任的根证书颁发机构」吗？（抓包需要，之后可随时删除）",
            default=True,
        )
        if do_trust:
            print("    正在导入（若弹出「安全警告」窗口，请点「是」）…")
            trusted = trust_cert(cer)
            if trusted:
                print("    已安装。之后抓包不用再手动装证书，教程 3.1 可直接跳过。")
            else:
                print("    [提示] 自动导入未成功：请按教程 3.1 用管理员 PowerShell 导入，或改用「粘贴 cURL」。")
        else:
            print("    未安装根证书。需要抓包时按教程 3.1 导入，或重新运行 install.bat 并选 Y。")

    print("\n[6/6] 自检")
    checks: list[tuple[str, bool]] = [
        ("核心依赖（fastapi / uvicorn / httpx / bs4 / lxml / markdownify / openpyxl / jieba）", deps_ok(venv_py)),
        ("抓包助手 mitmdump", run.venv_exe("mitmdump").exists()),
        ("抓包根证书文件", cer is not None),
    ]
    if IS_WINDOWS:
        checks.append(("根证书已受当前用户信任", is_cert_trusted()))
        if not args.no_shortcuts:
            checks.append(("桌面快捷方式", len(created) > 0))
    core_ok = True
    for label, ok in checks:
        print(f"    {'[OK]' if ok else '[--]'} {label}")
        if label.startswith("核心依赖"):
            core_ok = ok
    if not core_ok:
        print("\n[错误] 自检未通过：核心依赖不完整。请重新运行 install.bat，或执行 python run.py --reinstall。")
        return 1

    print_summary(cer=cer, trusted=trusted, created=created)

    if IS_WINDOWS and not args.no_launch:
        if ask_yes_no("现在启动「公众号研究台」吗？", default=True):
            if launch_studio():
                print("    已启动，请查看新打开的黑色窗口和浏览器。")
            else:
                print("    启动失败，请手动双击 start.bat。")
    if IS_WINDOWS and sys.stdin and sys.stdin.isatty():
        try:
            input("\n    按回车键关闭本窗口…")
        except (EOFError, KeyboardInterrupt):
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
