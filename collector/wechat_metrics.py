"""Engagement metrics, comments and WeChat-session helpers.

Works with a captured WeChat client session (see ``session.py``):

* the article page is requested with the captured cookies/params to obtain the
  per-article ``appmsg_token`` / ``comment_id``;
* ``/mp/getappmsgext`` returns read / like / wow ("在看") / comment counts;
* ``/mp/appmsg_comment`` returns the selected comments (and replies).

Nothing here talks to any server other than ``mp.weixin.qq.com``.
"""
from __future__ import annotations

import json
import random
import re
import shlex
import string
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx

from . import db, parser
from . import session as session_store
from .parser import CollectError, detect_block

MP_BASE = "https://mp.weixin.qq.com"
DEFAULT_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.47(0x18002f2c) NetType/WIFI Language/zh_CN"
)

METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "read_count": ("read_num", "read_num_new", "real_read_num", "int_page_read_count", "read_count"),
    # Current WeChat UI: "赞" uses old_like_num, "推荐/在看" uses like_num.
    # Verified against a real article page (window.appmsg_bar_data: praiseNum <-
    # old_like_count, recommendNum <- like_count) and its getappmsgext payload.
    "like_count": ("old_like_num", "old_like_count", "like_num", "like_count"),
    "wow_count": ("like_num", "recommend_num", "wow_num", "looking_num"),
    "share_count": ("share_num", "share_count", "forward_num"),
    "fav_count": ("add_to_fav_count", "fav_num", "fav_count", "collect_num"),
    "comment_count": ("comment_count", "elected_comment_total_cnt", "comment_total", "comment_num"),
    "reward_count": ("reward_total_count", "reward_count"),
}

CURL_ARG_FLAGS = {
    "-X", "--request", "-H", "--header", "-b", "--cookie", "-d", "--data", "--data-raw",
    "--data-binary", "--data-ascii", "--data-urlencode", "-A", "--user-agent", "--url",
    "-u", "--user", "-o", "--output", "--connect-timeout", "--max-time", "-m", "--proxy",
    "--resolve", "-e", "--referer", "--retry", "-x",
}


