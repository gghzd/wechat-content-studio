"""FastAPI application for the local WeChat article collector."""
from __future__ import annotations

import hmac
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from collector import account_history, analytics, db, exporter, remote_sync, session as session_store, tasks, wechat_metrics
from collector.account_history import HistoryError
from collector.analytics import AIError
from collector.config import (
    APP_NAME, APP_VERSION, AUTHOR, AUTHOR_HANDLE, AUTHOR_NAME, AUTHOR_NAME_EN,
    BASE_DIR, EXPORT_DIR, MEDIA_DIR, ensure_dirs,
)
from collector.fetcher import collect_many, resolve_album
from collector.parser import CollectError, extract_urls, format_ts
from collector.wechat_api import WeChatAPIError, sync_published, sync_stats
from collector.wechat_metrics import MetricsError

ensure_dirs()
db.init_db()

app = FastAPI(title=APP_NAME, version=APP_VERSION)
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR)), name="media")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


class CollectRequest(BaseModel):
    urls: str | list[str] | None = None
    cookie: str | None = None
    fetch_content: bool = True
    download_images: bool = True
    fetch_videos: bool = True
    expand_albums: bool = True
    max_articles: int = Field(default=100, ge=1, le=300)


class ResolveRequest(BaseModel):
    url: str
    cookie: str | None = None


class OfficialSyncRequest(BaseModel):
    appid: str
    secret: str
    account_name: str = "我的公众号"
    download_images: bool = False
    max_articles: int = Field(default=500, ge=1, le=1000)


class OfficialStatsRequest(BaseModel):
    appid: str
    secret: str
    account_name: str = "我的公众号"
    days: int = Field(default=7, ge=1, le=7)


class ExportRequest(BaseModel):
    ids: list[int]
    formats: list[str] = Field(default_factory=lambda: ["md", "html"])
    excel: bool = False
    zip: bool = False


class DeleteRequest(BaseModel):
    ids: list[int]


class CaptureImportRequest(BaseModel):
    curl: str


class RemoteConfigRequest(BaseModel):
    url: str = ""
    token: str = ""
    clear: bool = False


class CapturePushRequest(BaseModel):
    session: dict[str, Any]


class RefreshMetricsRequest(BaseModel):
    ids: list[int] | None = None
    all: bool = False
    account: str = ""
    limit: int = Field(default=50, ge=1, le=300)
    include_comments: bool = True
    async_mode: bool = False


class HistoryRequest(BaseModel):
    source: str = ""            # 公众号 __biz，或该号任意一篇文章的链接
    since_date: str = ""        # YYYY-MM-DD（含）
    until_date: str = ""        # YYYY-MM-DD（含）
    max_pages: int = Field(default=20, ge=1, le=100)
    max_articles: int = Field(default=100, ge=1, le=300)
    fetch_content: bool = True
    download_images: bool = True
    fetch_videos: bool = True


class AccountUpdateRequest(BaseModel):
    name: str | None = None
    category: str | None = None
    tags: list[str] | str | None = None


