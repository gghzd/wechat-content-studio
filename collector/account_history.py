"""Fetch an official account's article list for a date range.

Uses the same captured WeChat client session as the metrics refresh: the
``/mp/profile_ext?action=getmsg`` endpoint returns the account's recent article
list (including multi-article pushes) page by page. Nothing talks to any server
other than ``mp.weixin.qq.com``.
"""
from __future__ import annotations

import html as html_lib
import json
import random
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

import httpx

from . import db, fetcher, parser, wechat_metrics
from . import session as session_store
from .parser import CollectError, format_ts, normalize_url

MP_BASE = "https://mp.weixin.qq.com"
DEFAULT_COUNT = 10
MAX_PAGES_HARD = 200


class HistoryError(Exception):
    def __init__(self, message: str, code: str = "history_error"):
        super().__init__(message)
        self.code = code


def resolve_biz(value: str) -> str:
    """Accept a raw __biz value, an article URL carrying __biz, or a short /s/ link."""
    text = (value or "").strip()
    if not text:
        raise HistoryError("请填写公众号的 __biz，或粘贴该号任意一篇文章的链接", "bad_input")
    if "mp.weixin.qq.com" in text:
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        biz = (qs.get("__biz") or [""])[0].strip()
        if biz:
            return biz
        # Short link (/s/xxxx): open it with the captured session to read its biz.
        from . import wechat_metrics

        if not session_store.is_usable():
            raise HistoryError(
                "这是短链接，里面没有 __biz；需要先在「互动数据」页配置微信会话，或改填该号的 __biz（形如 MzI0NTgwMzI2MA==）。",
                "no_session",
            )
        client = wechat_metrics.WeChatMetricsClient()
        try:
            page = client.fetch_page(text)
            biz = (page.get("biz") or "").strip()
            if not biz:
                raise HistoryError("没能从这篇文章里解析出 __biz", "bad_input")
            return biz
        except wechat_metrics.MetricsError as exc:
            raise HistoryError(f"打开文章失败：{exc}", exc.code) from exc
        finally:
            client.close()
    if text.isdigit():
        # fakeid / bizuin number → string form used by profile_ext
        return text
    return text


def _parse_general_msg_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if not isinstance(raw, dict):
        return []
    entries: list[dict[str, Any]] = []
    for item in raw.get("list") or []:
        if not isinstance(item, dict):
            continue
        comm = item.get("comm_msg_info") if isinstance(item.get("comm_msg_info"), dict) else {}
        info = item.get("app_msg_ext_info") if isinstance(item.get("app_msg_ext_info"), dict) else None
        if not info:
            continue
        ts = int(comm.get("datetime") or 0)
        group = [info] + [x for x in (info.get("multi_app_msg_item_list") or []) if isinstance(x, dict)]
        for idx, node in enumerate(group, start=1):
            url = html_lib.unescape(str(node.get("content_url") or "")).replace("\\/", "/")
            qs = {k: v[0] for k, v in parse_qs(urlparse(url).query).items() if v}
            biz, mid, sn = qs.get("__biz", ""), qs.get("mid", ""), qs.get("sn", "")
            if not (biz and mid and sn):
                continue
            entries.append({
                "biz": biz,
                "mid": str(mid),
                "idx": str(qs.get("idx") or idx),
                "sn": sn,
                "title": html_lib.unescape(str(node.get("title") or "")).strip(),
                "digest": html_lib.unescape(str(node.get("digest") or "")).strip(),
                "author": html_lib.unescape(str(node.get("author") or "")).strip(),
                "cover_url": html_lib.unescape(str(node.get("cover") or "")).strip(),
                "publish_ts": ts,
                "url": f"https://mp.weixin.qq.com/s?__biz={biz}&mid={mid}&idx={qs.get('idx') or idx}&sn={sn}",
            })
    return entries


