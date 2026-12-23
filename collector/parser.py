"""Fetch and parse public WeChat Official Account article pages."""
from __future__ import annotations

import html as html_lib
import re
import time
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
from markdownify import markdownify as md

ALLOWED_HOSTS = {"mp.weixin.qq.com"}


class CollectError(Exception):
    """A user-facing collection failure (blocked page, bad URL, network error)."""


def extract_urls(text: str) -> list[str]:
    """Extract candidate links from arbitrary pasted text."""
    found = re.findall(r"https?://[^\s<>\"'）)】\]，。；、！？]+", text or "")
    out: list[str] = []
    for u in found:
        u = html_lib.unescape(u).rstrip(".,;，。；")
        if u not in out:
            out.append(u)
    return out


def normalize_url(url: str) -> str:
    url = html_lib.unescape((url or "").strip())
    if not url:
        raise CollectError("链接为空")
    if url.startswith("//"):
        url = "https:" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise CollectError("只支持 http/https 链接")
    if parsed.netloc.lower() not in ALLOWED_HOSTS:
        raise CollectError("只支持 mp.weixin.qq.com 的公众号文章或合集链接")
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path.startswith("/s/"):
        return urlunparse(("https", "mp.weixin.qq.com", path.rstrip("/"), "", "", ""))
    if path == "/s":
        qs = parse_qs(parsed.query)
        keep = {k: qs[k][0] for k in ("__biz", "mid", "idx", "sn") if qs.get(k)}
        if not keep:
            return urlunparse(("https", "mp.weixin.qq.com", path, "", parsed.query, ""))
        query = "&".join(f"{k}={v}" for k, v in keep.items())
        return urlunparse(("https", "mp.weixin.qq.com", path, "", query, ""))
    if path.startswith("/mp/appmsgalbum"):
        return urlunparse(("https", "mp.weixin.qq.com", path, "", parsed.query, ""))
    raise CollectError("无法识别的链接类型（仅支持 /s 文章与 /mp/appmsgalbum 合集）")


def is_album_url(url: str) -> bool:
    return urlparse(url).path.startswith("/mp/appmsgalbum")


def _meta(soup: BeautifulSoup, *, prop: str | None = None, name: str | None = None) -> str:
    if prop:
        tag = soup.find("meta", attrs={"property": prop})
    else:
        tag = soup.find("meta", attrs={"name": name})
    return (tag.get("content") or "").strip() if tag else ""


