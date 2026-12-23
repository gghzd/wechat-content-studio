"""Minimal stdio MCP server exposing the local article database."""
from __future__ import annotations

import json
import sys
import time
from typing import Any

from . import db
from .config import APP_NAME, APP_VERSION, DB_PATH, EXPORT_DIR
from .parser import format_ts

TOOLS = [
    {
        "name": "collector_status",
        "description": "查询本地公众号文章库状态：文章数、公众号数、已下载图片数、导出目录与最近采集日志。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "accounts_list",
        "description": "列出本机已采集的公众号：名称、文章数、最新发布时间、总阅读/点赞。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name_contains": {"type": "string", "description": "公众号名称子串"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
        },
    },
    {
        "name": "articles_search",
        "description": "按公众号、标题关键词、日期范围检索本地文章，返回标题、公众号、作者、发布时间、阅读/点赞等。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "公众号名称（精确）"},
                "keyword": {"type": "string", "description": "标题/正文关键词"},
                "date_from": {"type": "string", "description": "起始日期 yyyy-MM-dd"},
                "date_to": {"type": "string", "description": "结束日期 yyyy-MM-dd"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
    },
    {
        "name": "article_content",
        "description": "按文章 id 或标题片段取回一篇本地文章的正文（优先 Markdown）；标题命中多篇时返回候选列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "文章 id 或标题片段"},
                "account": {"type": "string", "description": "可选：公众号名称，用于缩小范围"},
            },
            "required": ["ref"],
        },
    },
    {
        "name": "article_comments",
        "description": "按文章 id 或标题片段返回本地已抓取的公众号评论（昵称、内容、点赞数、时间、回复）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "文章 id 或标题片段"},
                "account": {"type": "string", "description": "可选：公众号名称，用于缩小范围"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": ["ref"],
        },
    },
    {
        "name": "stats_daily",
        "description": "近 N 天每日发文数量与阅读量统计，可按公众号过滤。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": 365, "default": 14},
                "account": {"type": "string"},
            },
        },
    },
]


def _text(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}]}


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "collector_status":
        return _text({
            "app": APP_NAME,
            "version": APP_VERSION,
            "db_path": str(DB_PATH),
            "export_dir": str(EXPORT_DIR),
            "overview": db.overview_stats(),
            "recent_logs": db.recent_logs(10),
        })
    if name == "accounts_list":
        rows = db.list_accounts()
        needle = (args.get("name_contains") or "").lower()
        if needle:
            rows = [r for r in rows if needle in (r["name"] or "").lower()]
        rows = rows[: int(args.get("limit") or 50)]
        for r in rows:
            r["latest_time"] = format_ts(int(r.get("latest_ts") or 0))
        return _text(rows)
    if name == "articles_search":
        res = db.list_articles(
            q=args.get("keyword") or "",
            account=args.get("account") or "",
            date_from=args.get("date_from"),
            date_to=args.get("date_to"),
            limit=min(int(args.get("limit") or 20), 100),
            offset=int(args.get("offset") or 0),
        )
        for it in res["items"]:
            it["publish_time"] = format_ts(int(it.get("publish_ts") or 0))
            it.pop("publish_ts", None)
        return _text(res)
    if name == "article_content":
        ref = str(args.get("ref") or "").strip()
        if not ref:
            return {"content": [{"type": "text", "text": "ref 不能为空"}], "isError": True}
        if ref.isdigit():
            art = db.get_article(int(ref))
            if art:
                return _content_payload(art)
        res = db.list_articles(q=ref, account=args.get("account") or "", limit=10)
        if not res["items"]:
            return _text({"error": "not_found", "message": f"本地库中没有匹配「{ref}」的文章"})
        if len(res["items"]) > 1:
            return _text({
                "ambiguous": True,
                "candidates": [
                    {"id": it["id"], "title": it["title"], "account": it["account_name"], "publish_time": format_ts(int(it.get("publish_ts") or 0))}
                    for it in res["items"]
                ],
            })
        art = db.get_article(int(res["items"][0]["id"]))
        return _content_payload(art) if art else _text({"error": "not_found"})
    if name == "article_comments":
        ref = str(args.get("ref") or "").strip()
        if not ref:
            return {"content": [{"type": "text", "text": "ref 不能为空"}], "isError": True}
        art = None
        if ref.isdigit():
            art = db.get_article(int(ref))
        if art is None:
            res = db.list_articles(q=ref, account=args.get("account") or "", limit=10)
            if len(res["items"]) == 1:
                art = db.get_article(int(res["items"][0]["id"]))
            elif len(res["items"]) > 1:
                return _text({
                    "ambiguous": True,
                    "candidates": [
                        {"id": it["id"], "title": it["title"], "account": it["account_name"]}
                        for it in res["items"]
                    ],
                })
        if art is None:
            return _text({"error": "not_found", "message": f"本地库中没有匹配「{ref}」的文章"})
        limit = min(int(args.get("limit") or 50), 200)
        comments = db.get_comments(int(art["id"]))[:limit]
        for c in comments:
            c["create_time_text"] = format_ts(int(c.get("create_time") or 0))
        return _text({
            "article_id": art["id"],
            "title": art["title"],
            "account": art.get("account_name"),
            "comment_count": art.get("comment_count", 0),
            "comments_updated_time": format_ts(int(art.get("comments_updated_at") or 0)),
            "returned": len(comments),
            "comments": comments,
        })
    if name == "stats_daily":
        rows = db.daily_stats(days=int(args.get("days") or 14), account=args.get("account") or "")
        total = sum(r["count"] for r in rows)
        return _text({"days": len(rows), "total_articles": total, "rows": rows})
    return {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}


def _content_payload(art: dict[str, Any]) -> dict[str, Any]:
    body = art.get("content_md") or art.get("content_text") or ""
    truncated = len(body) > 20000
    body = body[:20000]
    header = (
        f"# {art['title']}\n\n"
        f"- 公众号：{art.get('account_name', '')}\n"
        f"- 作者：{art.get('author', '') or '未署名'}\n"
        f"- 发布时间：{format_ts(int(art.get('publish_ts') or 0)) or '未知'}\n"
        f"- 阅读/赞/推荐/评论：{art.get('read_count', 0)} / {art.get('like_count', 0)} / {art.get('wow_count', 0)} / {art.get('comment_count', 0)}\n"
        f"- 指标更新时间：{format_ts(int(art.get('metrics_updated_at') or 0)) or '未抓取'}\n"
        f"- 原文：{art.get('url', '')}\n\n---\n\n"
    )
    return {
        "content": [{"type": "text", "text": header + body + ("\n\n[内容已截断]" if truncated else "")}],
        "structuredContent": {
            "id": art["id"],
            "title": art["title"],
            "account": art.get("account_name"),
            "publish_time": format_ts(int(art.get("publish_ts") or 0)),
            "read_count": art.get("read_count", 0),
            "like_count": art.get("like_count", 0),
            "wow_count": art.get("wow_count", 0),
            "comment_count": art.get("comment_count", 0),
            "truncated": truncated,
        },
    }


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "wechat-article-collector", "version": APP_VERSION},
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        try:
            result = call_tool(name, args)
        except Exception as exc:
            result = {"content": [{"type": "text", "text": f"工具执行失败: {exc}"}], "isError": True}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if msg_id is not None:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> None:
    db.init_db()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        if isinstance(msg, list):
            responses = [r for r in (handle_message(m) for m in msg) if r is not None]
            if responses:
                sys.stdout.write(json.dumps(responses, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