def _request_page(
    client: httpx.Client, biz: str, offset: int, count: int, session: dict[str, Any],
    *, key_from_cache: bool = False,
) -> dict[str, Any]:
    params = session.get("params") or {}
    q = {
        "action": "getmsg", "__biz": biz, "f": "json", "offset": str(offset), "count": str(count),
        "is_ok": "1", "scene": "124", "uin": params.get("uin", ""), "key": params.get("key", ""),
        "pass_ticket": params.get("pass_ticket", ""), "wxtoken": "", "appmsg_token": "", "x5": "0",
    }
    headers = {
        "User-Agent": session.get("user_agent") or "Mozilla/5.0 MicroMessenger",
        "Cookie": session.get("cookie") or "",
        "Referer": f"{MP_BASE}/mp/profile_ext?action=home&__biz={biz}&scene=124",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "*/*",
    }
    try:
        resp = client.get(f"{MP_BASE}/mp/profile_ext", params=q, headers=headers)
    except httpx.TimeoutException as exc:
        raise HistoryError("请求公众号历史消息超时", "timeout") from exc
    except httpx.RequestError as exc:
        raise HistoryError(f"网络请求失败: {exc.__class__.__name__}", "network") from exc
    text = (resp.text or "").strip()
    try:
        data = resp.json()
    except Exception:
        snippet = text[:120].replace("\n", " ")
        if wechat_metrics.looks_like_rate_limit(text=text):
            raise HistoryError(
                f"历史消息接口返回了频控页面（HTTP {resp.status_code}）：{snippet}。{wechat_metrics.RATE_LIMIT_TIP}",
                "rate_limited",
            )
        raise HistoryError(
            f"历史消息接口没有返回 JSON（HTTP {resp.status_code}）：{snippet}。会话可能已过期或触发了验证，请回电脑版微信重新打开一篇文章刷新会话后再试。",
            "session_expired",
        )
    if not isinstance(data, dict):
        raise HistoryError("历史消息接口返回格式异常", "api")
    ret = data.get("ret")
    if ret not in (None, 0, "0"):
        msg = data.get("errmsg") or ""
        # ret=-6 (and any "freq limit"/"操作频繁" reply) is temporary frequency
        # control, NOT an expired key: telling the user to reopen the article
        # or refresh the session only invites repeated retries and a ban risk.
        if wechat_metrics.looks_like_rate_limit(ret, str(msg)):
            raise HistoryError(
                f"历史消息接口返回 ret={ret} {msg}：{wechat_metrics.RATE_LIMIT_TIP}",
                "rate_limited",
            )
        code = "session_expired" if any(x in str(msg).lower() for x in ("session", "login", "ticket", "key")) or ret in (200003, 200040) else "api"
        tip = "；会话或 key 已过期，请在电脑版微信重新打开一篇文章后在「互动数据」页刷新会话" if code == "session_expired" else ""
        if str(ret) == "-3":
            # WeChat 4.x issues profile_ext keys per Official Account. Opening an
            # article of account A refreshes the session, but its key is rejected
            # for account B ("ret=-3 no session"). Tell the user exactly which
            # account's article to open.
            target = db.account_name_by_biz(biz)
            target_label = f"「{target}」" if target else "目标公众号"
            if key_from_cache:
                tip = (
                    f"；之前从{target_label}抓到的 key 已失效（可能已过期）。"
                    f"请先在电脑版微信里打开一次{target_label}的任意文章，再回来重试"
                )
            else:
                key_biz = str(session.get("key_biz") or "")
                if key_biz and key_biz != biz:
                    cur = db.account_name_by_biz(key_biz) or key_biz
                    tip = (
                        f"；微信 4.x 的会话 key 按公众号发放：当前 key 来自「{cur}」，"
                        f"而这次要抓的是{target_label}。请先在电脑版微信里打开一次{target_label}的任意文章，再回来重试"
                    )
                else:
                    tip = "；请确认刚才在电脑版微信里打开的是这个公众号的文章（key 按公众号发放），重开后若仍失败可稍等半分钟再试"
        raise HistoryError(f"历史消息接口返回 ret={ret} {msg}{tip}", code)
    return data