class MetricsError(Exception):
    """A user-facing failure while fetching metrics/comments."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


# WeChat answers temporary frequency control with ret=-6 (profile_ext) or
# ret=200013 "freq limit" (getappmsgext / comment). These are NOT expired
# sessions: reopening articles or hammering retries makes the risk of a ban
# worse, so keep the code and wording clearly distinct from "session_expired".
RATE_LIMIT_RET_CODES = {-6, 200013}
_RATE_LIMIT_HINTS = (
    "freq limit", "freq_limit", "freq control", "too frequent", "too many request",
    "操作频繁", "操作过于频繁", "访问过于频繁", "请求频繁", "请求过于频繁",
)
RATE_LIMIT_TIP = (
    "微信提示操作频繁，属临时频控，不是会话或 key 过期，不用重开文章或刷新会话；"
    "请稍后再试（建议等 10~30 分钟），期间别反复点击重试，以免触发更严的风控或封号。"
)


def looks_like_rate_limit(ret: Any = None, text: str = "") -> bool:
    """Whether a WeChat response is temporary frequency control rather than an expired session."""
    try:
        if ret is not None and ret != "" and int(str(ret).strip()) in RATE_LIMIT_RET_CODES:
            return True
    except (TypeError, ValueError):
        pass
    low = str(text or "").lower()
    return any(h in low for h in _RATE_LIMIT_HINTS)


# ---------------------------------------------------------------------------
# cURL / raw request parsing
# ---------------------------------------------------------------------------
def _normalize_curl_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\\\n\s*", " ", text)
    text = re.sub(r"\^\n\s*", " ", text)
    return text


def _parse_raw_http_request(text: str) -> dict[str, Any] | None:
    first, _, rest = text.partition("\n")
    m = re.match(r"^(GET|POST|PUT|HEAD|OPTIONS|DELETE)\s+(\S+)\s+HTTP/\d", first.strip())
    if not m:
        return None
    head, _, body = rest.partition("\n\n")
    headers: dict[str, str] = {}
    for line in head.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    url = m.group(2)
    if url.startswith("/"):
        host = headers.get("host", "mp.weixin.qq.com")
        url = f"https://{host}{url}"
    return {"method": m.group(1).upper(), "url": url, "headers": headers, "body": body.strip()}


def _regex_parse_curl(text: str) -> dict[str, Any]:
    url_m = re.search(r"https?://[^\s'\"\\]+", text)
    if not url_m:
        raise MetricsError("没有在内容里找到请求 URL（需要 mp.weixin.qq.com 的 cURL 或原始请求）", "bad_input")
    headers: dict[str, str] = {}
    for m in re.finditer(r"(?:-H|--header)\s+(['\"])(.*?)\1", text, re.S):
        if ":" in m.group(2):
            k, v = m.group(2).split(":", 1)
            headers[k.strip().lower()] = v.strip()
    body = ""
    for m in re.finditer(r"(?:--data-raw|--data-binary|--data|-d)\s+(['\"])(.*?)\1", text, re.S):
        body = m.group(2)
        break
    cm = re.search(r"(?:-b|--cookie)\s+(['\"])(.*?)\1", text, re.S)
    if cm:
        headers["cookie"] = cm.group(2)
    method_m = re.search(r"(?:-X|--request)\s+([A-Za-z]+)", text)
    return {
        "method": method_m.group(1).upper() if method_m else ("POST" if body else "GET"),
        "url": url_m.group(0),
        "headers": headers,
        "body": body,
    }


def parse_curl(text: str) -> dict[str, Any]:
    """Parse a cURL command (bash / Windows style) or a raw HTTP request."""
    raw = _normalize_curl_text(text)
    if not raw:
        raise MetricsError("内容为空", "bad_input")
    raw_req = _parse_raw_http_request(raw)
    if raw_req:
        return raw_req
    tokens: list[str] | None = None
    try:
        tokens = shlex.split(raw, posix=True)
    except ValueError:
        tokens = None
    if not tokens:
        return _regex_parse_curl(raw)
    method = ""
    url = ""
    headers: dict[str, str] = {}
    data_parts: list[str] = []
    cookie_arg = ""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        if t in CURL_ARG_FLAGS and nxt is not None:
            if t in ("-X", "--request"):
                method = nxt.upper()
            elif t in ("-H", "--header"):
                if ":" in nxt:
                    k, v = nxt.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            elif t in ("-b", "--cookie"):
                cookie_arg = nxt
            elif t in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode"):
                data_parts.append(nxt)
            elif t in ("-A", "--user-agent"):
                headers["user-agent"] = nxt
            elif t in ("--url",):
                url = nxt
            i += 2
            continue
        if t in ("-k", "-s", "-S", "-L", "-v", "-i", "-I", "--compressed", "--insecure", "--silent", "--location"):
            i += 1
            continue
        if not url and re.match(r"^https?://", t):
            url = t
        i += 1
    if not url:
        return _regex_parse_curl(raw)
    if cookie_arg:
        if "=" in cookie_arg:
            prev = headers.get("cookie", "")
            headers["cookie"] = f"{prev}; {cookie_arg}" if prev else cookie_arg
        else:
            headers["cookie"] = cookie_arg
    body = "&".join(p for p in data_parts if p)
    if not method:
        method = "POST" if body else "GET"
    return {"method": method, "url": url, "headers": headers, "body": body}


def _parse_cookie_string(cookie: str) -> dict[str, str]:
    return session_store.parse_cookie_string(cookie)


def _body_params(method: str, url: str, headers: dict[str, str], body: str) -> dict[str, str]:
    body = (body or "").strip()
    if not body:
        return {}
    ctype = (headers.get("content-type") or "").lower()
    if body.startswith("{") or "json" in ctype:
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                out: dict[str, str] = {}
                for k, v in data.items():
                    if isinstance(v, (str, int, float)):
                        out[k] = str(v)
                    elif isinstance(v, dict):
                        for kk, vv in v.items():
                            if isinstance(vv, (str, int, float)):
                                out[kk] = str(vv)
                return out
        except Exception:
            pass
    q = parse_qs(body, keep_blank_values=True)
    return {k: v[0] for k, v in q.items() if v}


def extract_session_from_request(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    body: str = "",
) -> dict[str, Any]:
    """Pull session-relevant cookies/params out of a captured request."""
    headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    parsed = urlparse(url)
    query = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items() if v}
    bparams = _body_params(method, url, headers, body)
    cookie_header = headers.get("cookie", "")
    cookies = _parse_cookie_string(cookie_header)
    merged = dict(bparams)
    merged.update({k: v for k, v in query.items() if v})
    params: dict[str, str] = {}
    for key in session_store.PARAM_KEYS:
        if merged.get(key):
            params[key] = str(merged[key])
    if not params.get("appmsg_token") and cookies.get("appmsg_token"):
        params["appmsg_token"] = cookies["appmsg_token"]
    out: dict[str, Any] = {
        "cookies": cookies,
        "cookie": cookie_header,
        "params": params,
        "user_agent": headers.get("user-agent", ""),
    }
    mp_host = parsed.netloc.lower() == "mp.weixin.qq.com"
    is_page = parsed.path == "/s" or parsed.path.startswith("/s/") or parsed.path.startswith("/mp/appmsg")
    is_getext = parsed.path.rstrip("/") == "/mp/getappmsgext"
    # WeChat issues appmsg_token per opened article; remember which article
    # this token belongs to so only that article is refreshed with it.
    token_in_url = query.get("appmsg_token") or ""
    token_ids: dict[str, str] = {}
    if is_page:
        token_ids = {
            "biz": query.get("__biz", ""),
            "mid": str(query.get("mid") or ""),
            "idx": str(query.get("idx") or "1"),
            "sn": query.get("sn", ""),
        }
    elif is_getext:
        token_ids = {
            "biz": merged.get("__biz", ""),
            "mid": str(merged.get("mid") or merged.get("appmsgid") or ""),
            "idx": str(merged.get("idx") or "1"),
            "sn": merged.get("sn", ""),
        }
    if mp_host and token_in_url and token_ids.get("biz") and token_ids.get("mid"):
        out["article_token"] = {
            "key": session_store.article_key(token_ids["biz"], token_ids["mid"], token_ids["idx"]),
            "token": token_in_url,
            "sn": token_ids.get("sn", ""),
            "captured_at": int(time.time()),
        }
    # WeChat 4.x binds the profile_ext `key` to one Official Account (the one
    # whose article was opened). Record which biz the captured key belongs to.
    # The biz may come from query params (__biz / biz), or the Referer when a
    # sub-request (profile_ext getmsg etc.) only carries the key.
    key_value = str(query.get("key") or merged.get("key") or "")
    biz_guess = str(
        token_ids.get("biz")
        or query.get("__biz") or query.get("biz")
        or merged.get("__biz") or merged.get("biz")
        or ""
    )
    if mp_host and not biz_guess and key_value:
        ref = headers.get("referer") or headers.get("referrer") or ""
        if ref:
            try:
                rq = parse_qs(urlparse(ref).query)
                biz_guess = str((rq.get("__biz") or rq.get("biz") or [""])[0] or "")
            except Exception:
                biz_guess = ""
    if mp_host and biz_guess and key_value:
        out["key_biz"] = biz_guess
    if is_getext:
        seed = {
            "biz": merged.get("__biz", ""),
            "mid": str(merged.get("mid") or merged.get("appmsgid") or ""),
            "idx": str(merged.get("idx") or "1"),
            "sn": merged.get("sn", ""),
            "captured_at": int(time.time()),
        }
        seed = {k: v for k, v in seed.items() if v}
        if seed.get("biz") and seed.get("mid"):
            out["seed"] = seed
    if parsed.netloc.lower() == "mp.weixin.qq.com" and (parsed.path.startswith("/s") or parsed.path.startswith("/mp/appmsg")):
        # Keep only non-sensitive identifying params; never persist pass_ticket/key/token in a URL.
        safe = {k: v for k, v in query.items() if k in ("__biz", "mid", "idx", "sn", "chksm", "scene", "srcid", "mpshare")}
        out["last_article_url"] = urlunparse(parsed._replace(query=urlencode(safe), fragment=""))
    return out


def import_curl(text: str) -> dict[str, Any]:
    """Import a copied cURL / raw request into the local session store."""
    req = parse_curl(text)
    parsed = urlparse(req["url"])
    if parsed.netloc.lower() != "mp.weixin.qq.com":
        raise MetricsError("只支持 mp.weixin.qq.com 的请求（公众号文章页 / getappmsgext / appmsg_comment）", "bad_input")
    incoming = extract_session_from_request(req["method"], req["url"], req["headers"], req["body"])
    has_any = bool(incoming["cookies"].get("wap_sid2") or incoming["cookies"].get("wap_sid") or incoming["params"].get("pass_ticket"))
    if not has_any:
        raise MetricsError(
            "没有从这段内容里找到微信会话信息（Cookie 中需要含 wap_sid2 / wap_sid，或 URL 中有 pass_ticket）。"
            "请确认复制的是微信客户端里打开文章、或 getappmsgext 的请求。",
            "bad_input",
        )
    saved = session_store.merge_session(incoming, source="curl")
    return {
        "path": parsed.path,
        "method": req["method"],
        "captured": {
            "cookies": sorted((incoming.get("cookies") or {}).keys()),
            "params": sorted((incoming.get("params") or {}).keys()),
            "seed": incoming.get("seed") or {},
            "last_article_url": incoming.get("last_article_url") or "",
        },
        "session": session_store.status(),
        "saved_at": saved.get("updated_at"),
    }


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------
def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if s.isdigit():
            return int(s)
    return None


def extract_metrics(payload: Any) -> dict[str, int]:
    """Pull read/like/wow/comment numbers out of a getappmsgext-like payload."""
    if not isinstance(payload, dict):
        return {}
    stat = payload.get("appmsgstat")
    candidates: list[dict[str, Any]] = []
    if isinstance(stat, dict):
        candidates.append(stat)
    for key in ("stat", "appmsg_stat", "data", "ext"):
        node = payload.get(key)
        if isinstance(node, dict):
            candidates.append(node)
            nested = node.get("appmsgstat")
            if isinstance(nested, dict):
                candidates.append(nested)
    candidates.append(payload)
    out: dict[str, int] = {}
    for target, aliases in METRIC_ALIASES.items():
        for cand in candidates:
            for alias in aliases:
                if alias in cand:
                    val = _as_int(cand.get(alias))
                    if val is not None:
                        out[target] = val
                        break
            if target in out:
                break
    return out


def _norm_reply(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "comment_id": str(item.get("content_id") or item.get("id") or item.get("reply_id") or ""),
        "nick_name": str(item.get("nick_name") or item.get("nickname") or ""),
        "content": str(item.get("content") or item.get("content_text") or ""),
        "like_num": _as_int(item.get("like_num") or item.get("like_count")) or 0,
        "create_time": _as_int(item.get("create_time")) or 0,
    }


def extract_comments(payload: Any) -> tuple[list[dict[str, Any]], int | None]:
    """Return (comments, total_count) from an appmsg_comment response."""
    if not isinstance(payload, dict):
        return [], None
    items = payload.get("elected_comment")
    if items is None:
        items = payload.get("comment_list") or payload.get("comments") or []
    if isinstance(items, dict):
        items = items.get("list") or items.get("elected_comment") or []
    # total_count is the total number of 留言 shown in the UI; elected_comment_total_cnt
    # only counts the selected comments returned by the API (often smaller).
    total = _as_int(payload.get("total_count"))
    if total is None:
        total = _as_int(payload.get("elected_comment_total_cnt"))
    if total is None:
        total = _as_int(payload.get("comment_count")) or _as_int(payload.get("total"))
    out: list[dict[str, Any]] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        content = str(it.get("content") or it.get("content_text") or "").strip()
        nick = str(it.get("nick_name") or it.get("nickname") or "").strip()
        if not content and not nick:
            continue
        replies_raw = it.get("reply_list")
        if replies_raw is None and isinstance(it.get("reply"), dict):
            replies_raw = it["reply"].get("reply_list")
        replies = [_norm_reply(r) for r in (replies_raw or []) if isinstance(r, dict)]
        out.append({
            "comment_id": str(it.get("content_id") or it.get("id") or it.get("comment_id") or ""),
            "nick_name": nick,
            "content": content,
            "like_num": _as_int(it.get("like_num") or it.get("like_count")) or 0,
            "create_time": _as_int(it.get("create_time")) or 0,
            "is_top": 1 if (it.get("is_top") or it.get("is_top_comment")) else 0,
            "replies": replies,
            "raw": it,
        })
    return out, total


def _api_error_text(payload: Any, body_text: str = "") -> str:
    if isinstance(payload, dict):
        base = payload.get("base_resp") if isinstance(payload.get("base_resp"), dict) else {}
        parts = []
        for key in ("err_msg", "errmsg", "ret", "wxtoken", "msg"):
            val = base.get(key, payload.get(key) if key in ("msg", "errmsg") else None)
            if val not in (None, "", 0, "0"):
                parts.append(f"{key}={val}")
        if parts:
            return "; ".join(parts)
        stat = payload.get("appmsgstat")
        if isinstance(stat, dict) and stat:
            return f"appmsgstat={json.dumps(stat, ensure_ascii=False)[:200]}"
    return (body_text or "").strip()[:200]


def _parse_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        text = (resp.text or "").strip()
        if text.startswith("{") or text.startswith("["):
            try:
                return json.loads(text)
            except Exception:
                pass
        return None


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------
def _with_query(url: str, extra: dict[str, Any], *, override: bool = False) -> str:
    parsed = urlparse(url)
    existing = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
    for k, v in extra.items():
        if v in (None, ""):
            continue
        if override or not existing.get(k):
            existing[k] = str(v)
    return urlunparse(parsed._replace(query=urlencode(existing)))


def _canonical_article_url(biz: str, mid: str, idx: str, sn: str, fallback: str = "") -> str:
    if biz and mid and sn:
        return f"{MP_BASE}/s?__biz={biz}&mid={mid}&idx={idx or '1'}&sn={sn}"
    return fallback


def _random_req_id() -> str:
    return f"{int(time.time())}" + "".join(random.choices(string.ascii_letters + string.digits, k=18))


class WeChatMetricsClient:
    """Performs page/API requests using a captured WeChat session."""

    def __init__(self, session: dict[str, Any] | None = None, *, transport: httpx.BaseTransport | None = None, timeout: float = 20.0):
        self.session = session or session_store.get_session()
        self.params = dict(self.session.get("params") or {})
        self.cookie = self.session.get("cookie") or "; ".join(
            f"{k}={v}" for k, v in (self.session.get("cookies") or {}).items()
        )
        self.ua = self.session.get("user_agent") or DEFAULT_MOBILE_UA
        headers = {
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        self.client = httpx.Client(headers=headers, timeout=timeout, follow_redirects=True, transport=transport)

    def close(self) -> None:
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- page -------------------------------------------------------------
    def _page_query(self) -> dict[str, str]:
        q = {k: self.params[k] for k in ("pass_ticket", "key", "uin", "wxtoken", "exportkey", "devicetype", "clientversion", "version") if self.params.get(k)}
        q.setdefault("wx_header", "1")
        q.setdefault("lang", "zh_CN")
        return q

    def fetch_page(self, article_url: str) -> dict[str, Any]:
        """Load an article page with the session and return its credentials."""
        return self.fetch_page_detail(article_url)["creds"]

    def fetch_page_detail(self, article_url: str) -> dict[str, Any]:
        """Load an article page with the session; return html + credentials."""
        url = _with_query(article_url, self._page_query())
        try:
            resp = self.client.get(url, headers={"Referer": "https://mp.weixin.qq.com/"})
        except httpx.TimeoutException as exc:
            raise MetricsError("请求文章页超时，请检查网络", "network") from exc
        except httpx.RequestError as exc:
            raise MetricsError(f"请求文章页失败: {exc.__class__.__name__}", "network") from exc
        if resp.status_code >= 400:
            raise MetricsError(f"文章页返回 HTTP {resp.status_code}", "http")
        html = resp.text
        reason = detect_block(html)
        if reason:
            code = "blocked" if ("环境异常" in reason or "验证" in reason or "频繁" in reason) else "page"
            raise MetricsError(reason, code)
        creds = parser.extract_page_credentials(html)
        q = {k: v[0] for k, v in parse_qs(urlparse(str(resp.url)).query).items()}
        creds["biz"] = creds.get("biz") or q.get("__biz", "")
        creds["mid"] = str(creds.get("mid") or q.get("mid") or "")
        creds["idx"] = str(creds.get("idx") or q.get("idx") or "1")
        creds["sn"] = creds.get("sn") or q.get("sn", "")
        creds["final_url"] = str(resp.url)
        return {"final_url": str(resp.url), "html": html, "creds": creds}

    # -- metrics ----------------------------------------------------------
    def _metrics_base_params(self, creds: dict[str, Any]) -> dict[str, str]:
        biz = creds.get("biz", "")
        mid = str(creds.get("mid", ""))
        idx = str(creds.get("idx") or "1")
        sn = creds.get("sn", "")
        token = creds.get("appmsg_token") or self.params.get("appmsg_token", "")
        params = {
            "__biz": biz,
            "appmsg_type": "9",
            "mid": mid,
            "idx": idx,
            "sn": sn,
            "is_need_ad": "0",
            "is_need_reward": "1",
            "both_ad": "0",
            "reward_uin_count": "0",
            "msg_daily_idx": str(creds.get("msg_daily_idx") or "1"),
            "is_original": str(creds.get("is_original") or 0),
            "comment_id": str(creds.get("comment_id") or ""),
            "uin": str(self.params.get("uin", "")),
            "key": str(self.params.get("key", "")),
            "pass_ticket": str(self.params.get("pass_ticket", "")),
            "wxtoken": str(self.params.get("wxtoken", "")),
            "devicetype": str(self.params.get("devicetype", "")),
            "clientversion": str(self.params.get("clientversion", "")),
            "version": str(self.params.get("version", "")),
            "exportkey": str(self.params.get("exportkey", "")),
            "appmsg_token": token,
            "x5": "0",
            "wx_header": "1",
            "f": "json",
        }
        return {k: v for k, v in params.items() if v != ""}

    def call_getappmsgext(self, creds: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Call /mp/getappmsgext. Returns (payload, attempted details)."""
        params = self._metrics_base_params(creds)
        if not params.get("appmsg_token"):
            raise MetricsError("没有拿到 appmsg_token：会话可能已过期，请在电脑版微信里重新打开任意一篇公众号文章后再试。", "session_expired")
        if not params.get("__biz") or not params.get("mid") or not params.get("sn"):
            raise MetricsError("缺少文章标识（__biz / mid / sn），无法请求互动数据", "no_article_ids")
        body = {
            "__biz": params["__biz"],
            "mid": params["mid"],
            "idx": params["idx"],
            "sn": params["sn"],
            "appmsg_type": "9",
            "is_only_read": "1",
            "is_temp_url": "0",
            "req_id": _random_req_id(),
            "pass_ticket": params.get("pass_ticket", ""),
            "key": params.get("key", ""),
            "uin": params.get("uin", ""),
        }
        api_headers = {
            "Accept": "*/*",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://mp.weixin.qq.com",
            "Referer": creds.get("final_url") or creds.get("article_url") or "https://mp.weixin.qq.com/",
        }
        attempts: list[dict[str, Any]] = []

        def reject_if_rate_limited(err_text: str) -> None:
            if looks_like_rate_limit(text=err_text):
                raise MetricsError(
                    f"getappmsgext 返回限流提示（{err_text}）：{RATE_LIMIT_TIP}",
                    "rate_limited",
                )

        # Attempt 1: modern style — POST with token in query, article ids in form body.
        # Attempt 2: all params in query via GET.
        # Attempt 3: all params in query via POST.
        q1 = {k: params[k] for k in ("appmsg_token", "x5", "wx_header", "f", "pass_ticket", "key", "uin", "wxtoken", "devicetype", "clientversion", "version") if params.get(k)}
        styles = (
            ("post_body", "POST", q1, body),
            ("get_query", "GET", params, None),
            ("post_all", "POST", params, body),
        )
        err = ""
        for style, method, query, form in styles:
            payload, err = self._try_metrics(f"{MP_BASE}/mp/getappmsgext", method, query, form, api_headers)
            attempts.append({"style": style, "ok": payload is not None, "error": err})
            if payload is not None:
                return payload, {"attempts": attempts, "params": {k: v for k, v in params.items() if k not in session_store.PARAM_KEYS}}
            # Frequency control is temporary: trying other encodings only burns requests.
            reject_if_rate_limited(err or "")
        last = err or "未知错误"
        # With a stale token WeChat still answers HTTP 200 / ret=0 but omits "appmsgstat"
        # entirely (only ads/album info come back), so a missing appmsgstat is treated
        # as an expired session/token rather than a generic API failure.
        expired = any(m in last.lower() for m in ("appmsgstat", "session", "token", "show=false"))
        code = "session_expired" if expired else "api"
        raise MetricsError(
            f"getappmsgext 没有返回阅读数据（{last}）。通常是当前微信会话或该文章的 appmsg_token 已失效："
            "请在电脑版微信里重新打开这篇文章（或任意一篇公众号文章刷新会话）后再试。",
            code,
        )

    def _try_metrics(self, url: str, method: str, query: dict[str, str], body: dict[str, str] | None, headers: dict[str, str]) -> tuple[dict[str, Any] | None, str]:
        try:
            if method == "GET":
                resp = self.client.get(url, params=query, headers=headers)
            else:
                resp = self.client.post(_with_query(url, query), data=body or {}, headers=headers)
        except httpx.TimeoutException:
            return None, "timeout"
        except httpx.RequestError as exc:
            return None, exc.__class__.__name__
        payload = _parse_json(resp)
        if not isinstance(payload, dict):
            return None, f"HTTP {resp.status_code} 非 JSON 响应: {(resp.text or '')[:120]}"
        base = payload.get("base_resp") if isinstance(payload.get("base_resp"), dict) else {}
        ret = _as_int(base.get("ret")) if base.get("ret") not in (None, "") else None
        stat = payload.get("appmsgstat")
        metrics = extract_metrics(payload)
        if metrics:
            return payload, ""
        ret_top = _as_int(payload.get("ret"))
        if ret_top not in (None, 0):
            return None, _api_error_text(payload, resp.text)
        if ret not in (None, 0):
            return None, _api_error_text(payload, resp.text)
        if not stat:
            # Stale token: WeChat still returns ret=0 with ads/album info only.
            return None, "响应中没有 appmsgstat"
        if isinstance(stat, dict) and stat.get("show") is False:
            return None, "appmsgstat.show=false（可能未登录或无权限）"
        return None, _api_error_text(payload, resp.text) or "appmsgstat 为空"

    # -- comments ---------------------------------------------------------
    def call_comments(self, creds: dict[str, Any]) -> tuple[list[dict[str, Any]], int | None, dict[str, Any]]:
        token = creds.get("appmsg_token") or self.params.get("appmsg_token", "")
        comment_id = str(creds.get("comment_id") or "")
        if not token:
            raise MetricsError("没有拿到 appmsg_token：会话可能已过期，请在微信里重新打开文章后再试。", "session_expired")
        if not comment_id:
            raise MetricsError("这篇文章没有 comment_id（可能未开启评论或页面未返回），无法获取评论。", "no_comments")
        params = {
            "action": "getcomment",
            "scene": "0",
            "__biz": creds.get("biz", ""),
            "appmsgid": str(creds.get("mid", "")),
            "idx": str(creds.get("idx") or "1"),
            "comment_id": comment_id,
            "offset": "0",
            "limit": "100",
            "uin": self.params.get("uin", ""),
            "key": self.params.get("key", ""),
            "pass_ticket": self.params.get("pass_ticket", ""),
            "wxtoken": self.params.get("wxtoken", ""),
            "devicetype": self.params.get("devicetype", ""),
            "clientversion": self.params.get("clientversion", ""),
            "appmsg_token": token,
            "x5": "0",
            "wx_header": "1",
            "f": "json",
        }
        params = {k: v for k, v in params.items() if v != ""}
        headers = {
            "Accept": "*/*",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": creds.get("final_url") or creds.get("article_url") or "https://mp.weixin.qq.com/",
        }
        try:
            resp = self.client.get(f"{MP_BASE}/mp/appmsg_comment", params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise MetricsError("请求评论接口超时", "network") from exc
        except httpx.RequestError as exc:
            raise MetricsError(f"请求评论接口失败: {exc.__class__.__name__}", "network") from exc
        payload = _parse_json(resp)
        if not isinstance(payload, dict):
            raise MetricsError(f"评论接口返回异常（HTTP {resp.status_code}）", "api")
        base = payload.get("base_resp") if isinstance(payload.get("base_resp"), dict) else {}
        ret = _as_int(base.get("ret")) if base.get("ret") not in (None, "") else _as_int(payload.get("ret"))
        if ret not in (None, 0):
            err_text = _api_error_text(payload, resp.text)
            if looks_like_rate_limit(ret, err_text):
                raise MetricsError(f"评论接口返回限流提示（{err_text}）：{RATE_LIMIT_TIP}", "rate_limited")
            raise MetricsError(f"评论接口返回错误：{err_text}", "session_expired")
        comments, total = extract_comments(payload)
        return comments, total, payload


# ---------------------------------------------------------------------------
# High-level refresh flows
# ---------------------------------------------------------------------------
def _article_creds(article: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    biz = article.get("biz") or article.get("account_biz") or ""
    mid = str(article.get("mid") or "")
    idx = str(article.get("idx") or "1")
    sn = article.get("sn") or ""
    comment_id = str(article.get("comment_id") or "")
    seed = session.get("seed") or {}
    if seed and seed.get("biz") == biz and str(seed.get("mid", "")) == mid and str(seed.get("idx", "1")) == idx:
        sn = sn or seed.get("sn", "")
    return {"biz": biz, "mid": mid, "idx": idx, "sn": sn, "comment_id": comment_id}


def _prepare(client: WeChatMetricsClient, article: dict[str, Any], *, include_comments: bool = False) -> tuple[dict[str, Any], dict[str, int]]:
    """Ensure article ids + fresh appmsg_token. Returns (creds, page_metrics)."""
    creds = _article_creds(article, client.session)
    page_metrics: dict[str, int] = {}
    url = article.get("url") or ""
    tokens = client.session.get("article_tokens") or {}
    per = (
        session_store.article_token_for(client.session, creds["biz"], creds["mid"], creds["idx"])
        if creds["biz"] and creds["mid"] else None
    )
    if tokens and not per and creds["biz"] and creds["mid"]:
        # WeChat's appmsg_token is issued per opened article: tokens captured
        # for other articles are rejected by getappmsgext, so fail fast instead
        # of burning requests (and triggering captcha) with a wrong token.
        raise MetricsError(
            "当前会话里没有这篇文章的 appmsg_token：微信的 appmsg_token 按文章发放，抓包记录到的 token 只适用于在微信里打开过的那篇文章。"
            "请在电脑版微信里打开这篇文章一次（保持抓包助手运行），再回来刷新。",
            "no_article_token",
        )
    has_ids = bool(creds["biz"] and creds["mid"] and creds["sn"])
    has_token = bool(per or client.params.get("appmsg_token"))
    # With a token bound to this article we already have everything needed for
    # metrics; only load the page when comment ids are needed but missing.
    can_skip_page = bool(per and has_ids and (not include_comments or (article.get("comment_id") or "")))
    if url.startswith("http") and "/s" in url and not can_skip_page:
        try:
            page = client.fetch_page(url)
        except MetricsError as exc:
            # Page failed but we may still have ids + a usable token.
            if not (has_ids and has_token):
                raise
            page = None
        if page:
            for key in ("biz", "mid", "idx", "sn", "comment_id"):
                if page.get(key):
                    creds[key] = str(page[key]) if key != "biz" else page[key]
            creds["appmsg_token"] = page.get("appmsg_token") or ""
            creds["msg_daily_idx"] = page.get("msg_daily_idx") or "1"
            creds["is_original"] = page.get("is_original") or 0
            creds["final_url"] = page.get("final_url") or url
            if page.get("read_count"):
                for key in ("read_count", "like_count", "wow_count", "share_count", "fav_count", "comment_count", "reward_count"):
                    if page.get(key):
                        page_metrics[key] = int(page[key])
            db.update_article_creds(int(article["id"]), creds)
    if per and per.get("token"):
        creds["appmsg_token"] = per["token"]
    creds["article_url"] = url
    return creds, page_metrics


def refresh_article(article_id: int, *, include_comments: bool = False, client: WeChatMetricsClient | None = None) -> dict[str, Any]:
    """Refresh metrics (and optionally comments) for one stored article."""
    article = db.get_article(int(article_id))
    if not article:
        raise MetricsError("文章不存在", "not_found")
    own_client = client is None
    if own_client:
        if not session_store.is_usable():
            raise MetricsError("还没有可用的微信会话：请先在「互动数据」页导入 cURL 或开启抓包捕获。", "no_session")
        client = WeChatMetricsClient()
    try:
        creds, page_metrics = _prepare(client, article, include_comments=include_comments)
        result: dict[str, Any] = {
            "ok": True,
            "article_id": int(article_id),
            "title": article.get("title", ""),
            "metrics": {},
            "comment_count": 0,
            "comment_error": "",
            "source": "getappmsgext",
        }
        try:
            payload, _detail = client.call_getappmsgext(creds)
            metrics = extract_metrics(payload)
            if not metrics and page_metrics:
                metrics = dict(page_metrics)
                result["source"] = "page"
            if not metrics:
                raise MetricsError("接口响应里没有可识别的阅读数", "api")
            ts = int(time.time())
            db.save_metrics(int(article_id), metrics, source=result["source"], raw=payload, ts=ts)
            result["metrics"] = metrics
        except MetricsError as exc:
            # Frequency control is temporary and rate-limit sensitive: surface it
            # instead of silently falling back or retrying other requests.
            if exc.code == "rate_limited":
                raise
            if page_metrics:
                db.save_metrics(int(article_id), page_metrics, source="page", ts=int(time.time()))
                result["metrics"] = page_metrics
                result["source"] = "page"
                result["warning"] = f"getappmsgext 失败，已用页面内的数据回填：{exc}"
            else:
                raise
        if include_comments:
            try:
                comments, total, _payload = client.call_comments(creds)
                saved = db.save_comments(int(article_id), comments, total=total if total is not None else None)
                result["saved_comments"] = saved
                result["comment_count"] = total if total is not None else saved
                if total is None and "comment_count" not in result["metrics"]:
                    db.save_metrics(int(article_id), {"comment_count": saved}, source="appmsg_comment", ts=int(time.time()))
                    result["metrics"]["comment_count"] = saved
            except MetricsError as exc:
                result["comment_error"] = str(exc)
        return result
    finally:
        if own_client:
            client.close()


def refresh_articles(
    ids: list[int],
    *,
    include_comments: bool = False,
    delay_range: tuple[float, float] = (1.2, 2.4),
    max_consecutive_expired: int = 2,
    progress: Callable[[dict[str, Any]], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Refresh a batch of articles politely (sequential with random delay).

    ``progress`` receives {done,total,ok,failed,current,title,message,stage} after each
    article; ``should_stop`` allows cooperative cancellation between articles.
    """
    ids = [int(i) for i in ids]
    if not ids:
        raise MetricsError("没有需要刷新的文章", "bad_input")
    if not session_store.is_usable():
        raise MetricsError("还没有可用的微信会话：请先在「互动数据」页导入 cURL 或开启抓包捕获。", "no_session")
    results: list[dict[str, Any]] = []
    ok = 0
    expired_streak = 0
    stopped = False
    stopped_reason = "会话失效，已停止后续请求"
    cancelled = False
    total = len(ids)

    def emit(done: int, current: str = "", message: str = "", stage: str = "refresh") -> None:
        if not progress:
            return
        try:
            progress({
                "stage": stage, "done": done, "total": total, "ok": ok, "failed": done - ok,
                "current": current, "message": message,
            })
        except Exception:
            pass

    emit(0, message="开始刷新互动数据")
    with WeChatMetricsClient() as client:
        for idx, aid in enumerate(ids):
            if not stopped and not cancelled and should_stop and should_stop():
                cancelled = True
                stopped = True
            if stopped:
                results.append({"ok": False, "article_id": aid, "error": "任务已取消" if cancelled else stopped_reason,
                                "code": "cancelled" if cancelled else "skipped"})
                emit(idx + 1, current=f"文章 #{aid}", message="任务已取消" if cancelled else "已停止后续请求",
                     stage="cancelled" if cancelled else "refresh")
                continue
            title = ""
            try:
                art = db.get_article(aid)
                title = (art or {}).get("title", "") or f"文章 #{aid}"
            except Exception:
                title = f"文章 #{aid}"
            try:
                res = refresh_article(aid, include_comments=include_comments, client=client)
                ok += 1
                expired_streak = 0
                results.append(res)
                m = res.get("metrics") or {}
                db.log(
                    "info",
                    f"文章 #{aid} 互动数据已更新：阅读 {m.get('read_count', 0)} / 点赞 {m.get('like_count', 0)}"
                    f" / 在看 {m.get('wow_count', 0)} / 评论 {res.get('comment_count', m.get('comment_count', 0))}"
                    f"（来源 {res.get('source', '')}{'，' + res['comment_error'] if res.get('comment_error') else ''}）",
                )
                emit(idx + 1, current=res.get("title") or title)
            except MetricsError as exc:
                results.append({"ok": False, "article_id": aid, "error": str(exc), "code": exc.code})
                db.log("warn", f"文章 #{aid} 刷新失败（{exc.code}）：{str(exc)[:240]}")
                if exc.code == "rate_limited":
                    # Stop the whole batch on first frequency-control signal instead
                    # of hammering WeChat article by article.
                    stopped = True
                    stopped_reason = "微信提示操作频繁，已停止后续请求（避免触发风控）"
                elif exc.code == "session_expired":
                    expired_streak += 1
                    if expired_streak >= max_consecutive_expired:
                        stopped = True
                else:
                    expired_streak = 0
                emit(idx + 1, current=title, message=str(exc)[:160])
            except Exception as exc:  # pragma: no cover - defensive
                results.append({"ok": False, "article_id": aid, "error": f"内部错误: {exc.__class__.__name__}: {exc}", "code": "error"})
                db.log("warn", f"文章 #{aid} 刷新异常：{exc.__class__.__name__}: {str(exc)[:200]}")
                emit(idx + 1, current=title, message=f"内部错误: {exc.__class__.__name__}")
            if idx < len(ids) - 1 and not stopped:
                time.sleep(random.uniform(*delay_range))
    emit(total, message="任务已取消" if cancelled else "刷新完成", stage="cancelled" if cancelled else "done")
    return {
        "total": total,
        "ok": ok,
        "failed": total - ok,
        "cancelled": cancelled,
        "results": results,
        "session": session_store.status(),
    }


# ---------------------------------------------------------------------------
# Proxy ingestion (called by capture_proxy.py)
# ---------------------------------------------------------------------------
def _ids_from_request(url: str, body: str = "") -> dict[str, str]:
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query, keep_blank_values=True).items() if v}
    b = parse_qs(body or "", keep_blank_values=True)
    for k, v in b.items():
        if v and k not in q:
            q[k] = v[0]
    return {
        "biz": q.get("__biz", ""),
        "mid": str(q.get("mid") or q.get("appmsgid") or ""),
        "idx": str(q.get("idx") or "1"),
        "sn": q.get("sn", ""),
    }


def ingest_proxy_response(
    *,
    url: str,
    method: str = "GET",
    request_headers: dict[str, str] | None = None,
    request_body: str = "",
    response_body: str = "",
    response_headers: dict[str, str] | None = None,
    status: int = 200,
) -> dict[str, Any]:
    """Handle one HTTP response captured by the local proxy."""
    parsed = urlparse(url)
    if parsed.netloc.lower() != "mp.weixin.qq.com":
        return {"handled": False}
    path = parsed.path.rstrip("/") or "/"
    summary: dict[str, Any] = {"handled": True, "path": path}
    session_in = extract_session_from_request(method, url, request_headers or {}, request_body or "")
    is_article_page = path == "/s" or path.startswith("/s/") or path == "/mp/appmsg"
    is_metrics = path == "/mp/getappmsgext"
    is_comment = path == "/mp/appmsg_comment"
    if not (is_article_page or is_metrics or is_comment):
        # 公众号主页/历史消息(profile_ext)等接口的 URL 也带会话 key。页面走缓存、
        # 没有正文页请求时，靠这些请求里的长 key 刷新会话；jsmonitor 等埋点里的
        # 短 key（约 70 字符）不是 profile_ext 的 key，必须忽略。
        profile_key = str((session_in.get("params") or {}).get("key") or "")
        if len(profile_key) < 128:
            return {"handled": False}
        prev_key = str((session_store.get_session().get("params") or {}).get("key") or "")
        merged = session_store.merge_session(session_in, source="proxy")
        biz = str(merged.get("key_biz") or "")
        summary.update({
            "kind": "session",
            "key_updated": str((merged.get("params") or {}).get("key") or "") != prev_key,
            "key_biz": biz,
            "key_account": db.account_name_by_biz(biz) if biz else "",
        })
        return summary

    if is_article_page:
        ct = str((response_headers or {}).get("content-type") or (response_headers or {}).get("Content-Type") or "").lower()
        if status >= 400 or (ct and "html" not in ct):
            return {"handled": False}
        creds = parser.extract_page_credentials(response_body)
        url_ids = _ids_from_request(url)
        ids = {
            "biz": creds.get("biz") or url_ids["biz"],
            "mid": str(creds.get("mid") or url_ids["mid"] or ""),
            "idx": str(creds.get("idx") or url_ids["idx"] or "1"),
            "sn": creds.get("sn") or url_ids["sn"],
            "comment_id": str(creds.get("comment_id") or ""),
        }
        page_token = str(session_in.get("params", {}).get("appmsg_token") or creds.get("appmsg_token") or "")
        if creds.get("appmsg_token"):
            session_in.setdefault("params", {})["appmsg_token"] = creds["appmsg_token"]
        for key in ("pass_ticket", "key", "uin", "wxtoken"):
            if creds.get(key) and not session_in.setdefault("params", {}).get(key):
                session_in["params"][key] = creds[key]
        if page_token and ids["biz"] and ids["mid"]:
            session_in["article_token"] = {
                "key": session_store.article_key(ids["biz"], ids["mid"], ids["idx"]),
                "token": page_token,
                "sn": ids["sn"],
                "captured_at": int(time.time()),
            }
        session_store.merge_session(session_in, source="proxy")
        article = db.find_article_by_ids(ids["biz"], ids["mid"], ids["idx"])
        if article is None and response_body and "js_content" in response_body and ids["biz"] and ids["mid"]:
            canonical = _canonical_article_url(ids["biz"], ids["mid"], ids["idx"], ids["sn"], fallback="")
            page_url = canonical or url
            try:
                data = parser.parse_article(response_body, page_url)
                if canonical:
                    data["url"] = canonical
                    data["url_hash"] = db.hash_url(canonical)
                data["source"] = "capture"
                data["biz"] = ids["biz"]
                data["comment_id"] = ids["comment_id"]
                aid = db.save_article(data)
                article = db.get_article(aid)
                summary["created_article"] = aid
            except CollectError:
                article = None
        if article is not None:
            db.update_article_creds(int(article["id"]), ids)
            page_metrics = {k: int(creds[k]) for k in ("read_count", "like_count", "wow_count", "share_count", "fav_count", "comment_count", "reward_count") if creds.get(k)}
            if page_metrics:
                db.save_metrics(int(article["id"]), page_metrics, source="page", ts=int(time.time()))
            summary.update({
                "article_id": int(article["id"]),
                "title": article.get("title", ""),
                "kind": "article_page",
                "token_bound": bool(session_in.get("article_token")),
            })
        return summary

    session_store.merge_session(session_in, source="proxy")
    if is_metrics:
        payload = None
        text = response_body or ""
        try:
            payload = json.loads(text)
        except Exception:
            payload = None
        metrics = extract_metrics(payload) if payload else {}
        if not metrics:
            summary.update({"kind": "getappmsgext", "stored": False})
            return summary
        ids = _ids_from_request(url, request_body)
        if not ids["mid"]:
            seed = session_in.get("seed") or {}
            ids = {**ids, **{k: seed.get(k, "") for k in ("biz", "mid", "idx", "sn") if seed.get(k)}}
        article = db.find_article_by_ids(ids["biz"], ids["mid"], ids["idx"])
        if article is None:
            summary.update({"kind": "getappmsgext", "stored": False, "reason": "article_not_in_library", "ids": ids})
            return summary
        db.update_article_creds(int(article["id"]), ids)
        db.save_metrics(int(article["id"]), metrics, source="getappmsgext", raw=payload, ts=int(time.time()))
        summary.update({"kind": "getappmsgext", "stored": True, "article_id": int(article["id"]), "metrics": metrics})
        return summary

    # appmsg_comment
    payload = None
    try:
        payload = json.loads(response_body or "")
    except Exception:
        payload = None
    comments, total = extract_comments(payload) if isinstance(payload, dict) else ([], None)
    ids = _ids_from_request(url, request_body)
    article = db.find_article_by_ids(ids["biz"], ids["mid"], ids["idx"])
    if article is None:
        summary.update({"kind": "appmsg_comment", "stored": False, "reason": "article_not_in_library"})
        return summary
    saved = db.save_comments(int(article["id"]), comments, total=total) if comments else 0
    if total is not None:
        db.save_metrics(int(article["id"]), {"comment_count": total}, source="appmsg_comment", ts=int(time.time()))
    summary.update({"kind": "appmsg_comment", "stored": bool(saved), "article_id": int(article["id"]), "saved_comments": saved, "total": total})
    return summary
