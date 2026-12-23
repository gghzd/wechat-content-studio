"""Official WeChat Official Account API sync (for accounts you own/authorize)."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import db
from .fetcher import download_assets
from .parser import clean_content, html_to_markdown

API_BASE = "https://api.weixin.qq.com"


class WeChatAPIError(Exception):
    pass


def _friendly_error(data: dict[str, Any], prefix: str = "") -> str:
    code = data.get("errcode")
    msg = str(data.get("errmsg") or "").strip()
    hints = {
        40164: "当前出口 IP 不在公众号后台 IP 白名单中，请到「设置与开发 → 基本配置 → IP 白名单」添加后重试",
        40013: "AppID 无效，请检查是否填写正确",
        40125: "AppSecret 无效，请检查是否重置过密钥",
        48001: "该接口未授权，仅认证公众号可用相关能力",
        45009: "接口调用次数已达当日上限",
        40001: "access_token 无效，请重新获取",
        42001: "access_token 已过期，请重试",
        -1: "微信系统繁忙，请稍后重试",
    }
    hint = hints.get(code)
    base = f"微信接口返回错误 {code}: {msg}" if code else f"微信接口返回异常: {msg or data}"
    return f"{prefix}{base}" + (f"（{hint}）" if hint else "")


class WeChatOfficialClient:
    def __init__(self, appid: str, secret: str, timeout: float = 30.0):
        self.appid = (appid or "").strip()
        self.secret = (secret or "").strip()
        if not self.appid or not self.secret:
            raise WeChatAPIError("请填写公众号 AppID 与 AppSecret")
        self.client = httpx.Client(timeout=timeout, headers={"User-Agent": "wx-collector/0.1"})
        self._token: str | None = None

    def close(self) -> None:
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get_access_token(self) -> str:
        if self._token:
            return self._token
        try:
            resp = self.client.get(
                f"{API_BASE}/cgi-bin/token",
                params={"grant_type": "client_credential", "appid": self.appid, "secret": self.secret},
            )
            data = resp.json()
        except Exception as exc:
            raise WeChatAPIError(f"获取 access_token 失败: {exc}") from exc
        if "access_token" not in data:
            raise WeChatAPIError(_friendly_error(data, "获取 access_token 失败："))
        self._token = str(data["access_token"])
        return self._token

    def post(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self.get_access_token()
        try:
            resp = self.client.post(f"{API_BASE}{path}", params={"access_token": token}, json=payload or {})
            data = resp.json()
        except Exception as exc:
            raise WeChatAPIError(f"调用 {path} 失败: {exc}") from exc
        if data.get("errcode"):
            raise WeChatAPIError(_friendly_error(data, f"调用 {path} 失败："))
        return data


def _clean_api_content(content_html: str, url: str) -> tuple[str, str, str, list[str]]:
    soup = BeautifulSoup(content_html or "", "lxml")
    node = soup.body or soup
    inner, text, images = clean_content(node, url or "https://mp.weixin.qq.com/")
    return inner, text, html_to_markdown(inner), images


def sync_published(
    appid: str,
    secret: str,
    account_name: str = "我的公众号",
    *,
    download_images: bool = False,
    max_articles: int = 500,
) -> dict[str, Any]:
    """Pull published articles via freepublish/batchget (official API)."""
    account_name = (account_name or "我的公众号").strip() or "我的公众号"
    account_id = db.upsert_account(account_name, biz=f"appid:{appid.strip()}")
    created = 0
    fetched = 0
    errors: list[str] = []
    offset = 0
    count = 20
    with WeChatOfficialClient(appid, secret) as client:
        while fetched < max_articles:
            data = client.post(
                "/cgi-bin/freepublish/batchget",
                {"offset": offset, "count": count, "no_content": 0},
            )
            items = data.get("item") or []
            total = int(data.get("total_count") or 0)
            if not items:
                break
            for item in items:
                content = item.get("content") or {}
                news_list = content.get("news_item") or []
                publish_ts = int(content.get("update_time") or item.get("update_time") or 0)
                for news in news_list:
                    if fetched >= max_articles:
                        break
                    url = (news.get("url") or news.get("content_source_url") or "").strip()
                    title = (news.get("title") or "").strip()
                    if not url and not title:
                        continue
                    inner, text, md_text, images = _clean_api_content(news.get("content") or "", url)
                    cover = (news.get("thumb_url") or (images[0] if images else "") or "").strip()
                    article = {
                        "account_id": account_id,
                        "title": title,
                        "author": (news.get("author") or "").strip(),
                        "digest": (news.get("digest") or "").strip(),
                        "url": url or f"wechat-api://{item.get('article_id') or publish_ts}/{fetched}",
                        "url_hash": db.hash_url(url or f"wechat-api:{item.get('article_id')}:{title}:{publish_ts}"),
                        "publish_ts": publish_ts,
                        "cover_url": cover,
                        "content_html": inner,
                        "content_text": text,
                        "content_md": md_text,
                        "source": "official_api",
                    }
                    article_id = db.save_article(article)
                    if download_images and images:
                        try:
                            download_assets(article_id, images, cover)
                        except Exception as exc:
                            errors.append(f"{title}: 图片下载失败 {exc}")
                    created += 1
                    fetched += 1
            offset += len(items)
            if offset >= total:
                break
    db.log("info", f"官方接口同步完成：{account_name} 共 {created} 篇")
    return {"account": account_name, "total_count": total, "synced": created, "errors": errors[:20]}


def _extract_metrics(obj: dict[str, Any]) -> dict[str, int]:
    """Pick common metric fields from summary or the latest daily entry."""
    candidates = [obj]
    daily = obj.get("daily")
    if isinstance(daily, list) and daily:
        candidates.append(daily[-1])
    out: dict[str, int] = {}
    key_map = {
        "read_count": ("int_page_read_count", "read_num", "read_count"),
        "like_count": ("like_num", "old_like_num", "like_count"),
        "share_count": ("share_count",),
        "fav_count": ("add_to_fav_count",),
        "comment_count": ("comment_count",),
    }
    for target, keys in key_map.items():
        for cand in candidates:
            for k in keys:
                if isinstance(cand, dict) and cand.get(k) is not None:
                    try:
                        out[target] = int(cand[k])
                        break
                    except (TypeError, ValueError):
                        pass
            if target in out:
                break
    return out


def sync_stats(
    appid: str,
    secret: str,
    account_name: str = "我的公众号",
    days: int = 7,
) -> dict[str, Any]:
    """Pull article engagement metrics via datacube/getarticletotal (max 7 days)."""
    days = max(1, min(int(days), 7))
    end = datetime.now().date() - timedelta(days=1)
    begin = end - timedelta(days=days - 1)
    payload = {"begin_date": begin.strftime("%Y-%m-%d"), "end_date": end.strftime("%Y-%m-%d")}
    with WeChatOfficialClient(appid, secret) as client:
        data = client.post("/datacube/getarticletotal", payload)
    account_id = db.upsert_account(account_name or "我的公众号", biz=f"appid:{appid.strip()}")
    rows = data.get("list") or []
    matched = 0
    updated = 0
    samples: list[dict[str, Any]] = []
    for row in rows:
        title = str(row.get("title") or "").strip()
        metrics = _extract_metrics(row)
        if len(samples) < 5:
            samples.append({"title": title, "metrics": metrics, "keys": sorted(row.keys())})
        if not title or not metrics:
            continue
        matched += 1
        updated += db.update_metrics_by_title(account_id, title, metrics)
    db.log("info", f"官方接口互动数据同步：{payload['begin_date']}~{payload['end_date']} 文章 {matched}，更新 {updated}")
    return {
        "range": payload,
        "reported_articles": len(rows),
        "matched": matched,
        "updated": updated,
        "samples": samples,
    }