def _js_var(html: str, name: str) -> str:
    patterns = [
        rf'var\s+{re.escape(name)}\s*=\s*["\']([^"\']*)["\']',
        rf'var\s+{re.escape(name)}\s*=\s*htmlDecode\(\s*["\']([^"\']*)["\']\s*\)',
        rf'window\.{re.escape(name)}\s*=\s*["\']([^"\']*)["\']',
        rf'window\[["\']{re.escape(name)}["\']\]\s*=\s*["\']([^"\']*)["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            return html_lib.unescape(m.group(1)).strip()
    return ""


def extract_page_credentials(html: str) -> dict[str, Any]:
    """Extract per-article credentials embedded in an article page.

    When the request carries a valid WeChat login session the page template fills
    ``window.appmsg_token``; otherwise it stays empty and metrics cannot be fetched.
    """
    raw = html or ""
    mid = _js_var(raw, "mid") or _js_var(raw, "appmsgid")
    idx = _js_var(raw, "idx") or "1"
    bar = _page_bar(raw)
    # Current WeChat UI (verified against a real 2026-12 page): the footer
    # "赞" count comes from old_like_* and "推荐/在看" comes from like_*.
    # getappmsgext keeps the same order in old_like_num / like_num.
    like_count = bar.get("old_like_count")
    if like_count is None:
        like_count = _first_int(raw, ["old_like_num"])
    wow_count = bar.get("like_count")
    if wow_count is None:
        wow_count = _first_int(raw, ["like_num"])
    read_count = bar.get("read_num") or bar.get("read_num_new") or _first_int(raw, ["read_num", "read_num_new"])
    return {
        "biz": _js_var(raw, "biz"),
        "mid": mid,
        "idx": idx,
        "sn": _js_var(raw, "sn"),
        "comment_id": _js_var(raw, "comment_id") or _js_var(raw, "mp_comment_id"),
        "appmsg_token": _js_var(raw, "appmsg_token"),
        "pass_ticket": _js_var(raw, "pass_ticket"),
        "key": _js_var(raw, "key"),
        "uin": _js_var(raw, "uin"),
        "wxtoken": _js_var(raw, "wxtoken"),
        "msg_daily_idx": _js_var(raw, "msg_daily_idx") or "1",
        "comment_enabled": _first_int(raw, ["comment_enabled"]),
        "is_original": 1 if re.search(r'var\s+is_original\s*=\s*["\']?1', raw) else 0,
        "read_count": read_count,
        "like_count": like_count,
        "wow_count": wow_count,
        "share_count": bar.get("share_count", 0),
        "fav_count": bar.get("collect_count", 0),
        "comment_count": bar.get("comment_count") or _first_int(raw, ["comment_count"]),
        "reward_count": _first_int(raw, ["reward_total_count"]),
    }


def parse_publish_time(value: str) -> int:
    value = (value or "").strip()
    if not value:
        return 0
    if value.isdigit():
        ts = int(value)
        return ts // 1000 if ts > 10_000_000_000 else ts
    m = re.search(r"(\d{4})[-年/.](\d{1,2})[-月/.](\d{1,2})日?\s*(?:(\d{1,2}):(\d{2}))?", value)
    if m:
        from datetime import datetime

        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm = int(m.group(4) or 0), int(m.group(5) or 0)
        try:
            return int(datetime(y, mo, d, hh, mm).timestamp())
        except ValueError:
            return 0
    return 0


def detect_block(html: str) -> str | None:
    """Return a friendly reason when the page is not a normal article page."""
    text = re.sub(r"<[^>]+>", " ", html or "")
    markers = [
        ("环境异常", "微信返回了「环境异常」验证页，需要人工验证；本工具不会绕过验证，请稍后重试或先在浏览器正常打开确认。"),
        ("完成验证后即可继续访问", "微信要求完成人工验证；本工具不会绕过验证。"),
        ("请在微信客户端打开链接", "该链接要求在微信客户端内打开；本工具只采集公开可访问的页面。"),
        ("该内容已被发布者删除", "文章已被发布者删除。"),
        ("此内容因违规无法查看", "文章因违规无法查看。"),
        ("该公众号已迁移", "公众号已迁移，链接不可用。"),
        ("参数错误", "链接参数错误或已失效。"),
        ("访问过于频繁", "访问过于频繁，请降低采集频率后重试。"),
    ]
    for marker, reason in markers:
        if marker in text:
            return reason
    if 'id="js_verify"' in (html or "") or "secitptpage/verify" in (html or ""):
        return "微信返回了验证页面；本工具不会绕过验证。"
    return None


def clean_content(content: BeautifulSoup, base_url: str) -> tuple[str, str, list[str]]:
    """Clean the article body and return (html, text, image urls)."""
    for tag in content.select("script, style, noscript, link, mp-common-profile, mp-style-type, mp-common-mpaudio"):
        tag.decompose()
    image_urls: list[str] = []
    for img in content.find_all("img"):
        src = img.get("data-src") or img.get("data-original") or img.get("src") or ""
        src = html_lib.unescape(src).strip()
        if src.startswith("//"):
            src = "https:" + src
        elif src and not src.startswith(("http://", "https://")):
            src = urljoin(base_url, src)
        if src.startswith(("http://", "https://")):
            img["src"] = src
            if src not in image_urls:
                image_urls.append(src)
        for attr in list(img.attrs):
            if attr not in ("src", "alt", "width", "height"):
                del img[attr]
    for tag in content.find_all(True):
        if tag.name == "img":
            continue
        for attr in list(tag.attrs):
            if attr.startswith("on") or attr == "id" or attr.startswith("data-"):
                del tag[attr]
    # Keep basic structure attributes only.
    allowed = {"href", "src", "alt", "colspan", "rowspan", "style"}
    for tag in content.find_all(True):
        for attr in list(tag.attrs):
            if attr not in allowed and tag.name != "img":
                del tag[attr]
    inner = content.decode_contents().strip()
    text = content.get_text("\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return inner, text, image_urls


def html_to_markdown(content_html: str) -> str:
    try:
        out = md(
            content_html,
            heading_style="ATX",
            bullets="-",
            strip=["script", "style", "noscript"],
            escape_asterisks=False,
            escape_underscores=False,
        )
    except Exception:
        out = re.sub(r"<[^>]+>", "", content_html)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _first_int(html: str, names: list[str]) -> int:
    for name in names:
        m = re.search(rf'var\s+{re.escape(name)}\s*=\s*["\']?(\d+)', html, re.I)
        if m:
            return int(m.group(1))
    return 0


def _page_bar(html: str) -> dict[str, int]:
    """Parse the footer numbers in ``window.appmsg_bar_data`` (new article pages).

    The block looks like ``like_count: '0' * 1, old_like_count: '1' * 1, ...``.
    Older pages without this block fall back to ``var read_num`` style fields.
    """
    marker = html.find("window.appmsg_bar_data")
    if marker < 0:
        return {}
    seg = html[marker: marker + 4000]
    out: dict[str, int] = {}
    for name in ("read_num", "read_num_new", "like_count", "old_like_count", "share_count", "collect_count", "comment_count"):
        m = re.search(rf"\b{name}\s*:\s*['\"]?(\d+)", seg)
        if m:
            out[name] = int(m.group(1))
    return out


def extract_videos(html: str, base_url: str = "") -> list[dict[str, str]]:
    """Extract video embeds from an article page (WeChat video iframes / mpvideo / video tags).

    WeChat does not expose a plain downloadable mp4 for most article videos; we record
    each video's id (vid), player link and cover so it can be opened later.
    """
    raw = html or ""
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def normalize(value: str) -> str:
        value = html_lib.unescape((value or "").strip())
        if value.startswith("//"):
            value = "https:" + value
        elif value.startswith("/") and base_url:
            value = urljoin(base_url, value)
        return value

    def add(vid: str, url: str, cover: str) -> None:
        vid = (vid or "").strip()
        url = normalize(url)
        cover = normalize(cover)
        if not vid and url and base_url:
            url = urljoin(base_url, url)
        if not (vid or url):
            return
        key = vid or url
        if key in seen:
            return
        seen.add(key)
        out.append({"vid": vid, "url": url, "cover_url": cover})

    tag_re = re.compile(r"<(?P<tag>iframe|video|mpvideo|mp-common-videosnap|mp-common-video)\b(?P<attrs>[^>]*)>", re.I)
    attr_re = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
    for m in tag_re.finditer(raw):
        tag = m.group("tag").lower()
        attrs = {k.lower(): (v1 if v1 is not None else v2) for k, v1, v2 in attr_re.findall(m.group("attrs"))}
        src = (
            attrs.get("data-src") or attrs.get("data-url") or attrs.get("data-video-url")
            or attrs.get("src") or ""
        )
        vid = attrs.get("data-mpvid") or attrs.get("data-vid") or attrs.get("vid") or ""
        if not vid and src:
            try:
                vid = (parse_qs(urlparse(src).query).get("vid") or [""])[0]
                if not vid and "/video/" in src:
                    vid = src.rstrip("/").split("/")[-1].split("?")[0]
            except Exception:
                vid = ""
        cover = attrs.get("data-cover") or attrs.get("data-poster") or attrs.get("poster") or ""
        looks_video = (
            tag in ("video", "mpvideo", "mp-common-videosnap", "mp-common-video")
            or bool(attrs.get("data-mpvid"))
            or any(x in src.lower() for x in ("videoplayer", "mpvideo", "video", ".mp4", "wxv_"))
        )
        if looks_video or vid:
            add(vid, src, cover)

    # Bare mp4 links in JS payloads (best-effort).
    for m in re.finditer(r'https?://[^"\'\s<>]+?\.mp4(?:\?[^"\'\s<>]*)?', raw):
        add("", m.group(0), "")
    return out


def parse_article(html: str, url: str, *, include_content: bool = True, fetch_videos: bool = True) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    raw = html

    title = _meta(soup, prop="og:title") or ""
    if not title:
        node = soup.select_one("#activity-name")
        title = node.get_text(" ", strip=True) if node else ""
    if not title:
        title = _js_var(raw, "msg_title")
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)

    account = ""
    node = soup.select_one("#js_name")
    if node:
        account = node.get_text(" ", strip=True)
    if not account:
        account = _js_var(raw, "nickname")
    if not account:
        node = soup.select_one(".rich_media_meta_nickname a, .wx_follow_nickname")
        account = node.get_text(" ", strip=True) if node else ""
    if not account:
        account = _meta(soup, prop="og:article:author")

    author = ""
    node = soup.select_one("#js_author_name")
    if node:
        author = node.get_text(" ", strip=True)
    if not author:
        author = _meta(soup, name="author")
    if not author:
        author = _js_var(raw, "author")

    videos = extract_videos(raw, url) if fetch_videos else []

    content_node = soup.select_one("#js_content") or soup.select_one("div.rich_media_content")
    if not content_node:
        raise CollectError("未找到文章正文容器（页面可能不是图文文章或内容受限）")
    if include_content:
        content_html, content_text, image_urls = clean_content(content_node, url)
        if len(content_text) < 20:
            raise CollectError("正文内容过短，可能未完整加载或文章受限")
        content_md = html_to_markdown(content_html)
    else:
        # Metadata-only mode: skip body storage (and images inside it).
        content_html, content_text, content_md, image_urls = "", "", "", []

    publish_ts = 0
    node = soup.select_one("#publish_time")
    if node:
        publish_ts = parse_publish_time(node.get_text(" ", strip=True))
    if not publish_ts:
        publish_ts = parse_publish_time(_js_var(raw, "ct") or _js_var(raw, "createTime"))
    if not publish_ts:
        publish_ts = parse_publish_time(_meta(soup, prop="article:published_time"))

    cover = _meta(soup, prop="og:image") or _js_var(raw, "msg_cdn_url")
    if cover.startswith("//"):
        cover = "https:" + cover

    digest = _meta(soup, name="description") or _meta(soup, prop="og:description") or _js_var(raw, "msg_desc")

    biz = (parse_qs(urlparse(url).query).get("__biz") or [""])[0] or _js_var(raw, "biz")
    is_original = 1 if ("原创" in _meta(soup, name="description") and "copyright" in raw) else 0
    if re.search(r'id=["\']copyright_logo["\']|class=["\'][^"\']*original_primary_nickname', raw):
        is_original = 1
    creds = extract_page_credentials(raw)
    query = parse_qs(urlparse(url).query)

    return {
        "title": title.strip(),
        "account_name": account.strip() or "未知公众号",
        "biz": biz.strip(),
        "mid": creds["mid"] or (query.get("mid") or [""])[0],
        "idx": creds["idx"] or (query.get("idx") or ["1"])[0],
        "sn": creds["sn"] or (query.get("sn") or [""])[0],
        "comment_id": creds["comment_id"],
        "author": author.strip(),
        "digest": digest.strip(),
        "publish_ts": publish_ts,
        "cover_url": cover.strip(),
        "content_html": content_html,
        "content_text": content_text,
        "content_md": content_md,
        "image_urls": image_urls,
        "videos": videos,
        "read_count": creds["read_count"],
        "like_count": creds["like_count"],
        "wow_count": creds["wow_count"],
        "share_count": creds["share_count"],
        "fav_count": creds["fav_count"],
        "comment_count": creds["comment_count"],
        "reward_count": creds["reward_count"],
        "url": url,
    }


def parse_album(html: str, base_url: str) -> list[str]:
    """Extract article links from an album page HTML."""
    candidates: list[str] = []
    text = html.replace("\\/", "/").replace("&amp;", "&")
    for m in re.finditer(r'(?:https?:)?//mp\.weixin\.qq\.com/s[^"\'\s<>\\]+', text):
        u = m.group(0)
        if u.startswith("//"):
            u = "https:" + u
        candidates.append(u)
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "mp.weixin.qq.com/s" in href:
            candidates.append(href)
    out: list[str] = []
    for u in candidates:
        try:
            nu = normalize_url(html_lib.unescape(u))
        except CollectError:
            continue
        if is_album_url(nu):
            continue
        if nu not in out:
            out.append(nu)
    return out


def format_ts(ts: int) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
