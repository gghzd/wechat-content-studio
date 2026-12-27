"""Local storage for the captured WeChat client session.

The session (cookies + pass_ticket/key/uin/appmsg_token ...) is what allows
fetching engagement data for arbitrary public articles.  It is kept locally in
the tool's SQLite config table, never uploaded anywhere, and can be cleared at
any time from the UI or API.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import db

SESSION_KEY = "wx_capture_session"

# Cookie attributes that are not cookies themselves (when a full Set-Cookie
# style string is pasted).
_COOKIE_ATTRS = {
    "expires", "path", "domain", "max-age", "samesite", "secure", "httponly",
    "priority", "version", "comment", "partitioned",
}


def parse_cookie_string(cookie: str) -> dict[str, str]:
    """Parse a Cookie header into a dict.

    Desktop WeChat (Mac/Windows) sends its article-page Cookie header with a
    *comma* separator (``appmsg_token=...; rewardsn=, wxtokenkey=777,
    wxuin=..., pass_ticket=..., wap_sid2=...``), while browsers use ``;``.
    Both are accepted here.  Attribute fragments such as ``Expires=Thu, 01
    Jan 1970 ...`` are ignored.
    """
    out: dict[str, str] = {}
    for part in re.split(r"[;,]", str(cookie or "")):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k or not v or k.startswith("$") or k.lower() in _COOKIE_ATTRS:
            continue
        out[k] = v
    return out

# Query/body params we care about.  Anything else captured alongside is dropped.
PARAM_KEYS = (
    "pass_ticket",
    "key",
    "uin",
    "wxtoken",
    "appmsg_token",
    "exportkey",
    "devicetype",
    "clientversion",
    "version",
    "wx_header",
    "x5",
    "lang",
    "scene",
    "ascene",
    "subscene",
    "nettype",
    "fontScale",
    "msg_daily_idx",
)

SECRET_PARAM_KEYS = ("pass_ticket", "key", "appmsg_token", "exportkey")


def article_key(biz: str, mid: str | int, idx: str | int = "1") -> str:
    return f"{biz or ''}|{mid or ''}|{idx or '1'}"


def article_token_for(session: dict[str, Any] | None, biz: str, mid: str | int, idx: str | int = "1") -> dict[str, Any] | None:
    """Return the captured appmsg_token entry bound to one article (if any).

    WeChat's ``appmsg_token`` is issued per opened article: the token captured
    from one article is rejected by ``/mp/getappmsgext`` for any other article.
    So tokens are stored per article and only reused for the matching ids.
    """
    tokens = (session or {}).get("article_tokens") or {}
    entry = tokens.get(article_key(biz, mid, idx))
    return dict(entry) if isinstance(entry, dict) and entry.get("token") else None


def _prune_tokens(tokens: dict[str, Any], max_age: int = 7 * 86400, limit: int = 300) -> dict[str, dict[str, Any]]:
    now = int(time.time())
    fresh: list[tuple[int, str, dict[str, Any]]] = []
    for key, entry in (tokens or {}).items():
        if not isinstance(entry, dict) or not entry.get("token"):
            continue
        at = int(entry.get("captured_at") or 0)
        if at and now - at > max_age:
            continue
        fresh.append((at, str(key), {"token": str(entry["token"]), "sn": str(entry.get("sn") or ""), "captured_at": at}))
    fresh.sort(reverse=True)
    return {key: entry for _, key, entry in fresh[:limit]}


# WeChat 4.x issues the profile_ext `key` per Official Account. Opening an
# article of another account replaces the *current* key in `params`, but the
# earlier account's key stays valid for a while; keep a small per-account cache
# so history lookups for A keep working after B's article was opened.
BIZ_KEY_MAX_AGE = 24 * 3600
BIZ_KEY_LIMIT = 50


def _prune_biz_keys(entries: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    now = int(time.time())
    fresh: list[tuple[int, str, dict[str, Any]]] = []
    for biz, entry in (entries or {}).items():
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        at = int(entry.get("captured_at") or 0)
        if at and now - at > BIZ_KEY_MAX_AGE:
            continue
        fresh.append((at, str(biz), {"key": str(entry["key"]), "captured_at": at}))
    fresh.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return {biz: entry for _, biz, entry in fresh[:BIZ_KEY_LIMIT]}


def _empty() -> dict[str, Any]:
    return {
        "cookies": {},
        "cookie": "",
        "params": {},
        "user_agent": "",
        "source": "",
        "updated_at": 0,
        "seed": {},
        "last_article_url": "",
        "article_tokens": {},
        "key_biz": "",
        "biz_keys": {},
    }


def _heal_cookies(cookies: dict[str, str], raw_cookie: str = "") -> dict[str, str]:
    """Rebuild a clean cookie dict, recovering from headers parsed with only ';'.

    Older versions stored a whole comma-separated cookie string under the
    ``appmsg_token`` key; re-parsing the raw header recovers ``wap_sid2`` and
    the other cookies from it.
    """
    clean: dict[str, str] = {}
    for k, v in (cookies or {}).items():
        if v in (None, ""):
            continue
        k, v = str(k), str(v)
        if any(sep in v for sep in (";", ",")) and "=" in v:
            # Swallowed value: "AAA..., rewardsn=, wxtokenkey=777, wap_sid2=..."
            head = re.split(r"[;,]", v, maxsplit=1)[0].strip()
            if head:
                clean[k] = head
            for kk, vv in parse_cookie_string(v).items():
                if kk != k:
                    clean[kk] = vv
        else:
            clean[k] = v
    if raw_cookie:
        for k, v in parse_cookie_string(raw_cookie).items():
            clean[k] = v
    return clean


def _normalize(data: Any) -> dict[str, Any]:
    base = _empty()
    if isinstance(data, dict):
        for key in base:
            if key in data and data[key] not in (None, ""):
                base[key] = data[key]
    if not isinstance(base["cookies"], dict):
        base["cookies"] = {}
    if not isinstance(base["params"], dict):
        base["params"] = {}
    if not isinstance(base["seed"], dict):
        base["seed"] = {}
    if not isinstance(base["article_tokens"], dict):
        base["article_tokens"] = {}
    if not isinstance(base["biz_keys"], dict):
        base["biz_keys"] = {}
    base["cookies"] = _heal_cookies(base["cookies"], str(base.get("cookie") or ""))
    base["cookie"] = "; ".join(f"{k}={v}" for k, v in base["cookies"].items())
    base["article_tokens"] = _prune_tokens(base["article_tokens"])
    base["biz_keys"] = _prune_biz_keys(base["biz_keys"])
    # Backfill key_biz for sessions captured before this field existed: the
    # profile_ext key comes with the opened article (last_article_url).
    if not base["key_biz"] and base["params"].get("key") and base["last_article_url"]:
        kq = parse_qs(urlparse(str(base["last_article_url"])).query)
        if (kq.get("__biz") or [""])[0]:
            base["key_biz"] = str(kq["__biz"][0])
    if base["key_biz"] and base["params"].get("key"):
        base["biz_keys"].setdefault(
            base["key_biz"],
            {"key": str(base["params"]["key"]), "captured_at": int(base.get("updated_at") or 0)},
        )
    # Backfill the per-article token binding for sessions captured by older
    # versions: the token came with last_article_url (the opened article).
    if not base["article_tokens"] and base["params"].get("appmsg_token") and base["last_article_url"]:
        q = {k: v[0] for k, v in parse_qs(urlparse(str(base["last_article_url"])).query).items() if v}
        if q.get("__biz") and q.get("mid"):
            key = article_key(q["__biz"], q["mid"], q.get("idx") or "1")
            base["article_tokens"] = {
                key: {
                    "token": str(base["params"]["appmsg_token"]),
                    "sn": str(q.get("sn") or ""),
                    "captured_at": int(base.get("updated_at") or 0),
                }
            }
    return base


def get_session() -> dict[str, Any]:
    raw = db.get_config(SESSION_KEY, "")
    if not raw:
        return _empty()
    try:
        data = json.loads(raw)
        session = _normalize(data)
    except Exception:
        return _empty()
    # Persist a repaired session once (e.g. wap_sid2 recovered from a
    # comma-separated Cookie header captured by an older version).
    if isinstance(data, dict) and (
        session["cookies"] != (data.get("cookies") or {})
        or session["cookie"] != (data.get("cookie") or "")
        or session["article_tokens"] != (data.get("article_tokens") or {})
        or session["biz_keys"] != (data.get("biz_keys") or {})
    ):
        try:
            db.set_config(SESSION_KEY, json.dumps(session, ensure_ascii=False))
        except Exception:
            pass
    return session


def merge_session(incoming: dict[str, Any], *, source: str = "manual", touch: bool = True) -> dict[str, Any]:
    """Merge freshly captured fields into the stored session.

    Non-empty incoming values win; cookies are merged key by key.
    """
    session = get_session()
    cookies = dict(session.get("cookies") or {})
    for k, v in (incoming.get("cookies") or {}).items():
        if v:
            cookies[str(k)] = str(v)
    if incoming.get("cookie"):
        for k, v in parse_cookie_string(str(incoming["cookie"])).items():
            cookies[k] = v
    session["cookies"] = _heal_cookies(cookies)
    if session["cookies"]:
        session["cookie"] = "; ".join(f"{k}={v}" for k, v in session["cookies"].items())
    else:
        session["cookie"] = ""
    params = dict(session.get("params") or {})
    for k, v in (incoming.get("params") or {}).items():
        if k in PARAM_KEYS and v not in (None, ""):
            params[k] = str(v)
    if params:
        session["params"] = params
    if incoming.get("user_agent"):
        session["user_agent"] = str(incoming["user_agent"])
    if incoming.get("seed"):
        seed = dict(incoming["seed"])
        seed["captured_at"] = int(time.time())
        session["seed"] = seed
    if incoming.get("last_article_url"):
        session["last_article_url"] = str(incoming["last_article_url"])
    # WeChat 4.x issues the profile_ext key per Official Account: remember which
    # account the latest captured key belongs to (so history lookups can explain
    # a mismatch), and keep earlier accounts' keys in a cache so asking for
    # account A's history still works after account B's article was opened.
    if incoming.get("key_biz") and incoming.get("params", {}).get("key"):
        new_biz = str(incoming["key_biz"])
        new_key = str(incoming["params"]["key"])
        session["key_biz"] = new_biz
        biz_keys = dict(session.get("biz_keys") or {})
        biz_keys[new_biz] = {"key": new_key, "captured_at": int(time.time())}
        session["biz_keys"] = _prune_biz_keys(biz_keys)
    # Wholesale per-account key cache, e.g. a session pushed from another machine.
    if isinstance(incoming.get("biz_keys"), dict):
        biz_keys = dict(session.get("biz_keys") or {})
        for biz, entry in incoming["biz_keys"].items():
            if not isinstance(entry, dict) or not entry.get("key"):
                continue
            prev = biz_keys.get(str(biz)) or {}
            if not prev or int(entry.get("captured_at") or 0) >= int(prev.get("captured_at") or 0):
                biz_keys[str(biz)] = {"key": str(entry["key"]), "captured_at": int(entry.get("captured_at") or 0)}
        session["biz_keys"] = _prune_biz_keys(biz_keys)
    article_token = incoming.get("article_token")
    if isinstance(article_token, dict) and article_token.get("key") and article_token.get("token"):
        tokens = dict(session.get("article_tokens") or {})
        prev = tokens.get(article_token["key"]) or {}
        tokens[article_token["key"]] = {
            "token": str(article_token["token"]),
            "sn": str(article_token.get("sn") or prev.get("sn") or ""),
            "captured_at": int(article_token.get("captured_at") or time.time()),
        }
        session["article_tokens"] = _prune_tokens(tokens)
    # Wholesale per-article token map, e.g. a session pushed from another machine.
    if isinstance(incoming.get("article_tokens"), dict):
        tokens = dict(session.get("article_tokens") or {})
        for key, entry in incoming["article_tokens"].items():
            if not isinstance(entry, dict) or not entry.get("token"):
                continue
            prev = tokens.get(key) or {}
            tokens[str(key)] = {
                "token": str(entry["token"]),
                "sn": str(entry.get("sn") or prev.get("sn") or ""),
                "captured_at": int(entry.get("captured_at") or time.time()),
            }
        session["article_tokens"] = _prune_tokens(tokens)
    if touch:
        session["source"] = source or session.get("source") or "manual"
        session["updated_at"] = int(time.time())
    # The current key (params.key) is the newest key of key_biz; keep its cache
    # entry in sync even if an incoming wholesale cache carried an older one.
    cur_biz = str(session.get("key_biz") or "")
    cur_key = str((session.get("params") or {}).get("key") or "")
    if cur_biz and cur_key:
        biz_keys = dict(session.get("biz_keys") or {})
        biz_keys[cur_biz] = {"key": cur_key, "captured_at": int(session.get("updated_at") or time.time())}
        session["biz_keys"] = _prune_biz_keys(biz_keys)
    db.set_config(SESSION_KEY, json.dumps(session, ensure_ascii=False))
    return session


def session_for_biz(session: dict[str, Any], biz: str) -> tuple[dict[str, Any], bool]:
    """Return (session_copy, used_cached_key) with params.key set for `biz`.

    If the current session key already belongs to `biz`, it is used as is.
    Otherwise a key captured earlier for `biz` is substituted from ``biz_keys``;
    the second value tells the caller the key came from that cache so a
    ``ret=-3`` failure can be reported accurately and the stale entry dropped.
    """
    biz = str(biz or "")
    if not biz:
        return session, False
    params = dict(session.get("params") or {})
    cur_key = str(params.get("key") or "")
    if str(session.get("key_biz") or "") == biz and cur_key:
        return session, False
    cached = (session.get("biz_keys") or {}).get(biz) or {}
    cached_key = str(cached.get("key") or "") if isinstance(cached, dict) else ""
    if cached_key:
        params["key"] = cached_key
        alt = dict(session)
        alt["params"] = params
        return alt, True
    return session, False


def forget_biz_key(biz: str) -> None:
    """Drop a cached per-account key that the server rejected (stale/expired)."""
    biz = str(biz or "")
    if not biz:
        return
    raw = db.get_config(SESSION_KEY, "")
    if not raw:
        return
    try:
        data = json.loads(raw)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    keys = data.get("biz_keys")
    if isinstance(keys, dict) and biz in keys and str(data.get("key_biz") or "") != biz:
        keys.pop(biz, None)
        data["biz_keys"] = keys
        try:
            db.set_config(SESSION_KEY, json.dumps(data, ensure_ascii=False))
        except Exception:
            pass


def clear_session() -> None:
    db.set_config(SESSION_KEY, "")


def _mask(value: str) -> str:
    value = str(value or "")
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:4]}…{value[-4:]}"


def is_usable(session: dict[str, Any] | None = None) -> bool:
    session = session or get_session()
    cookies = session.get("cookies") or {}
    params = session.get("params") or {}
    has_login_cookie = any(cookies.get(k) for k in ("wap_sid2", "wap_sid", "wxuin", "slave_sid", "data_ticket"))
    has_ticket = bool(params.get("pass_ticket") or params.get("key") or params.get("appmsg_token"))
    return bool(session.get("cookie") and has_login_cookie and has_ticket)


def status() -> dict[str, Any]:
    session = get_session()
    now = int(time.time())
    updated = int(session.get("updated_at") or 0)
    age = now - updated if updated else None
    cookies = session.get("cookies") or {}
    params = session.get("params") or {}
    # Fields the refresh flow can work with; purely informational for the UI.
    public_params = {
        k: (_mask(v) if k in SECRET_PARAM_KEYS else v)
        for k, v in params.items()
    }
    missing: list[str] = []
    if not cookies.get("wap_sid2") and not cookies.get("wap_sid"):
        missing.append("wap_sid2 Cookie")
    if not params.get("pass_ticket"):
        missing.append("pass_ticket")
    if not (params.get("key") or params.get("appmsg_token")):
        missing.append("key / appmsg_token")
    seed = session.get("seed") or {}
    cached_keys: list[dict[str, Any]] = []
    cur_biz = str(session.get("key_biz") or "")
    for biz, entry in sorted(
        (session.get("biz_keys") or {}).items(),
        key=lambda kv: int((kv[1] or {}).get("captured_at") or 0),
        reverse=True,
    )[:20]:
        at = int((entry or {}).get("captured_at") or 0)
        cached_keys.append({
            "biz": biz,
            "account": db.account_name_by_biz(biz) or "",
            "captured_at": at,
            "captured_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)) if at else "",
            "is_current": biz == cur_biz,
        })
    return {
        "has_session": bool(session.get("cookie") and params),
        "usable": is_usable(session),
        "source": session.get("source") or "",
        "updated_at": updated,
        "updated_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(updated)) if updated else "",
        "age_seconds": age,
        "fresh_minutes": max(0, 15 - int((age or 0) / 60)) if age is not None else 0,
        "cookie_names": sorted(cookies.keys()),
        "params": public_params,
        "missing": missing,
        "seed": {
            k: seed.get(k)
            for k in ("biz", "mid", "idx", "sn", "captured_at")
            if seed.get(k)
        },
        "last_article_url": session.get("last_article_url") or "",
        "key_biz": session.get("key_biz") or "",
        "key_account": db.account_name_by_biz(session.get("key_biz") or "") or "",
        "cached_keys": cached_keys,
        "token_count": len(session.get("article_tokens") or {}),
        "coverage": db.metrics_coverage(),
    }