class AIConfigRequest(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    clear_key: bool = False


class AIResearchRequest(BaseModel):
    days: int = Field(default=0, ge=0, le=3650)
    account: str = ""
    limit: int = Field(default=15, ge=1, le=40)
    extra: str = ""


def _asset_version() -> str:
    """mtime of the newest static asset: used as ?v= to defeat stale browser caches."""
    latest = 0
    for name in ("app.js", "style.css"):
        try:
            latest = max(latest, int((BASE_DIR / "static" / name).stat().st_mtime))
        except OSError:
            pass
    return str(latest)


@app.get("/")
def index():
    html = (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")
    v = _asset_version()
    html = html.replace('href="/static/style.css"', f'href="/static/style.css?v={v}"')
    html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={v}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


def _add_display_fields(item: dict[str, Any]) -> dict[str, Any]:
    item["publish_time"] = format_ts(int(item.get("publish_ts") or 0))
    item["fetched_time"] = format_ts(int(item.get("fetched_at") or 0))
    return item


@app.get("/api/stats")
def api_stats(days: int = Query(default=30, ge=7, le=365)):
    overview = db.overview_stats()
    accounts = db.list_accounts()[:8]
    for a in accounts:
        a["latest_time"] = format_ts(int(a.get("latest_ts") or 0))
    recent = db.list_articles(limit=8)["items"]
    for r in recent:
        _add_display_fields(r)
    insights = analytics.overview_insights(days=days)
    return {
        "overview": overview,
        "daily": db.daily_stats(days=days),
        "insights": insights,
        "days": days,
        "top_accounts": accounts,
        "recent_articles": recent,
        "app": {
            "name": APP_NAME, "version": APP_VERSION,
            "author": AUTHOR, "author_name": AUTHOR_NAME,
            "author_handle": AUTHOR_HANDLE, "author_name_en": AUTHOR_NAME_EN,
        },
    }


@app.get("/api/accounts")
def api_accounts():
    rows = db.list_accounts()
    for r in rows:
        r["latest_time"] = format_ts(int(r.get("latest_ts") or 0))
    return {"items": rows}


@app.patch("/api/accounts/{account_id}")
def api_account_update(account_id: int, req: AccountUpdateRequest):
    if req.name is None and req.category is None and req.tags is None:
        raise HTTPException(status_code=400, detail="没有要修改的内容（name / category / tags 至少传一个）")
    try:
        acc = db.update_account(account_id, req.name, category=req.category, tags=req.tags)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    changes: list[str] = []
    if req.name is not None:
        changes.append(f"重命名为「{acc['name']}」")
    if req.category is not None:
        changes.append("分类「" + (acc.get("category") or "未分类") + "」")
    if req.tags is not None:
        changes.append("标签 " + ("、".join(acc.get("tags") or []) or "（无）"))
    db.log("info", f"公众号 #{account_id}：" + "，".join(changes))
    return {"account": acc}


@app.delete("/api/accounts/{account_id}")
def api_account_delete(account_id: int):
    ids = db.account_article_ids(account_id)
    result = db.delete_account(account_id)
    if not result["deleted_accounts"]:
        raise HTTPException(status_code=404, detail="公众号不存在")
    for aid in ids:
        folder = MEDIA_DIR / str(aid)
        if folder.exists() and folder.resolve().parent == MEDIA_DIR.resolve():
            shutil.rmtree(folder, ignore_errors=True)
    db.log("info", f"删除公众号 #{account_id} 及其 {result['deleted_articles']} 篇文章")
    return result


@app.get("/api/articles")
def api_articles(
    q: str = "",
    account: str = "",
    category: str = "",
    tag: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    min_read: int | None = Query(default=None, ge=0),
    max_read: int | None = Query(default=None, ge=0),
    min_like: int | None = Query(default=None, ge=0),
    min_wow: int | None = Query(default=None, ge=0),
    min_share: int | None = Query(default=None, ge=0),
    min_fav: int | None = Query(default=None, ge=0),
    min_comment: int | None = Query(default=None, ge=0),
    sort: str = "",
    order: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    res = db.list_articles(
        q=q, account=account, category=category, tag=tag, date_from=date_from, date_to=date_to,
        min_read=min_read, max_read=max_read, min_like=min_like, min_wow=min_wow,
        min_share=min_share, min_fav=min_fav, min_comment=min_comment,
        sort=sort, order=order, limit=limit, offset=offset, include_ids=True,
    )
    for it in res["items"]:
        _add_display_fields(it)
    return res


@app.get("/api/articles/{article_id}")
def api_article_detail(article_id: int):
    art = db.get_article(article_id)
    if not art:
        raise HTTPException(status_code=404, detail="文章不存在")
    assets = db.get_article_assets(article_id)
    videos = db.get_videos(article_id)
    content_text = art.get("content_text", "")
    return {
        "id": art["id"],
        "title": art["title"],
        "account_name": art["account_name"],
        "author": art["author"],
        "digest": art["digest"],
        "url": art["url"],
        "publish_time": format_ts(int(art.get("publish_ts") or 0)),
        "publish_ts": art.get("publish_ts"),
        "fetched_at": art.get("fetched_at", 0),
        "fetched_time": format_ts(int(art.get("fetched_at") or 0)),
        "read_count": art.get("read_count", 0),
        "like_count": art.get("like_count", 0),
        "wow_count": art.get("wow_count", 0),
        "share_count": art.get("share_count", 0),
        "comment_count": art.get("comment_count", 0),
        "fav_count": art.get("fav_count", 0),
        "reward_count": art.get("reward_count", 0),
        "is_original": art.get("is_original", 0),
        "source": art.get("source", "url"),
        "content_md": art.get("content_md", ""),
        "content_text": content_text,
        "has_content": bool(content_text or art.get("content_html")),
        "char_count": len(content_text or ""),
        "preview_html": exporter.preview_html(art),
        "image_count": len(assets),
        "local_images": [f"/media/{article_id}/{a['local_name']}" for a in assets if (MEDIA_DIR / str(article_id) / a["local_name"]).exists()],
        "videos": videos,
        "video_count": len(videos),
        "metrics_updated_at": art.get("metrics_updated_at", 0),
        "metrics_updated_time": format_ts(int(art.get("metrics_updated_at") or 0)),
        "metrics_source": art.get("metrics_source", ""),
        "comments_updated_at": art.get("comments_updated_at", 0),
        "comments": db.get_comments(article_id),
        "metrics_history": db.get_metrics_history(article_id, limit=20),
    }


@app.post("/api/collect")
def api_collect(req: CollectRequest):
    raw = req.urls
    if isinstance(raw, list):
        urls = [u.strip() for u in raw if u and u.strip()]
        # Allow a single list item containing multiple links/newlines.
        if len(urls) == 1 and "\n" in urls[0]:
            urls = extract_urls(urls[0])
    else:
        urls = extract_urls(raw or "")
    if not urls:
        raise HTTPException(status_code=400, detail="没有识别到有效链接，请粘贴 mp.weixin.qq.com 的文章或合集链接")
    if len(urls) > 200:
        raise HTTPException(status_code=400, detail="单次最多提交 200 个链接")

    cookie = req.cookie
    options = {
        "download_images": req.download_images, "fetch_content": req.fetch_content,
        "fetch_videos": req.fetch_videos, "expand_albums": req.expand_albums,
        "max_articles": req.max_articles,
    }

    def runner(task: dict[str, Any]):
        tid = task["id"]

        def on_progress(ev: dict[str, Any]) -> None:
            tasks.report(
                tid, done=ev.get("done"), total=ev.get("total"), ok=ev.get("ok"), failed=ev.get("failed"),
                stage=ev.get("stage"), current=ev.get("current"), message=ev.get("message") or None,
            )

        results = collect_many(
            urls, cookie=cookie, progress=on_progress,
            should_stop=lambda: tasks.is_cancelled(tid), **options,
        )
        ok = sum(1 for r in results if r.get("ok") and r.get("article"))
        failed = sum(1 for r in results if not r.get("ok"))
        albums = sum(1 for r in results if r.get("album"))
        cancelled = tasks.is_cancelled(tid)
        if not cancelled:
            tasks.report(tid, ok=ok, failed=failed, message=f"完成：成功 {ok} 篇，失败 {failed} 项，合集 {albums} 个")
        return {"ok": ok, "failed": failed, "albums": albums, "cancelled": cancelled, "results": results}

    task = tasks.submit(
        "collect", f"链接采集 · {len(urls)} 个链接", runner,
        total=len(urls), message="准备采集链接", meta={"links": len(urls)},
    )
    db.log("info", f"创建链接采集任务：{len(urls)} 个链接")
    return {"task_id": task["id"], "task": tasks.snapshot(task["id"], include_result=False)}


@app.post("/api/collect/resolve")
def api_resolve_album(req: ResolveRequest):
    try:
        return resolve_album(req.url, req.cookie)
    except CollectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"合集解析失败: {exc}") from exc


@app.post("/api/official/sync")
def api_official_sync(req: OfficialSyncRequest):
    try:
        result = sync_published(
            req.appid,
            req.secret,
            req.account_name,
            download_images=req.download_images,
            max_articles=req.max_articles,
        )
        return result
    except WeChatAPIError as exc:
        db.log("warn", f"官方接口同步失败: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.log("error", f"官方接口同步异常: {exc}")
        raise HTTPException(status_code=500, detail=f"同步失败: {exc}") from exc


@app.post("/api/official/stats")
def api_official_stats(req: OfficialStatsRequest):
    try:
        return sync_stats(req.appid, req.secret, req.account_name, req.days)
    except WeChatAPIError as exc:
        db.log("warn", f"官方接口互动数据同步失败: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.log("error", f"官方接口互动数据同步异常: {exc}")
        raise HTTPException(status_code=500, detail=f"同步失败: {exc}") from exc


@app.post("/api/export")
def api_export(req: ExportRequest):
    ids = [int(i) for i in req.ids]
    if not ids:
        raise HTTPException(status_code=400, detail="请先选择要导出的文章")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="单次最多导出 500 篇")
    formats = [f for f in req.formats if f in ("md", "html", "txt", "json")]
    if not formats and not req.excel:
        raise HTTPException(status_code=400, detail="请至少选择一种导出格式")
    result = exporter.export_batch(ids, formats, excel=req.excel)
    if not result["zip"]:
        raise HTTPException(status_code=500, detail="导出失败，没有生成文件")
    zip_path = result["zip"]
    if not req.zip and len(result["files"]) == 1:
        download_path = result["files"][0]["path"]
    else:
        download_path = zip_path
        if not req.zip and len(result["files"]) > 1 and not Path(zip_path).suffix == ".zip":
            download_path = exporter.make_zip([f["path"] for f in result["files"] if f.get("path")])
    result["download_url"] = "/api/download?path=" + _quote(download_path)
    result["zip_path"] = zip_path
    return result


def _quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


@app.get("/api/download")
def api_download(path: str):
    target = Path(path).resolve()
    root = EXPORT_DIR.resolve()
    if not (target == root or root in target.parents) or not target.exists() or not target.is_file():
        raise HTTPException(status_code=403, detail="只允许下载导出目录内的文件")
    return FileResponse(str(target), filename=target.name)


@app.delete("/api/articles")
def api_delete_articles(req: DeleteRequest):
    ids = [int(i) for i in req.ids]
    if not ids:
        return {"deleted": 0}
    deleted = db.delete_articles(ids)
    for aid in ids:
        folder = MEDIA_DIR / str(aid)
        if folder.exists() and folder.resolve().parent == MEDIA_DIR.resolve():
            shutil.rmtree(folder, ignore_errors=True)
    db.log("info", f"删除文章 {deleted} 篇")
    return {"deleted": deleted}


@app.get("/api/logs")
def api_logs(limit: int = Query(default=30, ge=1, le=200)):
    rows = db.recent_logs(limit)
    for r in rows:
        r["time"] = format_ts(int(r.get("ts") or 0))
    return {"items": rows}


PROXY_PORT = 8899


def _venv_tool(name: str) -> str:
    """Path of an executable inside the project virtualenv (Windows: Scripts/*.exe)."""
    scripts = BASE_DIR / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    exe = scripts / (name + (".exe" if os.name == "nt" else ""))
    return str(exe)


def _capture_help() -> dict[str, Any]:
    project = str(BASE_DIR)
    mitmdump = _venv_tool("mitmdump")
    is_windows = os.name == "nt"
    start_cmd = (
        f'cd /d "{project}" && capture.bat {PROXY_PORT}'
        if is_windows else f"cd {project} && ./capture.sh {PROXY_PORT}"
    )
    if is_windows:
        proxy_on_cmd = (
            "# 设置 → 网络和 Internet → 代理 → 手动设置代理：地址 127.0.0.1，端口 %d\n"
            "$k='HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings'\n"
            "Set-ItemProperty $k ProxyEnable 1\n"
            "Set-ItemProperty $k ProxyServer '127.0.0.1:%d'"
        ) % (PROXY_PORT, PROXY_PORT)
        proxy_off_cmd = (
            "# 设置 → 网络和 Internet → 代理 → 关闭「使用代理服务器」\n"
            "Set-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' ProxyEnable 0"
        )
    else:
        proxy_on_cmd = (
            f'networksetup -setwebproxy "Wi-Fi" 127.0.0.1 {PROXY_PORT}\n'
            f'networksetup -setsecurewebproxy "Wi-Fi" 127.0.0.1 {PROXY_PORT}'
        )
        proxy_off_cmd = (
            'networksetup -setwebproxystate "Wi-Fi" off\n'
            'networksetup -setsecurewebproxystate "Wi-Fi" off'
        )
    return {
        "port": PROXY_PORT,
        "platform": "windows" if is_windows else "unix",
        "start_command": start_cmd,
        "proxy_on_cmd": proxy_on_cmd,
        "proxy_off_cmd": proxy_off_cmd,
        "mitmdump_command": f'"{mitmdump}" -q --listen-host 127.0.0.1 --listen-port {PROXY_PORT} -s "{project}/collector/capture_proxy.py"',
        "cert_url": "http://mitm.it",
        "proxy_host": "127.0.0.1",
        "network_service_hint": "macOS 可用 networksetup -listallnetworkservices 查看当前网络服务名（常见为 Wi-Fi）；Windows 在「设置 → 网络和 Internet → 代理 → 手动设置代理」中填写 127.0.0.1:8899；Linux 在系统网络设置中填写 HTTP/HTTPS 代理",
    }


@app.get("/api/capture/status")
def api_capture_status():
    return {"session": session_store.status(), "proxy": _capture_help()}


@app.post("/api/capture/import")
def api_capture_import(req: CaptureImportRequest):
    text = (req.curl or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="请粘贴从抓包工具复制的 cURL 或原始请求内容")
    try:
        res = wechat_metrics.import_curl(text)
    except MetricsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.log("info", f"导入微信会话（来源：{res.get('path')}，捕获字段 {len(res['captured']['cookies'])} 个 Cookie / {len(res['captured']['params'])} 个参数）")
    return res


@app.post("/api/capture/clear")
def api_capture_clear():
    session_store.clear_session()
    db.log("info", "已清除本地微信会话")
    return {"session": session_store.status(), "proxy": _capture_help()}


@app.post("/api/capture/push")
def api_capture_push(req: CapturePushRequest, request: Request):
    """Receive a session pushed by a local capture helper (remote/NAS mode).

    Protected by the shared ``WX_SYNC_TOKEN`` env var on the server, not by the
    local UI login (there is none). Disabled when the env var is unset so a
    public deployment never accepts anonymous session writes.
    """
    expected = (os.environ.get("WX_SYNC_TOKEN") or "").strip()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="远程同步未启用：请在服务端设置环境变量 WX_SYNC_TOKEN（与本地填写的同步口令一致）",
        )
    got = (request.headers.get("x-sync-token") or "").strip()
    if not got or not hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="同步口令不正确")
    err = remote_sync.validate_session_payload(req.session)
    if err:
        raise HTTPException(status_code=400, detail=err)
    merged = session_store.merge_session(req.session, source="remote-sync")
    status = session_store.status()
    who = status.get("key_account") or status.get("key_biz") or "未识别公众号"
    client_ip = request.client.host if request.client else ""
    db.log("info", f"远程同步：收到本地抓包推送的微信会话（key 属于「{who}」）{('来自 ' + client_ip) if client_ip else ''}")
    return {
        "ok": True,
        "updated_time": status.get("updated_time", ""),
        "key_biz": merged.get("key_biz", ""),
        "key_account": status.get("key_account", ""),
    }


@app.get("/api/remote/config")
def api_remote_config_get():
    return remote_sync.public_config()


@app.post("/api/remote/config")
def api_remote_config_save(req: RemoteConfigRequest):
    try:
        cfg = remote_sync.save_config(req.url, req.token, clear=req.clear)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.log("info", "远程同步配置已" + ("清除" if req.clear or not cfg["url"] else "保存"))
    return cfg


@app.post("/api/remote/sync")
def api_remote_sync():
    res = remote_sync.push_session(force=True)
    if res.get("ok"):
        db.log("info", f"远程同步（手动）：{res.get('detail')}")
    elif not res.get("skipped"):
        db.log("warn", f"远程同步（手动）失败：{res.get('detail')}")
    return res


@app.post("/api/metrics/refresh")
def api_metrics_refresh(req: RefreshMetricsRequest):
    if req.ids:
        ids = [int(i) for i in req.ids][:300]
    elif req.all:
        ids = db.list_article_ids(limit=req.limit, account=req.account or "")
    else:
        raise HTTPException(status_code=400, detail="请指定要刷新的文章（ids 或 all=true）")
    if not ids:
        raise HTTPException(status_code=400, detail="本地库里还没有文章，请先采集文章")
    if not req.async_mode:
        # Backwards-compatible synchronous path (also used by API tests).
        try:
            res = wechat_metrics.refresh_articles(ids, include_comments=req.include_comments)
        except MetricsError as exc:
            db.log("warn", f"刷新互动数据失败: {exc}")
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        db.log("info", f"刷新互动数据：成功 {res['ok']} / 共 {res['total']} 篇")
        return res

    def runner(task: dict[str, Any]):
        tid = task["id"]

        def on_progress(ev: dict[str, Any]) -> None:
            tasks.report(
                tid, done=ev.get("done"), total=ev.get("total"), ok=ev.get("ok"), failed=ev.get("failed"),
                stage=ev.get("stage"), current=ev.get("current"), message=ev.get("message") or None,
            )

        res = wechat_metrics.refresh_articles(
            ids, include_comments=req.include_comments, progress=on_progress,
            should_stop=lambda: tasks.is_cancelled(tid),
        )
        tasks.report(tid, ok=res.get("ok"), failed=res.get("failed"), message=f"刷新完成：成功 {res.get('ok')} / 共 {res.get('total')} 篇")
        db.log("info", f"刷新互动数据：成功 {res['ok']} / 共 {res['total']} 篇")
        return res

    task = tasks.submit(
        "metrics", f"刷新互动数据 · {len(ids)} 篇", runner, total=len(ids),
        message="准备刷新互动数据", meta={"articles": len(ids)},
    )
    return {"task_id": task["id"], "task": tasks.snapshot(task["id"], include_result=False)}


@app.get("/api/tasks")
def api_tasks(active: int = 0, limit: int = Query(default=20, ge=1, le=100)):
    items = tasks.list_tasks(active_only=bool(active), limit=limit)
    return {"items": items, "active": len(tasks.list_tasks(active_only=True, limit=100))}


@app.get("/api/tasks/{task_id}")
def api_task_detail(task_id: str):
    snap = tasks.snapshot(task_id)
    if not snap:
        raise HTTPException(status_code=404, detail="任务不存在（服务重启后历史任务会被清空）")
    return snap


@app.post("/api/tasks/{task_id}/cancel")
def api_task_cancel(task_id: str):
    snap = tasks.cancel(task_id)
    if not snap:
        raise HTTPException(status_code=404, detail="任务不存在")
    db.log("info", f"请求取消任务：{snap['title']}")
    return tasks.snapshot(task_id, include_result=False)


def _date_bounds(since_date: str, until_date: str) -> tuple[int, int]:
    from datetime import datetime

    def parse(value: str, *, end: bool = False) -> int:
        text = (value or "").strip()
        if not text:
            return 0
        try:
            dt = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"日期格式应为 YYYY-MM-DD：{text}") from exc
        if end:
            dt = dt.replace(hour=23, minute=59, second=59)
        return int(dt.timestamp())

    start, stop = parse(since_date), parse(until_date, end=True)
    if start and stop and start > stop:
        raise HTTPException(status_code=400, detail="起始日期不能晚于结束日期")
    return start, stop


