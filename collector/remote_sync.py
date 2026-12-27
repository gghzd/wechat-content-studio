"""Push the locally captured WeChat session to a remote (NAS / server) instance.

Two sides, one shared token:

* Local machine (capture assistant running): whenever WeChat traffic updates the
  session, ``maybe_push_session_async`` debounces and POSTs the session JSON to
  ``<remote_url>/api/capture/push`` with the ``X-Sync-Token`` header.
* Remote instance: ``POST /api/capture/push`` verifies ``WX_SYNC_TOKEN`` and
  merges the session, so the deployed service can refresh metrics without the
  user copying cURL by hand.

Only the session (cookies / params / per-article tokens) is sent, over the URL
you configure. Use HTTPS whenever the remote endpoint is reachable from outside
the LAN; the token and cookies are bearer credentials.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any
from urllib.parse import urlparse

from . import db, session as session_store

URL_KEY = "remote_sync_url"
TOKEN_KEY = "remote_sync_token"
PUSH_PATH = "/api/capture/push"
DEBOUNCE_SECONDS = 1.5
RETRY_AFTER_FAILURE_SECONDS = 30

_lock = threading.Lock()
_pending_timer: threading.Timer | None = None
_last_fp = ""
_last_fail_fp = ""
_last_fail_at = 0.0


def get_config() -> dict[str, Any]:
    url = (db.get_config(URL_KEY, "") or "").strip().rstrip("/")
    token = (db.get_config(TOKEN_KEY, "") or "").strip()
    return {"url": url, "token": token, "enabled": bool(url and token)}


def _mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 6:
        return "••••••"
    return f"{token[:2]}••••{token[-2:]}"


def public_config() -> dict[str, Any]:
    """Masked view for the UI — never echoes the full token back."""
    cfg = get_config()
    return {
        "url": cfg["url"],
        "enabled": cfg["enabled"],
        "token_set": bool(cfg["token"]),
        "token_masked": _mask_token(cfg["token"]),
    }


def save_config(url: str = "", token: str = "", *, clear: bool = False) -> dict[str, Any]:
    """Save local sync settings. Empty token keeps the existing token."""
    global _last_fp, _last_fail_fp, _last_fail_at
    if clear:
        db.set_config(URL_KEY, "")
        db.set_config(TOKEN_KEY, "")
        with _lock:
            _last_fp = ""
            _last_fail_fp = ""
            _last_fail_at = 0.0
        return public_config()
    url = (url or "").strip().rstrip("/")
    if url.endswith(PUSH_PATH):
        url = url[: -len(PUSH_PATH)].rstrip("/")
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("远程地址需以 http:// 或 https:// 开头，例如 https://wx.example.com")
    db.set_config(URL_KEY, url)
    token = (token or "").strip()
    if token:
        db.set_config(TOKEN_KEY, token)
    if not url:
        db.set_config(TOKEN_KEY, "")
    with _lock:
        _last_fp = ""
        _last_fail_fp = ""
        _last_fail_at = 0.0
    return public_config()


def session_fingerprint(session: dict[str, Any]) -> str:
    """Hash of the fields that matter to the remote; timestamps are ignored."""
    material = {
        k: session.get(k)
        for k in ("cookies", "params", "user_agent", "last_article_url", "article_tokens", "key_biz")
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def validate_session_payload(session: Any) -> str:
    """Server-side sanity check for an incoming session; '' means OK."""
    if not isinstance(session, dict):
        return "session 必须是 JSON 对象"
    cookies = session.get("cookies") or {}
    params = session.get("params") or {}
    if not isinstance(cookies, dict) or not isinstance(params, dict):
        return "session.cookies / session.params 格式不正确"
    has_login = any(cookies.get(k) for k in ("wap_sid2", "wap_sid", "wxuin", "slave_sid", "data_ticket"))
    has_ticket = bool(params.get("pass_ticket") or params.get("key") or params.get("appmsg_token"))
    if not (has_login and has_ticket):
        return "会话内容不完整（缺少登录 Cookie 或 pass_ticket / key / appmsg_token）"
    return ""


def _post_json(url: str, payload: dict[str, Any], token: str, timeout: float):
    """Separate function so tests can stub the network call."""
    import httpx

    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        return client.post(url, json=payload, headers={"X-Sync-Token": token})


def push_session(force: bool = False, timeout: float = 8.0) -> dict[str, Any]:
    """POST the current local session to the configured remote instance."""
    global _last_fp, _last_fail_fp, _last_fail_at
    cfg = get_config()
    if not cfg["enabled"]:
        return {"ok": False, "skipped": True, "detail": "未配置远程研究台地址或同步口令"}
    session = session_store.get_session()
    if not session_store.is_usable(session):
        return {"ok": False, "skipped": True, "detail": "本机会话不可用，未推送（先在微信里打开一篇文章）"}
    fp = session_fingerprint(session)
    with _lock:
        if not force:
            if fp == _last_fp:
                return {"ok": True, "skipped": True, "detail": "会话未变化，无需重复推送"}
            if fp == _last_fail_fp and time.time() - _last_fail_at < RETRY_AFTER_FAILURE_SECONDS:
                return {"ok": False, "skipped": True, "detail": "上次推送失败，稍后会自动重试"}

    try:
        resp = _post_json(cfg["url"] + PUSH_PATH, {"session": session}, cfg["token"], timeout)
    except Exception as exc:  # network errors, TLS, DNS...
        with _lock:
            _last_fail_fp = fp
            _last_fail_at = time.time()
        return {"ok": False, "detail": f"连接远程研究台失败：{exc.__class__.__name__}: {exc}"}

    if resp.status_code == 200:
        try:
            data = resp.json()
        except Exception:
            data = {}
        with _lock:
            _last_fp = fp
            _last_fail_fp = ""
            _last_fail_at = 0.0
        who = data.get("key_account") or data.get("key_biz") or "未识别公众号"
        return {
            "ok": True,
            "detail": f"已推送到远程研究台（key 属于「{who}」）",
            "updated_time": data.get("updated_time", ""),
            "key_account": data.get("key_account", ""),
        }
    with _lock:
        _last_fail_fp = fp
        _last_fail_at = time.time()
    detail = ""
    try:
        detail = str((resp.json() or {}).get("detail") or "")
    except Exception:
        detail = (resp.text or "")[:200]
    if resp.status_code == 401:
        detail = detail or "远程反向代理要求登录（请让 /api/capture/push 绕过 Basic Auth，仅用同步口令保护）"
    return {"ok": False, "status": resp.status_code, "detail": f"远程返回 {resp.status_code}：{detail or '推送失败'}"}


def _push_worker() -> None:
    res = push_session(force=False)
    try:
        if res.get("ok") and not res.get("skipped"):
            db.log("info", f"远程同步：{res.get('detail')}")
        elif not res.get("ok") and not res.get("skipped"):
            db.log("warn", f"远程同步失败：{res.get('detail')}")
    except Exception:
        pass


def maybe_push_session_async() -> None:
    """Called by the capture assistant after a handled request; debounced."""
    global _pending_timer
    if not get_config()["enabled"]:
        return
    with _lock:
        if _pending_timer is not None and _pending_timer.is_alive():
            return
        _pending_timer = threading.Timer(DEBOUNCE_SECONDS, _push_worker)
        _pending_timer.daemon = True
        _pending_timer.start()
