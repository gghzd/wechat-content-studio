"""Network fetching + image localization."""
from __future__ import annotations

import ipaddress
import mimetypes
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from . import db
from .config import MEDIA_DIR, ensure_dirs
from .parser import (
    CollectError,
    detect_block,
    format_ts,
    is_album_url,
    normalize_url,
    parse_album,
    parse_article,
)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGES_PER_ARTICLE = 120


def _client(cookie: str | None = None, timeout: float = 25.0) -> httpx.Client:
    headers = dict(BASE_HEADERS)
    if cookie:
        headers["Cookie"] = cookie.strip()
    return httpx.Client(headers=headers, follow_redirects=True, timeout=timeout)


def _assert_public_http_url(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise CollectError("不支持的资源地址")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise CollectError(f"域名解析失败: {p.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise CollectError("拒绝访问内网地址")


def fetch_html(url: str, cookie: str | None = None) -> tuple[str, str]:
    """Fetch a public WeChat page. Returns (final_url, html)."""
    normalized = normalize_url(url)
    _assert_public_http_url(normalized)
    try:
        with _client(cookie) as client:
            resp = client.get(normalized, headers={"Referer": "https://mp.weixin.qq.com/"})
    except httpx.TimeoutException as exc:
        raise CollectError("请求超时，请检查网络后重试") from exc
    except httpx.RequestError as exc:
        raise CollectError(f"网络请求失败: {exc.__class__.__name__}") from exc
    if resp.status_code >= 400:
        raise CollectError(f"页面返回 HTTP {resp.status_code}")
    final_url = str(resp.url)
    html = resp.text
    reason = detect_block(html)
    if reason:
        raise CollectError(reason)
    return final_url, html


def _ext_from_response(url: str, content_type: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct.startswith("image/"):
        ext = mimetypes.guess_extension(ct) or ".jpg"
        if ext == ".jpe":
            ext = ".jpg"
        return ext
    path_ext = Path(urlparse(url).path).suffix.lower()
    if path_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"):
        return ".jpg" if path_ext == ".jpeg" else path_ext
    return ".jpg"


def _download_one(client: httpx.Client, url: str) -> tuple[bytes, str]:
    _assert_public_http_url(url)
    resp = client.get(url, headers={"Referer": "https://mp.weixin.qq.com/"})
    if resp.status_code >= 400:
        raise CollectError(f"HTTP {resp.status_code}")
    ctype = resp.headers.get("content-type", "")
    if ctype and not ctype.lower().startswith(("image/", "application/octet-stream")):
        raise CollectError("返回内容不是图片")
    data = resp.content
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise CollectError("图片为空或超过 20MB 限制")
    return data, _ext_from_response(str(resp.url), ctype)


def download_assets(article_id: int, image_urls: list[str], cover_url: str = "", cookie: str | None = None) -> int:
    """Download article images and cover into data/media/<article_id>/."""
    ensure_dirs()
    urls = [u for u in image_urls if u]
    if cover_url and cover_url not in urls:
        urls.append(cover_url)
    urls = urls[:MAX_IMAGES_PER_ARTICLE]
    if not urls:
        return 0
    existing = {a["original_url"]: a for a in db.get_article_assets(article_id)}
    out_dir = MEDIA_DIR / str(article_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    downloaded = 0

    def work(client: httpx.Client, idx: int, url: str):
        if url in existing and (out_dir / existing[url]["local_name"]).exists():
            return None
        data, ext = _download_one(client, url)
        name = f"cover{ext}" if cover_url and url == cover_url and url not in image_urls else f"img_{idx:03d}{ext}"
        (out_dir / name).write_bytes(data)
        return url, name, len(data)

    try:
        with _client(cookie, timeout=30.0) as client:
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(work, client, i + 1, u) for i, u in enumerate(urls)]
                for fut in as_completed(futures):
                    try:
                        res = fut.result()
                    except Exception:
                        continue
                    if not res:
                        continue
                    url, name, size = res
                    db.save_asset(article_id, url, name, size)
                    downloaded += 1
                    if url == cover_url and name.startswith("cover"):
                        db_set_cover_file(article_id, name)
    except Exception:
        pass
    return downloaded


def db_set_cover_file(article_id: int, name: str) -> None:
    with db.get_conn() as conn:
        conn.execute("UPDATE articles SET cover_file=? WHERE id=?", (name, article_id))


def collect_article(
    url: str,
    *,
    cookie: str | None = None,
    download_images: bool = True,
    fetch_content: bool = True,
    fetch_videos: bool = True,
    source: str = "url",
) -> dict[str, Any]:
    """Collect one public article URL and persist it."""
    normalized = normalize_url(url)
    if is_album_url(normalized):
        raise CollectError("这是合集链接，请使用合集解析而不是单篇采集")
    final_url, html = fetch_html(normalized, cookie)
    try:
        parsed = parse_article(html, final_url, include_content=fetch_content, fetch_videos=fetch_videos)
    except CollectError:
        raise
    except Exception as exc:
        raise CollectError(f"解析文章失败: {exc}") from exc
    parsed["source"] = source
    parsed["url"] = final_url
    parsed["url_hash"] = db.hash_url(normalized)
    article_id = db.save_article(parsed)
    video_count = db.save_videos(article_id, parsed.get("videos") or []) if fetch_videos else 0
    saved = 0
    if download_images:
        saved = download_assets(article_id, parsed.get("image_urls", []), parsed.get("cover_url", ""), cookie)
    article = db.get_article(article_id)
    assert article is not None
    summary = {k: v for k, v in article.items() if k not in ("content_html", "content_text", "content_md")}
    summary["publish_time"] = format_ts(int(article.get("publish_ts") or 0))
    content_images = len(parsed.get("image_urls", []))
    cover_extra = 1 if parsed.get("cover_url") and parsed.get("cover_url") not in parsed.get("image_urls", []) else 0
    summary["downloaded_images"] = saved
    summary["image_total"] = content_images + cover_extra
    summary["video_count"] = video_count
    summary["content_fetched"] = bool(fetch_content)
    return summary


def resolve_album(url: str, cookie: str | None = None, limit: int = 100) -> dict[str, Any]:
    normalized = normalize_url(url)
    if not is_album_url(normalized):
        raise CollectError("不是合集链接")
    final_url, html = fetch_html(normalized, cookie)
    links = parse_album(html, final_url)
    if not links:
        raise CollectError("合集页面里没有解析到文章链接（可能需要在微信客户端打开，或合集为空）")
    return {"url": final_url, "count": len(links), "urls": links[:limit], "truncated": len(links) > limit}


def collect_many(
    urls: list[str],
    *,
    cookie: str | None = None,
    download_images: bool = True,
    fetch_content: bool = True,
    fetch_videos: bool = True,
    expand_albums: bool = True,
    max_articles: int = 100,
    progress: Callable[[dict[str, Any]], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """Collect a batch of links. Album links are expanded into article links.

    ``progress`` receives snapshots {stage, done, total, ok, failed, current, message}
    after each processed link; ``should_stop`` lets callers cancel cooperatively.
    """
    results: list[dict[str, Any]] = []
    queue: list[tuple[str, str]] = [(u, "url") for u in urls]
    processed = 0
    ok_count = 0
    failed_count = 0
    idx = 0

    def emit(stage: str = "collect", current: str = "", message: str = "") -> None:
        if not progress:
            return
        try:
            progress({
                "stage": stage, "done": idx, "total": len(queue), "ok": ok_count,
                "failed": failed_count, "current": current, "message": message,
            })
        except Exception:
            pass

    emit(stage="start", message="准备采集链接")
    while idx < len(queue):
        if should_stop and should_stop():
            for rest_url, _ in queue[idx:]:
                results.append({"url": rest_url, "ok": False, "error": "任务已取消", "code": "cancelled"})
                failed_count += 1
            emit(stage="cancelled", message="任务已取消")
            break
        url, source = queue[idx]
        idx += 1
        if processed >= max_articles:
            results.append({"url": url, "ok": False, "error": f"超过单次上限 {max_articles} 篇，已停止"})
            failed_count += 1
            emit(stage="collect", current=url, message="已达到单次篇数上限")
            break
        try:
            normalized = normalize_url(url)
            if is_album_url(normalized):
                if not expand_albums:
                    results.append({"url": url, "ok": False, "error": "未开启合集解析"})
                    failed_count += 1
                    emit(stage="collect", current=url)
                    continue
                album = resolve_album(normalized, cookie)
                added = 0
                for link in album["urls"]:
                    if processed + len(queue) - idx >= max_articles:
                        break
                    queue.append((link, "album"))
                    added += 1
                results.append({"url": url, "ok": True, "album": True, "resolved": added, "title": f"合集解析到 {album['count']} 篇"})
                ok_count += 1
                db.log("info", f"合集解析成功：{added} 篇 {normalized}")
                emit(stage="album", current=f"合集解析 +{added} 篇", message=f"合集解析到 {added} 篇文章")
                continue
            article = collect_article(
                normalized, cookie=cookie, download_images=download_images,
                fetch_content=fetch_content, fetch_videos=fetch_videos, source=source,
            )
            processed += 1
            ok_count += 1
            results.append({"url": url, "ok": True, "article": article})
            db.log("info", f"采集成功：{article['title']} ({article.get('account_name')})")
            emit(stage="collect", current=article.get("title") or url)
        except CollectError as exc:
            failed_count += 1
            results.append({"url": url, "ok": False, "error": str(exc)})
            db.log("warn", f"采集失败：{url} -> {exc}")
            emit(stage="collect", current=url, message=str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            failed_count += 1
            results.append({"url": url, "ok": False, "error": f"内部错误: {exc.__class__.__name__}: {exc}"})
            db.log("error", f"采集异常：{url} -> {exc}")
            emit(stage="collect", current=url, message=f"内部错误: {exc.__class__.__name__}")
        if idx < len(queue):
            time.sleep(0.4)
    emit(stage="done" if not (should_stop and should_stop()) else "cancelled")
    return results