@app.post("/api/history/preview")
def api_history_preview(req: HistoryRequest):
    since_ts, until_ts = _date_bounds(req.since_date, req.until_date)
    try:
        biz = account_history.resolve_biz(req.source)
        res = account_history.fetch_account_history(
            biz, since_ts=since_ts, until_ts=until_ts, max_pages=req.max_pages,
        )
    except HistoryError as exc:
        db.log("warn", f"读取公众号历史文章列表失败: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for it in res["items"]:
        it["publish_time"] = format_ts(it.get("publish_ts") or 0)
    return res


@app.post("/api/history/collect")
def api_history_collect(req: HistoryRequest):
    since_ts, until_ts = _date_bounds(req.since_date, req.until_date)
    source = (req.source or "").strip()
    if not source:
        raise HTTPException(status_code=400, detail="请填写公众号 __biz 或该号任意一篇文章的链接")
    opts = {
        "since_ts": since_ts, "until_ts": until_ts, "max_pages": req.max_pages,
        "max_articles": req.max_articles, "download_images": req.download_images,
        "fetch_content": req.fetch_content, "fetch_videos": req.fetch_videos,
    }

    def runner(task: dict[str, Any]):
        tid = task["id"]

        def on_progress(ev: dict[str, Any]) -> None:
            tasks.report(
                tid, done=ev.get("done"), total=ev.get("total"), ok=ev.get("ok"), failed=ev.get("failed"),
                stage=ev.get("stage"), current=ev.get("current"), message=ev.get("message") or None,
            )

        try:
            biz = account_history.resolve_biz(source)
        except HistoryError as exc:
            db.log("warn", f"公众号历史文章抓取失败: {exc}")
            raise
        res = account_history.collect_account_history(
            biz, progress=on_progress, should_stop=lambda: tasks.is_cancelled(tid), **opts,
        )
        if not res.get("cancelled"):
            db.log("info", f"公众号历史文章抓取：成功 {res['ok']} / 共 {res['total']} 篇")
            tasks.report(tid, ok=res["ok"], failed=res["failed"],
                         message=f"完成：成功 {res['ok']} / 共 {res['total']} 篇")
        return res

    label = "公众号历史采集 · " + (source[:34] + ("…" if len(source) > 34 else ""))
    task = tasks.submit("history", label, runner, total=0, message="准备读取公众号历史文章列表",
                        meta={"since_date": req.since_date, "until_date": req.until_date})
    db.log("info", f"创建历史文章采集任务：{source[:80]}")
    return {"task_id": task["id"], "task": tasks.snapshot(task["id"], include_result=False)}


@app.get("/api/analytics/hot")
def api_analytics_hot(
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    min_read: int = Query(default=0, ge=0),
    min_ratio: float = Query(default=0.0, ge=0.0),
    min_multiple: float = Query(default=0.0, ge=0.0),
    sort: str = "multiple",
    limit: int = Query(default=50, ge=1, le=200),
):
    return analytics.hot_report(
        days=days, account=account, min_read=min_read, min_ratio=min_ratio,
        min_multiple=min_multiple, sort=sort, limit=limit,
    )


@app.get("/api/analytics/quadrant")
def api_analytics_quadrant(
    x: str = "read",
    y: str = "share_rate",
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    min_read: int = Query(default=0, ge=0),
    limit: int = Query(default=300, ge=1, le=500),
):
    return analytics.quadrant_report(x=x, y=y, days=days, account=account, min_read=min_read, limit=limit)


@app.get("/api/analytics/small")
def api_analytics_small(
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    max_avg_read: int = Query(default=5000, ge=0),
    min_multiple: float = Query(default=2.0, ge=0.0),
    min_read: int = Query(default=100, ge=0),
    min_share_rate: float = Query(default=0.0, ge=0.0),
    min_account_articles: int = Query(default=2, ge=1, le=100),
    dedupe: bool = True,
    limit: int = Query(default=50, ge=1, le=200),
):
    return analytics.small_report(
        days=days, account=account, max_avg_read=max_avg_read, min_multiple=min_multiple,
        min_read=min_read, min_share_rate=min_share_rate, min_account_articles=min_account_articles,
        dedupe=dedupe, limit=limit,
    )


@app.get("/api/analytics/growth")
def api_analytics_growth(
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    limit: int = Query(default=30, ge=1, le=100),
):
    return analytics.growth_report(days=days, account=account, limit=limit)


@app.get("/api/analytics/share")
def api_analytics_share(
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    min_read: int = Query(default=100, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
):
    return analytics.share_report(days=days, account=account, min_read=min_read, limit=limit)


@app.get("/api/analytics/topics")
def api_analytics_topics(
    days: int = Query(default=0, ge=0, le=3650),
    account: str = "",
    limit: int = Query(default=15, ge=1, le=40),
    min_count: int = Query(default=2, ge=1, le=20),
):
    return analytics.topics_report(days=days, account=account, limit=limit, min_count=min_count)


@app.get("/api/accounts/{account_id}/profile")
def api_account_profile(account_id: int):
    res = analytics.account_profile(account_id)
    if not res:
        raise HTTPException(status_code=404, detail="公众号不存在")
    return res


@app.get("/api/articles/{article_id}/insight")
def api_article_insight(article_id: int):
    res = analytics.article_insight(article_id)
    if not res:
        raise HTTPException(status_code=404, detail="文章不存在")
    return res


@app.get("/api/ai/config")
def api_ai_config():
    cfg = analytics.get_ai_config()
    return {"base_url": cfg["base_url"], "model": cfg["model"], "has_key": cfg["has_key"], "key_hint": cfg["key_hint"]}


@app.post("/api/ai/config")
def api_ai_config_save(req: AIConfigRequest):
    cfg = analytics.save_ai_config(base_url=req.base_url, model=req.model, api_key=req.api_key, clear_key=req.clear_key)
    db.log("info", "更新大模型接口配置" + ("（已清除 Key）" if req.clear_key else ""))
    return cfg


@app.post("/api/analytics/topics/ai")
def api_analytics_topics_ai(req: AIResearchRequest):
    try:
        res = analytics.ai_topic_research(days=req.days, account=req.account, limit=req.limit, extra=req.extra)
    except AIError as exc:
        db.log("warn", f"AI 选题研究失败: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.log("info", f"AI 选题研究完成（{res.get('model')}）")
    return res


@app.get("/api/mcp-info")
def api_mcp_info():
    python = sys.executable
    script = str(BASE_DIR / "mcp_server.py")
    config = {
        "mcpServers": {
            "wechat-article-collector": {
                "command": python,
                "args": [script],
            }
        }
    }
    return {
        "config": config,
        "tools": ["collector_status", "accounts_list", "articles_search", "article_content", "article_comments", "stats_daily"],
        "db_path": str(db.DB_PATH),
        "export_dir": str(EXPORT_DIR),
    }


@app.exception_handler(Exception)
def unhandled_exception(request, exc):  # pragma: no cover
    return JSONResponse(status_code=500, content={"detail": f"服务器内部错误: {exc}"})