def fetch_account_history(
    biz: str,
    *,
    since_ts: int = 0,
    until_ts: int = 0,
    max_pages: int = 20,
    count: int = DEFAULT_COUNT,
    delay_range: tuple[float, float] = (1.0, 2.0),
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Return the account's articles whose publish_ts is in [since_ts, until_ts]."""
    if not session_store.is_usable():
        raise HistoryError("还没有可用的微信会话：请先在「互动数据」页导入 cURL 或开启抓包捕获。", "no_session")
    session, used_cached = session_store.session_for_biz(session_store.get_session(), biz)
    pages = 0
    scanned = 0
    offset = 0
    truncated = False
    stale_pages = 0
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    own_client = client is None
    if client is None:
        client = httpx.Client(timeout=20, follow_redirects=True)
    try:
        while pages < min(int(max_pages), MAX_PAGES_HARD):
            try:
                data = _request_page(client, biz, offset, count, session, key_from_cache=used_cached)
            except HistoryError as exc:
                if used_cached and exc.code == "session_expired" and "ret=-3" in str(exc):
                    session_store.forget_biz_key(biz)
                raise
            pages += 1
            batch = _parse_general_msg_list(data.get("general_msg_list"))
            if not batch:
                break
            stop = False
            fresh = 0
            for entry in batch:
                scanned += 1
                key = f"{entry['mid']}|{entry['idx']}|{entry['sn']}"
                if key in seen:
                    continue
                seen.add(key)
                fresh += 1
                ts = entry["publish_ts"]
                if ts and until_ts and ts > until_ts:
                    continue
                if ts and since_ts and ts < since_ts:
                    stop = True
                    break
                items.append(entry)
            if stop:
                break
            # Guard against an endpoint that ignores `offset` and repeats the same page.
            stale_pages = stale_pages + 1 if fresh == 0 else 0
            if stale_pages >= 2:
                break
            next_offset = data.get("next_offset")
            try:
                next_offset = int(next_offset)
            except (TypeError, ValueError):
                next_offset = offset + len(batch) if data.get("can_msg_continue") else offset
            # WeChat currently returns can_msg_continue=0 even when further pages exist
            # (observed 2026-12: 10 items per page, next_offset 0→12→24…, can_msg_continue always 0).
            # The reliable stop signal is next_offset no longer advancing.
            if next_offset <= offset:
                break
            offset = next_offset
            if pages < int(max_pages):
                time.sleep(random.uniform(*delay_range))
        else:
            truncated = True
    finally:
        if own_client:
            client.close()
    items.sort(key=lambda x: (x.get("publish_ts") or 0, x.get("mid") or ""))
    return {
        "biz": biz,
        "count": len(items),
        "pages": pages,
        "scanned": scanned,
        "truncated": truncated,
        "since_ts": since_ts,
        "until_ts": until_ts,
        "items": items,
        "account_name": _account_name_for_biz(biz),
        "key_source": "cached" if used_cached else "current",
    }


def _account_name_for_biz(biz: str) -> str:
    try:
        with db.get_conn() as conn:
            row = conn.execute("SELECT name FROM accounts WHERE biz=? ORDER BY id LIMIT 1", (biz,)).fetchone()
            return str(row["name"]) if row else ""
    except Exception:
        return ""


def _cap_to_latest(items: list[dict[str, Any]], max_articles: int) -> tuple[list[dict[str, Any]], bool]:
    """Keep at most max_articles entries, preferring the newest (items are sorted by publish_ts asc)."""
    limit = max(1, int(max_articles))
    if len(items) > limit:
        return items[-limit:], True
    return items, False


def collect_account_history(
    biz: str,
    *,
    since_ts: int = 0,
    until_ts: int = 0,
    max_pages: int = 20,
    max_articles: int = 100,
    download_images: bool = True,
    fetch_content: bool = True,
    fetch_videos: bool = True,
    delay_range: tuple[float, float] = (1.2, 2.4),
    progress: Callable[[dict[str, Any]], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Fetch the history list, then collect the full content of every article in range.

    Article pages are opened with the captured WeChat session (not as an anonymous
    visitor): anonymous requests are frequently sent to the "环境异常" verification
    page, while the session request also yields each article's appmsg_token so the
    engagement numbers can be refreshed afterwards without opening it in WeChat.
    """
    def emit(**kw: Any) -> None:
        if not progress:
            return
        try:
            progress(kw)
        except Exception:
            pass

    emit(stage="list", done=0, total=0, ok=0, failed=0, current="", message="正在翻页读取公众号历史文章列表…")
    info = fetch_account_history(biz, since_ts=since_ts, until_ts=until_ts, max_pages=max_pages)
    items, capped = _cap_to_latest(info["items"], max_articles)
    truncated = info["truncated"] or capped
    total_items = len(items)
    emit(stage="articles", done=0, total=total_items, ok=0, failed=0, current="",
         message=f"找到 {info['count']} 篇文章，开始逐篇抓取")
    results: list[dict[str, Any]] = []
    ok = 0
    stopped: str = ""
    cancelled = False
    client = wechat_metrics.WeChatMetricsClient()
    try:
        for i, entry in enumerate(items):
            if not stopped and not cancelled and should_stop and should_stop():
                cancelled = True
                stopped = "任务已取消"
            if stopped:
                results.append({"ok": False, "url": entry["url"], "title": entry["title"], "error": stopped,
                                "code": "cancelled" if cancelled else "skipped"})
                emit(stage="cancelled" if cancelled else "articles", done=i + 1, total=total_items, ok=ok,
                     failed=total_items - ok, current=entry["title"], message=stopped)
                continue
            try:
                detail = client.fetch_page_detail(entry["url"])
                creds = detail.get("creds") or {}
                final_url = normalize_url(detail.get("final_url") or entry["url"])
                parsed = parser.parse_article(
                    detail["html"], final_url, include_content=fetch_content, fetch_videos=fetch_videos,
                )
                parsed["source"] = "history"
                parsed["url"] = final_url
                parsed["url_hash"] = db.hash_url(final_url)
                aid = db.save_article(parsed)
                video_count = db.save_videos(aid, parsed.get("videos") or []) if fetch_videos else 0
                saved = 0
                if download_images:
                    try:
                        saved = fetcher.download_assets(aid, parsed.get("image_urls", []), parsed.get("cover_url", ""), cookie=client.cookie)
                    except Exception as exc:  # image download is best-effort
                        db.log("warn", f"历史文章图片下载部分失败 #{aid}: {exc}")
                # Bind this article's appmsg_token so 刷新互动数据 can work without re-opening it in WeChat.
                if creds.get("appmsg_token") and parsed.get("biz") and parsed.get("mid"):
                    session_store.merge_session({
                        "article_token": {
                            "key": session_store.article_key(parsed["biz"], parsed["mid"], parsed.get("idx") or "1"),
                            "token": creds["appmsg_token"],
                            "sn": parsed.get("sn", ""),
                            "captured_at": int(time.time()),
                        }
                    }, source="history", touch=False)
                db.update_article_creds(aid, creds)
                page_metrics = {
                    k: int(creds[k]) for k in ("read_count", "like_count", "wow_count", "share_count", "fav_count", "comment_count", "reward_count")
                    if creds.get(k)
                }
                if page_metrics:
                    db.save_metrics(aid, page_metrics, source="page", ts=int(time.time()))
                article = db.get_article(aid) or {}
                summary = {k: v for k, v in article.items() if k not in ("content_html", "content_text", "content_md")}
                summary["publish_time"] = format_ts(int(article.get("publish_ts") or 0))
                image_total = len(parsed.get("image_urls", [])) + (1 if parsed.get("cover_url") and parsed.get("cover_url") not in parsed.get("image_urls", []) else 0)
                summary["downloaded_images"] = saved
                summary["image_total"] = image_total
                summary["video_count"] = video_count
                summary["content_fetched"] = bool(fetch_content)
                summary["token_bound"] = bool(creds.get("appmsg_token"))
                ok += 1
                results.append({
                    "ok": True, "url": entry["url"], "title": summary.get("title") or entry["title"],
                    "article_id": aid, "publish_time": summary.get("publish_time", ""), "article": summary,
                })
                db.log("info", f"历史文章采集成功：{summary.get('title')} ({summary.get('account_name')})")
                emit(stage="articles", done=i + 1, total=total_items, ok=ok, failed=(i + 1) - ok,
                     current=summary.get("title") or entry["title"], message="")
            except CollectError as exc:
                results.append({"ok": False, "url": entry["url"], "title": entry["title"], "error": str(exc)})
                db.log("warn", f"历史文章采集失败：{entry['title']} -> {exc}")
                emit(stage="articles", done=i + 1, total=total_items, ok=ok, failed=(i + 1) - ok,
                     current=entry["title"], message=str(exc))
            except wechat_metrics.MetricsError as exc:
                results.append({"ok": False, "url": entry["url"], "title": entry["title"], "error": str(exc), "code": exc.code})
                db.log("warn", f"历史文章采集失败（{exc.code}）：{entry['title']} -> {str(exc)[:200]}")
                if exc.code in ("blocked", "session_expired", "rate_limited"):
                    stopped = f"已停止后续请求（{exc.code}）：{exc}"
                emit(stage="articles", done=i + 1, total=total_items, ok=ok, failed=(i + 1) - ok,
                     current=entry["title"], message=str(exc)[:160])
            except Exception as exc:  # pragma: no cover - defensive
                results.append({"ok": False, "url": entry["url"], "title": entry["title"], "error": f"内部错误: {exc.__class__.__name__}: {exc}"})
                db.log("error", f"历史文章采集异常：{entry['title']} -> {exc}")
                emit(stage="articles", done=i + 1, total=total_items, ok=ok, failed=(i + 1) - ok,
                     current=entry["title"], message=f"内部错误: {exc.__class__.__name__}")
            if i < total_items - 1 and not stopped:
                time.sleep(random.uniform(*delay_range))
    finally:
        client.close()
    emit(stage="cancelled" if cancelled else "done", done=total_items, total=total_items, ok=ok,
         failed=total_items - ok, current="", message=stopped or "采集完成")
    return {
        "biz": biz,
        "account_name": info.get("account_name", ""),
        "listed": info["count"],
        "total": total_items,
        "ok": ok,
        "failed": total_items - ok,
        "truncated": truncated,
        "pages": info["pages"],
        "scanned": info["scanned"],
        "cancelled": cancelled,
        "results": results,
    }
