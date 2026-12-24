"""Tests for the Windows one-click installer helpers (run on any platform)."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_install():
    spec = importlib.util.spec_from_file_location("wxc_install", ROOT / "install.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


install = _load_install()


def test_installer_files_exist():
    assert (ROOT / "install.bat").exists()
    bat = (ROOT / "install.bat").read_text(encoding="utf-8")
    assert "install.py" in bat
    assert "py -3" in bat and "python -c" in bat
    assert "winget install -e --id Python.Python.3.12" in bat
    assert "sys.version_info >= (3, 10)" in bat
    labels = set(re.findall(r"^:(\w+)", bat, re.M))
    targets = set(re.findall(r"goto\s+(\w+)", bat))
    assert targets <= labels, f"missing labels: {targets - labels}"
    assert bat.count('set "RC=%ERRORLEVEL%"') == 2


def test_python_version_gate():
    assert install.python_version_ok((3, 10, 0)) is True
    assert install.python_version_ok((3, 12, 7)) is True
    assert install.python_version_ok((3, 9, 18)) is False
    assert install.python_version_ok((2, 7, 18)) is False
    assert install.python_version_ok(()) is False


def test_parse_args_defaults():
    args = install.parse_args([])
    assert args.mirror is None
    assert args.no_shortcuts is False
    assert args.trust_cert is None
    assert args.no_launch is False
    assert args.untrust_cert is False


def test_parse_args_flags():
    args = install.parse_args([
        "--mirror", "https://mirror.example/simple",
        "--no-shortcuts", "--no-trust-cert", "--no-launch",
    ])
    assert args.mirror == "https://mirror.example/simple"
    assert args.no_shortcuts is True
    assert args.trust_cert is False
    assert args.no_launch is True

    assert install.parse_args(["--trust-cert"]).trust_cert is True
    assert install.parse_args(["--untrust-cert"]).untrust_cert is True


def test_pip_args_include_requirements_and_optional_mirror():
    py = Path("/tmp/venv/python")
    base = install.pip_args(py, None)
    joined = " ".join(base)
    assert base[:3] == [str(py), "-m", "pip"]
    assert "requirements.txt" in joined and "requirements-capture.txt" in joined
    assert "-i" not in base

    mirrored = install.pip_args(py, "https://mirror.example/simple")
    assert "-i" in mirrored and "https://mirror.example/simple" in mirrored


def test_deps_ok_false_for_missing_interpreter():
    assert install.deps_ok(Path("/nonexistent/python-does-not-exist")) is False


def test_ps_quoting_escapes_single_quotes():
    assert install._ps_single("It's here") == "'It''s here'"
    assert install._ps_single("C:\\Users\\a") == "'C:\\Users\\a'"


def test_shortcut_script_contains_targets_names_and_icon():
    root = Path("/tmp/It's a folder/app")
    script = install.shortcuts_ps(root)
    assert "公众号研究台.lnk" in script and "（抓包助手）" in script
    assert "start.bat" in script and "capture.bat" in script
    assert "It''s a folder" in script
    assert "WScript.Shell" in script
    assert "favicon.ico,0" in script
    assert "GetFolderPath('Desktop')" in script
    assert script.count("CREATED|") == 2
    assert "Write-Output 'DONE'" in script


def test_trust_scripts_only_touch_current_user_root():
    present = install.cert_present_ps()
    imp = install.cert_import_ps(Path(r"C:\Users\a\.mitmproxy\mitmproxy-ca-cert.cer"))
    remove = install.cert_remove_ps()
    assert r"Cert:\CurrentUser\Root" in present
    assert "mitmproxy" in present and "PRESENT|" in present
    assert "Import-Certificate" in imp
    assert r"Cert:\CurrentUser\Root" in imp
    assert "mitmproxy-ca-cert.cer" in imp
    assert "INSTALLED" in imp
    assert "Remove-Item" in remove and "REMOVED|" in remove
    assert "LocalMachine" not in present + imp + remove


def test_non_windows_skips_windows_only_steps(monkeypatch):
    monkeypatch.setattr(install, "IS_WINDOWS", False)
    assert install.make_shortcuts() == (0, [])
    assert install.is_cert_trusted() is False
    assert install.trust_cert(Path("missing.cer")) is False
    assert install.untrust_cert() == 0
    rc, lines = install._run_ps("Write-Output 'DONE'")
    assert isinstance(rc, int) and isinstance(lines, list)
