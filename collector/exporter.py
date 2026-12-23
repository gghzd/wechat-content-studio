"""Export stored articles to Markdown / HTML / TXT / JSON / Excel."""
from __future__ import annotations

import html as html_lib
import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

from . import db
from .config import EXPORT_DIR, MEDIA_DIR, ensure_dirs
from .parser import format_ts

ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(name: str, max_len: int = 60) -> str:
    name = ILLEGAL.sub("_", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:max_len] or "untitled").strip()


def _article_base(article: dict[str, Any]) -> str:
    date = ""
    if article.get("publish_ts"):
        date = time.strftime("%Y-%m-%d", time.localtime(int(article["publish_ts"])))
    title = safe_name(article.get("title") or "untitled")
    return f"{date}_{title}" if date else title


def _asset_map(article_id: int) -> dict[str, str]:
    return {a["original_url"]: a["local_name"] for a in db.get_article_assets(article_id)}


def _rewrite_text(text: str, mapping: dict[str, str], prefix: str) -> str:
    for original, local in mapping.items():
        for variant in {original, html_lib.escape(original), html_lib.escape(original, quote=True)}:
            if variant in text:
                text = text.replace(variant, f"{prefix}{local}")
    return text


def preview_html(article: dict[str, Any]) -> str:
    """Return article body HTML with image URLs pointing to the local /media route."""
    assets = db.get_article_assets(int(article["id"]))
    mapping = {a["original_url"]: a["local_name"] for a in assets}
    content = _rewrite_text(article.get("content_html") or "", mapping, f"/media/{article['id']}/")
    return content


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title} - {account}</title>
<style>
  body {{ margin: 0; background: #f5f5f2; color: #222; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif; }}
  .page {{ max-width: 760px; margin: 32px auto; background: #fff; padding: 40px 44px 56px; border-radius: 12px; }}
  h1 {{ font-size: 26px; line-height: 1.4; margin: 0 0 14px; }}
  .meta {{ color: #6b6b6b; font-size: 14px; line-height: 1.9; margin-bottom: 24px; padding-bottom: 18px; border-bottom: 1px solid #e6e6e6; }}
  .meta a {{ color: #2563eb; text-decoration: none; }}
  .content {{ font-size: 16px; line-height: 1.9; word-break: break-word; }}
  .content img {{ max-width: 100%; height: auto; display: block; margin: 16px auto; border-radius: 4px; }}
  .content p {{ margin: 14px 0; }}
  .content h1, .content h2, .content h3 {{ line-height: 1.5; margin-top: 26px; }}
  .content blockquote {{ margin: 16px 0; padding: 8px 14px; border-left: 3px solid #d0d0d0; color: #555; background: #fafafa; }}
  .content pre {{ overflow-x: auto; background: #f6f8fa; padding: 12px; border-radius: 6px; }}
  .content table {{ border-collapse: collapse; width: 100%; }}
  .content td, .content th {{ border: 1px solid #e0e0e0; padding: 6px 8px; }}
  .footer {{ margin-top: 36px; color: #999; font-size: 12px; border-top: 1px solid #eee; padding-top: 14px; }}
  @media (max-width: 640px) {{ .page {{ margin: 0; border-radius: 0; padding: 24px 18px 40px; }} }}
</style>
</head>
<body>
<article class="page">
<h1>{title}</h1>
<div class="meta">
  <div>公众号：{account}{author}</div>
  <div>发布时间：{publish_time}{metrics}</div>
  <div>原文链接：<a href="{url}" target="_blank" rel="noopener">{url}</a></div>
</div>
<div class="content">{content}</div>
<div class="footer">由 WeChat Article Collector 本地导出 · 仅用于个人备份与学习</div>
</article>
</body>
</html>
"""


def export_article(article_id: int, fmt: str, out_root: Path | None = None) -> dict[str, Any]:
    fmt = (fmt or "md").lower()
    if fmt not in ("md", "html", "txt", "json"):
        raise ValueError("不支持的导出格式")
    article = db.get_article(article_id)
    if not article:
        raise ValueError("文章不存在")
    ensure_dirs()
    root = out_root or EXPORT_DIR
    assets = db.get_article_assets(article_id)
    account_dir = root / safe_name(article.get("account_name") or "未知公众号", 40)
    account_dir.mkdir(parents=True, exist_ok=True)
    base = _article_base(article)
    mapping = {a["original_url"]: a["local_name"] for a in assets}
    files_dir_name = f"{base}_files"
    files_dir = account_dir / files_dir_name
    copied = 0
    if fmt in ("md", "html") and mapping:
        files_dir.mkdir(parents=True, exist_ok=True)
        for a in assets:
            src = MEDIA_DIR / str(article_id) / a["local_name"]
            if src.exists():
                dst = files_dir / a["local_name"]
                if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                    shutil.copy2(src, dst)
                copied += 1

    if fmt == "md":
        content_md = _rewrite_text(article.get("content_md") or "", mapping, f"{files_dir_name}/")
        header = [
            "---",
            f"title: {json.dumps(article['title'], ensure_ascii=False)}",
            f"account: {json.dumps(article.get('account_name', ''), ensure_ascii=False)}",
            f"author: {json.dumps(article.get('author', ''), ensure_ascii=False)}",
            f"publish_time: {format_ts(int(article.get('publish_ts') or 0))}",
            f"url: {article.get('url', '')}",
            f"read: {article.get('read_count', 0)}",
            f"like: {article.get('like_count', 0)}",
            f"wow: {article.get('wow_count', 0)}",
            f"comment: {article.get('comment_count', 0)}",
            f"source: {article.get('source', '')}",
            "---",
            "",
            f"# {article['title']}",
            "",
            content_md,
            "",
        ]
        path = account_dir / f"{base}.md"
        path.write_text("\n".join(header), encoding="utf-8")
    elif fmt == "html":
        content = _rewrite_text(article.get("content_html") or "", mapping, f"{files_dir_name}/")
        author = f" · 作者：{article['author']}" if article.get("author") else ""
        metrics = ""
        if article.get("read_count") or article.get("like_count") or article.get("wow_count"):
            metrics = (
                f" · 阅读 {article.get('read_count', 0)} / 点赞 {article.get('like_count', 0)}"
                f" / 推荐 {article.get('wow_count', 0)} / 评论 {article.get('comment_count', 0)}"
            )
        page = HTML_TEMPLATE.format(
            title=html_lib.escape(article["title"]),
            account=html_lib.escape(article.get("account_name") or ""),
            author=html_lib.escape(author),
            publish_time=html_lib.escape(format_ts(int(article.get("publish_ts") or 0)) or "未知"),
            metrics=html_lib.escape(metrics),
            url=html_lib.escape(article.get("url") or ""),
            content=content,
        )
        path = account_dir / f"{base}.html"
        path.write_text(page, encoding="utf-8")
    elif fmt == "txt":
        text = [
            article["title"],
            f"公众号：{article.get('account_name', '')}",
            f"作者：{article.get('author', '')}" if article.get("author") else "",
            f"发布时间：{format_ts(int(article.get('publish_ts') or 0)) or '未知'}",
            (
                f"阅读：{article.get('read_count', 0)}  点赞：{article.get('like_count', 0)}  "
                f"推荐：{article.get('wow_count', 0)}  评论：{article.get('comment_count', 0)}"
            ),
            f"原文链接：{article.get('url', '')}",
            "-" * 40,
            article.get("content_text") or "",
        ]
        path = account_dir / f"{base}.txt"
        path.write_text("\n".join(line for line in text if line != ""), encoding="utf-8")
    else:
        payload = {
            "id": article["id"],
            "title": article["title"],
            "account": article.get("account_name"),
            "author": article.get("author"),
            "digest": article.get("digest"),
            "publish_time": format_ts(int(article.get("publish_ts") or 0)),
            "publish_ts": article.get("publish_ts"),
            "url": article.get("url"),
            "read_count": article.get("read_count", 0),
            "like_count": article.get("like_count", 0),
            "wow_count": article.get("wow_count", 0),
            "share_count": article.get("share_count", 0),
            "comment_count": article.get("comment_count", 0),
            "fav_count": article.get("fav_count", 0),
            "reward_count": article.get("reward_count", 0),
            "metrics_updated_time": format_ts(int(article.get("metrics_updated_at") or 0)),
            "metrics_source": article.get("metrics_source") or "",
            "source": article.get("source"),
            "content_html": article.get("content_html"),
            "content_markdown": article.get("content_md"),
            "content_text": article.get("content_text"),
            "comments": db.get_comments(int(article["id"])),
            "metrics_history": db.get_metrics_history(int(article["id"]), limit=60),
        }
        path = account_dir / f"{base}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    db.record_export(article_id, fmt, str(path))
    return {"article_id": article_id, "format": fmt, "path": str(path), "copied_assets": copied}


def export_excel(article_ids: list[int], out_root: Path | None = None) -> dict[str, Any]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ensure_dirs()
    root = out_root or EXPORT_DIR
    root.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "文章数据"
    headers = ["公众号", "标题", "作者", "发布时间", "阅读", "赞", "推荐", "分享", "收藏", "评论数", "赞赏", "摘要", "原文链接", "来源", "正文纯文本"]
    ws.append(headers)
    fill = PatternFill("solid", fgColor="1F3A2E")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{1}"
    count = 0
    for aid in article_ids:
        art = db.get_article(int(aid))
        if not art:
            continue
        ws.append([
            art.get("account_name") or "",
            art.get("title") or "",
            art.get("author") or "",
            format_ts(int(art.get("publish_ts") or 0)),
            int(art.get("read_count") or 0),
            int(art.get("like_count") or 0),
            int(art.get("wow_count") or 0),
            int(art.get("share_count") or 0),
            int(art.get("fav_count") or 0),
            int(art.get("comment_count") or 0),
            int(art.get("reward_count") or 0),
            (art.get("digest") or "")[:200],
            art.get("url") or "",
            art.get("source") or "",
            art.get("content_text") or "",
        ])
        count += 1
    widths = [18, 40, 14, 18, 9, 9, 9, 9, 9, 9, 9, 36, 46, 12, 80]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=cell.column in (2, 12, 13, 15))

    # Second sheet: captured comments (only created when there is at least one).
    comment_rows = []
    for aid in article_ids:
        art = db.get_article(int(aid))
        if not art:
            continue
        for c in db.get_comments(int(aid)):
            replies = " | ".join(
                f"{r.get('nick_name', '')}：{r.get('content', '')}" for r in (c.get("replies") or [])
            )
            comment_rows.append([
                art.get("account_name") or "",
                art.get("title") or "",
                c.get("nick_name") or "",
                c.get("content") or "",
                int(c.get("like_num") or 0),
                format_ts(int(c.get("create_time") or 0)),
                "是" if c.get("is_top") else "",
                replies,
            ])
    if comment_rows:
        ws2 = wb.create_sheet("评论")
        headers2 = ["公众号", "文章标题", "评论人", "评论内容", "点赞", "评论时间", "置顶", "回复"]
        ws2.append(headers2)
        for cell in ws2[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws2.freeze_panes = "A2"
        for row in comment_rows:
            ws2.append(row)
        for i, w in enumerate([18, 36, 16, 60, 8, 18, 6, 60], start=1):
            ws2.column_dimensions[get_column_letter(i)].width = w
        for row in ws2.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=cell.column in (2, 4, 8))
    path = root / f"公众号文章数据_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
    wb.save(path)
    return {"format": "excel", "path": str(path), "count": count}


def make_zip(paths: list[str], out_root: Path | None = None) -> str:
    root = (out_root or EXPORT_DIR).resolve()
    ensure_dirs()
    zip_path = root / f"export_{time.strftime('%Y%m%d_%H%M%S')}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            path = Path(p).resolve()
            if not path.exists():
                continue
            if root in path.parents or path == root:
                zf.write(path, path.relative_to(root))
            else:
                zf.write(path, path.name)
    return str(zip_path)


def export_batch(article_ids: list[int], formats: list[str], excel: bool = False) -> dict[str, Any]:
    """Export multiple articles. Returns list of files, plus zip path when >1 file."""
    files: list[dict[str, Any]] = []
    for aid in article_ids:
        for fmt in formats:
            try:
                files.append(export_article(int(aid), fmt))
            except Exception as exc:
                files.append({"article_id": int(aid), "format": fmt, "error": str(exc)})
    paths = [f["path"] for f in files if f.get("path")]
    if excel:
        xl = export_excel(article_ids)
        files.append({"format": "excel", "path": xl["path"], "count": xl["count"]})
        paths.append(xl["path"])
    zip_path = make_zip(paths) if len(paths) > 1 else (paths[0] if paths else "")
    return {"files": files, "zip": zip_path, "count": len([f for f in files if f.get("path")])}
