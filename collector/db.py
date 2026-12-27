"""SQLite persistence layer."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterable

from .config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    biz TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    digest TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    url_hash TEXT NOT NULL UNIQUE,
    publish_ts INTEGER NOT NULL DEFAULT 0,
    cover_url TEXT NOT NULL DEFAULT '',
    cover_file TEXT NOT NULL DEFAULT '',
    content_html TEXT NOT NULL DEFAULT '',
    content_text TEXT NOT NULL DEFAULT '',
    content_md TEXT NOT NULL DEFAULT '',
    read_count INTEGER NOT NULL DEFAULT 0,
    like_count INTEGER NOT NULL DEFAULT 0,
    share_count INTEGER NOT NULL DEFAULT 0,
    comment_count INTEGER NOT NULL DEFAULT 0,
    fav_count INTEGER NOT NULL DEFAULT 0,
    wow_count INTEGER NOT NULL DEFAULT 0,
    reward_count INTEGER NOT NULL DEFAULT 0,
    is_original INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'url',
    status TEXT NOT NULL DEFAULT 'ok',
    fetched_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    biz TEXT NOT NULL DEFAULT '',
    mid TEXT NOT NULL DEFAULT '',
    idx TEXT NOT NULL DEFAULT '',
    sn TEXT NOT NULL DEFAULT '',
    comment_id TEXT NOT NULL DEFAULT '',
    metrics_updated_at INTEGER NOT NULL DEFAULT 0,
    metrics_source TEXT NOT NULL DEFAULT '',
    comments_updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS article_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    ts INTEGER NOT NULL DEFAULT 0,
    read_count INTEGER NOT NULL DEFAULT 0,
    like_count INTEGER NOT NULL DEFAULT 0,
    wow_count INTEGER NOT NULL DEFAULT 0,
    share_count INTEGER NOT NULL DEFAULT 0,
    fav_count INTEGER NOT NULL DEFAULT 0,
    comment_count INTEGER NOT NULL DEFAULT 0,
    reward_count INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_metrics_article ON article_metrics(article_id, ts DESC);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    comment_id TEXT NOT NULL,
    nick_name TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    like_num INTEGER NOT NULL DEFAULT 0,
    create_time INTEGER NOT NULL DEFAULT 0,
    is_top INTEGER NOT NULL DEFAULT 0,
    replies_json TEXT NOT NULL DEFAULT '[]',
    raw_json TEXT NOT NULL DEFAULT '',
    fetched_at INTEGER NOT NULL DEFAULT 0,
    UNIQUE(article_id, comment_id)
);

CREATE INDEX IF NOT EXISTS idx_comments_article ON comments(article_id);

CREATE INDEX IF NOT EXISTS idx_articles_account ON articles(account_id);
CREATE INDEX IF NOT EXISTS idx_articles_publish ON articles(publish_ts DESC);
CREATE INDEX IF NOT EXISTS idx_articles_title ON articles(title);

CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    original_url TEXT NOT NULL,
    local_name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'image',
    size INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    UNIQUE(article_id, original_url)
);

CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    vid TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT '',
    local_name TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    UNIQUE(article_id, url)
);

CREATE INDEX IF NOT EXISTS idx_videos_article ON videos(article_id);

CREATE TABLE IF NOT EXISTS exports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER,
    format TEXT NOT NULL,
    file_path TEXT NOT NULL,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL DEFAULT 0,
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def now() -> int:
    return int(time.time())


def hash_url(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


@contextmanager
def get_conn():
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


ARTICLE_EXTRA_COLUMNS = {
    "wow_count": "INTEGER NOT NULL DEFAULT 0",
    "reward_count": "INTEGER NOT NULL DEFAULT 0",
    "biz": "TEXT NOT NULL DEFAULT ''",
    "mid": "TEXT NOT NULL DEFAULT ''",
    "idx": "TEXT NOT NULL DEFAULT ''",
    "sn": "TEXT NOT NULL DEFAULT ''",
    "comment_id": "TEXT NOT NULL DEFAULT ''",
    "metrics_updated_at": "INTEGER NOT NULL DEFAULT 0",
    "metrics_source": "TEXT NOT NULL DEFAULT ''",
    "comments_updated_at": "INTEGER NOT NULL DEFAULT 0",
}

ACCOUNT_EXTRA_COLUMNS = {
    "category": "TEXT NOT NULL DEFAULT ''",
    "tags": "TEXT NOT NULL DEFAULT ''",  # JSON array of strings, e.g. ["头部","日更"]
}


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first release to existing databases."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(articles)").fetchall()}
    for name, ddl in ARTICLE_EXTRA_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE articles ADD COLUMN {name} {ddl}")
    acc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
    for name, ddl in ACCOUNT_EXTRA_COLUMNS.items():
        if name not in acc_cols:
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {name} {ddl}")


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def log(level: str, message: str) -> None:
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO logs(ts, level, message) VALUES(?,?,?)",
                (now(), level, message[:2000]),
            )
    except Exception:
        pass


def get_config(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_config(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO config(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def upsert_account(name: str, biz: str = "") -> int:
    name = (name or "未知公众号").strip() or "未知公众号"
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM accounts WHERE name=?", (name,)).fetchone()
        if row:
            if biz:
                conn.execute("UPDATE accounts SET biz=? WHERE id=? AND biz=''", (biz, row["id"]))
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO accounts(name,biz,created_at) VALUES(?,?,?)", (name, biz, now())
        )
        return int(cur.lastrowid)


def find_account_by_biz(biz: str) -> int | None:
    if not biz:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM accounts WHERE biz=?", (biz,)).fetchone()
        return int(row["id"]) if row else None


def account_name_by_biz(biz: str) -> str:
    if not biz:
        return ""
    with get_conn() as conn:
        row = conn.execute("SELECT name FROM accounts WHERE biz=? LIMIT 1", (biz,)).fetchone()
        return str(row["name"]) if row else ""


def save_article(data: dict[str, Any]) -> int:
    """Insert or update by url_hash. Returns article id."""
    account_id = data.get("account_id")
    if not account_id:
        account_id = upsert_account(data.get("account_name", "未知公众号"), data.get("biz", ""))
    url = data.get("url", "")
    url_hash = data.get("url_hash") or hash_url(url)
    ts = now()
    fields = {
        "account_id": account_id,
        "title": data.get("title", "").strip(),
        "author": data.get("author", "").strip(),
        "digest": data.get("digest", "").strip(),
        "url": url,
        "url_hash": url_hash,
        "publish_ts": int(data.get("publish_ts") or 0),
        "cover_url": data.get("cover_url", ""),
        "content_html": data.get("content_html", ""),
        "content_text": data.get("content_text", ""),
        "content_md": data.get("content_md", ""),
        "read_count": int(data.get("read_count") or 0),
        "like_count": int(data.get("like_count") or 0),
        "share_count": int(data.get("share_count") or 0),
        "comment_count": int(data.get("comment_count") or 0),
        "fav_count": int(data.get("fav_count") or 0),
        "is_original": int(data.get("is_original") or 0),
        "source": data.get("source", "url"),
        "status": data.get("status", "ok"),
        "fetched_at": ts,
        "updated_at": ts,
        "biz": data.get("biz", "") or "",
        "mid": str(data.get("mid", "") or ""),
        "idx": str(data.get("idx", "") or ""),
        "sn": data.get("sn", "") or "",
        "comment_id": str(data.get("comment_id", "") or ""),
        "wow_count": int(data.get("wow_count") or 0),
        "reward_count": int(data.get("reward_count") or 0),
    }
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM articles WHERE url_hash=?", (url_hash,)).fetchone()
        if row:
            # Public re-collection (or a not-logged-in page) yields 0 metrics; never
            # wipe already captured engagement numbers with zeros.
            existing = conn.execute(
                "SELECT read_count, like_count, wow_count, share_count, fav_count, comment_count, reward_count, "
                "content_html, content_text, content_md, cover_url, publish_ts FROM articles WHERE id=?",
                (row["id"],),
            ).fetchone()
            for key in ("read_count", "like_count", "wow_count", "share_count", "fav_count", "comment_count", "reward_count"):
                if not fields[key] and existing and int(existing[key] or 0) > 0:
                    fields[key] = int(existing[key])
            # A metadata-only or failed re-collection must not wipe an existing body / cover.
            if existing:
                for key in ("content_html", "content_text", "content_md", "cover_url"):
                    if not fields[key] and existing[key]:
                        fields[key] = existing[key]
                if not fields["publish_ts"] and existing["publish_ts"]:
                    fields["publish_ts"] = int(existing["publish_ts"])
            sets = ", ".join(f"{k}=?" for k in fields if k != "url_hash")
            vals = [v for k, v in fields.items() if k != "url_hash"]
            conn.execute(f"UPDATE articles SET {sets} WHERE id=?", (*vals, row["id"]))
            return int(row["id"])
        cols = ", ".join(fields.keys())
        marks = ", ".join("?" for _ in fields)
        cur = conn.execute(
            f"INSERT INTO articles({cols}) VALUES({marks})", list(fields.values())
        )
        return int(cur.lastrowid)


def _article_select() -> str:
    return (
        "SELECT a.*, ac.name AS account_name, ac.biz AS account_biz "
        "FROM articles a JOIN accounts ac ON ac.id = a.account_id "
    )


def get_article(article_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(_article_select() + "WHERE a.id=?", (article_id,)).fetchone()
        return dict(row) if row else None


def get_article_assets(article_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM assets WHERE article_id=? ORDER BY id", (article_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def normalize_tags(tags: Iterable[str] | str | None) -> list[str]:
    """Normalize account tags: strip, drop blanks/#, dedupe (order kept), cap length."""
    if isinstance(tags, str):
        raw: Iterable[Any] = re.split(r"[,，、;；\n]+", tags)
    else:
        raw = tags or []
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip().lstrip("#").strip()[:24]
        if text and text not in out:
            out.append(text)
    return out[:20]


def _parse_tags(value: Any) -> list[str]:
    if isinstance(value, list):
        return normalize_tags(value)
    text = str(value or "").strip()
    if not text:
        return []
    try:
        loaded = json.loads(text)
        if isinstance(loaded, list):
            return normalize_tags(loaded)
    except Exception:
        pass
    return normalize_tags(text)


def list_articles(
    q: str = "",
    account: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 20,
    offset: int = 0,
    include_ids: bool = False,
    category: str = "",
    tag: str = "",
    sort: str = "",
    order: str = "",
    min_read: int | None = None,
    max_read: int | None = None,
    min_like: int | None = None,
    min_wow: int | None = None,
    min_share: int | None = None,
    min_fav: int | None = None,
    min_comment: int | None = None,
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if q:
        where.append("(a.title LIKE ? OR a.author LIKE ? OR a.content_text LIKE ? OR a.digest LIKE ?)")
        like = f"%{q}%"
        params += [like, like, like, like]
    if account:
        where.append("ac.name = ?")
        params.append(account)
    if category:
        if category == "__none__":
            where.append("TRIM(COALESCE(ac.category,'')) = ''")
        else:
            where.append("ac.category = ?")
            params.append(category)
    if tag:
        # tags 存为 JSON 数组，用 json_each 精确匹配，避免 LIKE 的通配符/引号问题
        where.append(
            "EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(ac.tags) THEN ac.tags ELSE '[]' END) je "
            "WHERE je.value = ?)"
        )
        params.append(str(tag).strip())
    if date_from:
        where.append("a.publish_ts >= ?")
        params.append(_date_to_ts(date_from))
    if date_to:
        where.append("a.publish_ts <= ?")
        params.append(_date_to_ts(date_to) + 86399)
    for col, val, op in (
        ("read_count", min_read, ">="), ("read_count", max_read, "<="),
        ("like_count", min_like, ">="), ("wow_count", min_wow, ">="),
        ("share_count", min_share, ">="), ("fav_count", min_fav, ">="),
        ("comment_count", min_comment, ">="),
    ):
        if val is not None:
            where.append(f"a.{col} {op} ?")
            params.append(int(val))
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    sort_sql = SORTABLE_ARTICLE_FIELDS.get(sort or "", SORTABLE_ARTICLE_FIELDS["publish_ts"])
    direction = "ASC" if str(order or "").lower() == "asc" else "DESC"
    order_sql = f" ORDER BY {sort_sql} {direction}, a.id {direction}"
    with get_conn() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM articles a JOIN accounts ac ON ac.id=a.account_id " + clause,
            params,
        ).fetchone()["c"]
        rows = conn.execute(
            _article_select() + clause + order_sql + " LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        ids: list[int] = []
        if include_ids:
            id_rows = conn.execute(
                "SELECT a.id FROM articles a JOIN accounts ac ON ac.id=a.account_id "
                + clause
                + order_sql,
                params,
            ).fetchall()
            ids = [int(r["id"]) for r in id_rows]
        items = []
        for r in rows:
            d = dict(r)
            d.pop("content_html", None)
            d.pop("content_text", None)
            d.pop("content_md", None)
            items.append(d)
    out: dict[str, Any] = {"total": int(total), "items": items, "limit": limit, "offset": offset}
    if include_ids:
        out["ids"] = ids
    return out


# 文章库可排序字段白名单（值直接拼进 ORDER BY，必须先过白名单）
SORTABLE_ARTICLE_FIELDS = {
    "publish_ts": "a.publish_ts",
    "fetched_at": "a.fetched_at",
    "updated_at": "a.updated_at",
    "read_count": "a.read_count",
    "like_count": "a.like_count",
    "wow_count": "a.wow_count",
    "share_count": "a.share_count",
    "fav_count": "a.fav_count",
    "comment_count": "a.comment_count",
    "share_rate": "CASE WHEN a.read_count > 0 THEN 1.0 * a.share_count / a.read_count ELSE -1 END",
}


def _date_to_ts(value: str) -> int:
    """Parse yyyy-MM-dd (local) to unix timestamp; invalid -> 0."""
    try:
        from datetime import datetime

        return int(datetime.strptime(value[:10], "%Y-%m-%d").timestamp())
    except Exception:
        return 0


def list_accounts() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT ac.id, ac.name, ac.biz, ac.category, ac.tags, COUNT(a.id) AS article_count, "
            "COALESCE(MAX(a.publish_ts),0) AS latest_ts, COALESCE(SUM(a.read_count),0) AS read_sum, "
            "COALESCE(SUM(a.like_count),0) AS like_sum, COALESCE(SUM(a.wow_count),0) AS wow_sum, "
            "COALESCE(SUM(a.share_count),0) AS share_sum, COALESCE(SUM(a.fav_count),0) AS fav_sum, "
            "COALESCE(SUM(a.comment_count),0) AS comment_sum, "
            "COALESCE(SUM(CASE WHEN a.read_count > 0 THEN 1 ELSE 0 END),0) AS tracked_count, "
            "COALESCE(SUM(CASE WHEN a.publish_ts > 0 THEN 1 ELSE 0 END),0) AS dated_count, "
            "COALESCE(SUM(CASE WHEN a.metrics_updated_at > 0 THEN 1 ELSE 0 END),0) AS metrics_count, "
            "COALESCE(ROUND(1.0 * SUM(a.read_count) / NULLIF(SUM(CASE WHEN a.read_count > 0 THEN 1 ELSE 0 END),0), 1), 0) AS avg_read "
            "FROM accounts ac LEFT JOIN articles a ON a.account_id=ac.id "
            "GROUP BY ac.id ORDER BY article_count DESC, ac.name"
        ).fetchall()
        grouped: dict[int, list[int]] = {}
        for r in conn.execute("SELECT account_id, read_count FROM articles WHERE read_count > 0").fetchall():
            grouped.setdefault(int(r["account_id"]), []).append(int(r["read_count"]))
        medians: dict[int, float] = {}
        for aid, reads in grouped.items():
            reads.sort()
            n = len(reads)
            medians[aid] = float(reads[n // 2] if n % 2 else (reads[n // 2 - 1] + reads[n // 2]) / 2)
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["category"] = str(d.get("category") or "").strip()
            d["tags"] = _parse_tags(d.get("tags"))
            d["median_read"] = medians.get(int(d["id"]), 0.0)
            d["share_rate"] = round(float(d.get("share_sum") or 0) / float(d["read_sum"]) * 100, 2) if d.get("read_sum") else 0.0
            out.append(d)
        return out


def update_account(
    account_id: int,
    name: str | None = None,
    *,
    category: str | None = None,
    tags: Iterable[str] | str | None = None,
) -> dict[str, Any]:
    """Update an account's name, category and/or tags.

    Raises ValueError when nothing to change, name is empty/duplicated or the
    account does not exist. ``tags=None`` leaves tags unchanged.
    """
    sets: list[str] = []
    vals: list[Any] = []
    if name is not None:
        name = (name or "").strip()
        if not name:
            raise ValueError("公众号名称不能为空")
        sets.append("name=?")
        vals.append(name)
    if category is not None:
        sets.append("category=?")
        vals.append(str(category or "").strip()[:40])
    if tags is not None:
        sets.append("tags=?")
        vals.append(json.dumps(normalize_tags(tags), ensure_ascii=False))
    if not sets:
        raise ValueError("没有要修改的内容")
    with get_conn() as conn:
        if name is not None:
            row = conn.execute("SELECT id FROM accounts WHERE name=? AND id<>?", (name, int(account_id))).fetchone()
            if row:
                raise ValueError(f"已存在同名公众号「{name}」")
        cur = conn.execute(f"UPDATE accounts SET {', '.join(sets)} WHERE id=?", (*vals, int(account_id)))
        if cur.rowcount == 0:
            raise ValueError("公众号不存在")
        out = conn.execute("SELECT * FROM accounts WHERE id=?", (int(account_id),)).fetchone()
        d = dict(out)
        d["category"] = str(d.get("category") or "").strip()
        d["tags"] = _parse_tags(d.get("tags"))
        return d


def account_article_ids(account_id: int) -> list[int]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM articles WHERE account_id=?", (int(account_id),)).fetchall()
    return [int(r["id"]) for r in rows]


def delete_account(account_id: int) -> dict[str, int]:
    """Delete an account together with all its articles, metrics, comments, videos and assets rows."""
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM articles WHERE account_id=?", (int(account_id),)).fetchall()
        ids = [int(r["id"]) for r in rows]
        if ids:
            marks = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM assets WHERE article_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM videos WHERE article_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM exports WHERE article_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM article_metrics WHERE article_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM comments WHERE article_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM articles WHERE id IN ({marks})", ids)
        cur = conn.execute("DELETE FROM accounts WHERE id=?", (int(account_id),))
        return {"deleted_accounts": int(cur.rowcount), "deleted_articles": len(ids)}


def overview_stats() -> dict[str, Any]:
    with get_conn() as conn:
        a = conn.execute(
            "SELECT COUNT(*) AS articles, COALESCE(SUM(read_count),0) AS read_sum, "
            "COALESCE(SUM(like_count),0) AS like_sum, COALESCE(SUM(wow_count),0) AS wow_sum, "
            "COALESCE(SUM(share_count),0) AS share_sum, COALESCE(SUM(fav_count),0) AS fav_sum, "
            "COALESCE(SUM(comment_count),0) AS comment_sum, "
            "COALESCE(SUM(CASE WHEN metrics_updated_at > 0 THEN 1 ELSE 0 END),0) AS tracked_articles, "
            "COALESCE(SUM(CASE WHEN content_text <> '' THEN 1 ELSE 0 END),0) AS with_content "
            "FROM articles"
        ).fetchone()
        c = conn.execute("SELECT COUNT(*) AS accounts FROM accounts").fetchone()
        acc_with = conn.execute(
            "SELECT COUNT(*) AS c FROM accounts ac WHERE EXISTS (SELECT 1 FROM articles a WHERE a.account_id=ac.id)"
        ).fetchone()["c"]
        img = conn.execute("SELECT COUNT(*) AS assets FROM assets").fetchone()
        vid = conn.execute("SELECT COUNT(*) AS videos FROM videos").fetchone()
        src = conn.execute(
            "SELECT source, COUNT(*) AS c FROM articles GROUP BY source"
        ).fetchall()
        reads = [int(r["read_count"]) for r in conn.execute("SELECT read_count FROM articles WHERE read_count > 0").fetchall()]
        fetched = conn.execute(
            "SELECT COUNT(*) AS c, COUNT(DISTINCT article_id) AS arts FROM comments"
        ).fetchone()
    tracked = int(a["tracked_articles"] or 0)
    reads.sort()
    n = len(reads)
    median_read = (reads[n // 2] if n % 2 else round((reads[n // 2 - 1] + reads[n // 2]) / 2, 1)) if n else 0
    read_sum = float(a["read_sum"] or 0)
    return {
        "articles": a["articles"],
        "read_sum": a["read_sum"],
        "like_sum": a["like_sum"],
        "wow_sum": a["wow_sum"],
        "share_sum": a["share_sum"],
        "fav_sum": a["fav_sum"],
        "comment_sum": a["comment_sum"],
        "tracked_articles": tracked,
        "with_content": int(a["with_content"] or 0),
        "avg_read": round(read_sum / tracked, 1) if tracked else 0,
        "median_read": median_read,
        "share_rate": round(float(a["share_sum"] or 0) / read_sum * 100, 2) if read_sum else 0,
        "fav_rate": round(float(a["fav_sum"] or 0) / read_sum * 100, 2) if read_sum else 0,
        "accounts": c["accounts"],
        "accounts_with_articles": int(acc_with or 0),
        "empty_accounts": int((c["accounts"] or 0) - (acc_with or 0)),
        "assets": img["assets"],
        "videos": vid["videos"],
        "comments_fetched": int(fetched["c"] or 0),
        "articles_with_comments": int(fetched["arts"] or 0),
        "by_source": {r["source"]: r["c"] for r in src},
    }


def daily_stats(days: int = 14, account: str = "") -> list[dict[str, Any]]:
    from datetime import datetime, timedelta

    days = max(1, min(int(days), 365))
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    params: list[Any] = [int(start.timestamp())]
    acc_clause = ""
    if account:
        acc_clause = "AND ac.name = ?"
        params.append(account)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT strftime('%Y-%m-%d', a.publish_ts, 'unixepoch', 'localtime') AS day, "
            "COUNT(*) AS count, COALESCE(SUM(a.read_count),0) AS read_sum "
            "FROM articles a JOIN accounts ac ON ac.id=a.account_id "
            "WHERE a.publish_ts >= ? " + acc_clause + " GROUP BY day ORDER BY day",
            params,
        ).fetchall()
    by_day = {r["day"]: dict(r) for r in rows}
    out = []
    for i in range(days):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        out.append({"day": d, "count": by_day.get(d, {}).get("count", 0), "read_sum": by_day.get(d, {}).get("read_sum", 0)})
    return out


def delete_articles(ids: Iterable[int]) -> int:
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    marks = ",".join("?" for _ in ids)
    with get_conn() as conn:
        conn.execute(f"DELETE FROM assets WHERE article_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM videos WHERE article_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM exports WHERE article_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM article_metrics WHERE article_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM comments WHERE article_id IN ({marks})", ids)
        cur = conn.execute(f"DELETE FROM articles WHERE id IN ({marks})", ids)
        return int(cur.rowcount)


def record_export(article_id: int | None, fmt: str, file_path: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO exports(article_id, format, file_path, created_at) VALUES(?,?,?,?)",
            (article_id, fmt, file_path, now()),
        )


def recent_logs(limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def save_asset(article_id: int, original_url: str, local_name: str, size: int, kind: str = "image") -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO assets(article_id, original_url, local_name, kind, size, created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(article_id, original_url) "
            "DO UPDATE SET local_name=excluded.local_name, size=excluded.size",
            (article_id, original_url, local_name, kind, size, now()),
        )


def save_videos(article_id: int, videos: list[dict[str, Any]]) -> int:
    """Persist video references extracted from an article page (metadata + links)."""
    saved = 0
    with get_conn() as conn:
        for v in videos or []:
            vid = str(v.get("vid") or "").strip()
            url = str(v.get("url") or "").strip()
            cover = str(v.get("cover_url") or "").strip()
            if not (vid or url):
                continue
            # A video without a playable URL still gets a stable pseudo-url so UNIQUE works.
            key_url = url or (f"vid:{vid}" if vid else "")
            conn.execute(
                "INSERT INTO videos(article_id, vid, url, cover_url, created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(article_id, url) DO UPDATE SET vid=excluded.vid, cover_url=excluded.cover_url",
                (article_id, vid, key_url, cover, now()),
            )
            saved += 1
    return saved


def get_videos(article_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT vid, url, cover_url, local_name, size, created_at FROM videos WHERE article_id=? ORDER BY id",
            (int(article_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def video_counts() -> dict[int, int]:
    with get_conn() as conn:
        rows = conn.execute("SELECT article_id, COUNT(*) AS c FROM videos GROUP BY article_id").fetchall()
    return {int(r["article_id"]): int(r["c"]) for r in rows}


def update_metrics_by_title(account_id: int, title: str, metrics: dict[str, int]) -> int:
    """Update engagement metrics for articles matching title under an account."""
    title = (title or "").strip()
    if not title:
        return 0
    mapping = {
        "read_count": "read_count",
        "like_count": "like_count",
        "share_count": "share_count",
        "comment_count": "comment_count",
        "fav_count": "fav_count",
    }
    sets = []
    vals: list[Any] = []
    for src, col in mapping.items():
        if src in metrics and metrics[src] is not None:
            sets.append(f"{col}=?")
            vals.append(int(metrics[src]))
    if not sets:
        return 0
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE articles SET {', '.join(sets)}, updated_at=? WHERE account_id=? AND title=?",
            (*vals, now(), account_id, title),
        )
        if cur.rowcount == 0:
            like_title = f"%{title[:20]}%"
            cur = conn.execute(
                f"UPDATE articles SET {', '.join(sets)}, updated_at=? WHERE account_id=? AND title LIKE ?",
                (*vals, now(), account_id, like_title),
            )
        return int(cur.rowcount)


# ---------------------------------------------------------------------------
# Engagement metrics + comments (captured via WeChat session)
# ---------------------------------------------------------------------------
METRIC_FIELDS = (
    "read_count",
    "like_count",
    "wow_count",
    "share_count",
    "fav_count",
    "comment_count",
    "reward_count",
)


def find_article_by_ids(biz: str, mid: str, idx: str) -> dict[str, Any] | None:
    """Match an article by its WeChat identifiers (__biz, mid/appmsgid, idx)."""
    biz = (biz or "").strip()
    mid = str(mid or "").strip()
    idx = str(idx or "").strip() or "1"
    if not biz or not mid:
        return None
    with get_conn() as conn:
        row = conn.execute(
            _article_select() + "WHERE a.biz=? AND a.mid=? AND a.idx=? ORDER BY a.id LIMIT 1",
            (biz, mid, idx),
        ).fetchone()
        if row:
            return dict(row)
        # Older rows may have biz only (short /s/ links without mid stored).
        row = conn.execute(
            "SELECT a.*, ac.name AS account_name, ac.biz AS account_biz FROM articles a "
            "JOIN accounts ac ON ac.id = a.account_id "
            "WHERE a.mid=? AND a.idx=? AND (a.biz=? OR ac.biz=?) ORDER BY a.id LIMIT 1",
            (mid, idx, biz, biz),
        ).fetchone()
        return dict(row) if row else None


def update_article_creds(article_id: int, creds: dict[str, Any]) -> None:
    """Persist article identifiers extracted from the page / API params."""
    allowed = ("biz", "mid", "idx", "sn", "comment_id")
    sets: list[str] = []
    vals: list[Any] = []
    for key in allowed:
        if key in creds and creds[key] not in (None, ""):
            sets.append(f"{key}=?")
            vals.append(str(creds[key]))
    if not sets:
        return
    with get_conn() as conn:
        conn.execute(f"UPDATE articles SET {', '.join(sets)} WHERE id=?", (*vals, int(article_id)))


def save_metrics(
    article_id: int,
    metrics: dict[str, Any],
    *,
    source: str = "capture",
    raw: dict[str, Any] | str | None = None,
    ts: int | None = None,
) -> dict[str, Any] | None:
    """Record a metrics snapshot and update the article's current numbers."""
    clean: dict[str, int] = {}
    for key in METRIC_FIELDS:
        if metrics.get(key) is not None:
            try:
                clean[key] = int(metrics[key])
            except (TypeError, ValueError):
                continue
    if not clean:
        return None
    ts = int(ts or now())
    raw_text = raw if isinstance(raw, str) else (json.dumps(raw, ensure_ascii=False) if raw is not None else "")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO article_metrics(article_id, ts, read_count, like_count, wow_count, share_count, "
            "fav_count, comment_count, reward_count, source, raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                article_id,
                ts,
                clean.get("read_count", 0),
                clean.get("like_count", 0),
                clean.get("wow_count", 0),
                clean.get("share_count", 0),
                clean.get("fav_count", 0),
                clean.get("comment_count", 0),
                clean.get("reward_count", 0),
                source,
                raw_text[:20000],
            ),
        )
        sets = ", ".join(f"{k}=?" for k in clean)
        conn.execute(
            f"UPDATE articles SET {sets}, metrics_updated_at=?, metrics_source=?, updated_at=? WHERE id=?",
            (*clean.values(), ts, source, ts, article_id),
        )
        snapshot_id = int(cur.lastrowid)
    return {"id": snapshot_id, "ts": ts, "metrics": clean}


def get_metrics_history(article_id: int, limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, ts, read_count, like_count, wow_count, share_count, fav_count, comment_count, "
            "reward_count, source FROM article_metrics WHERE article_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (article_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def save_comments(article_id: int, comments: list[dict[str, Any]], *, total: int | None = None) -> int:
    """Upsert fetched comments for an article; returns the number written."""
    ts = now()
    saved = 0
    with get_conn() as conn:
        for c in comments:
            cid = str(c.get("comment_id") or "").strip()
            if not cid:
                continue
            conn.execute(
                "INSERT INTO comments(article_id, comment_id, nick_name, content, like_num, create_time, is_top, "
                "replies_json, raw_json, fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(article_id, comment_id) DO UPDATE SET nick_name=excluded.nick_name, "
                "content=excluded.content, like_num=excluded.like_num, create_time=excluded.create_time, "
                "is_top=excluded.is_top, replies_json=excluded.replies_json, raw_json=excluded.raw_json, "
                "fetched_at=excluded.fetched_at",
                (
                    article_id,
                    cid,
                    c.get("nick_name") or "",
                    c.get("content") or "",
                    int(c.get("like_num") or 0),
                    int(c.get("create_time") or 0),
                    1 if c.get("is_top") else 0,
                    json.dumps(c.get("replies") or [], ensure_ascii=False),
                    json.dumps(c.get("raw") or {}, ensure_ascii=False)[:8000],
                    ts,
                ),
            )
            saved += 1
        conn.execute("UPDATE articles SET comments_updated_at=? WHERE id=?", (ts, article_id))
        if total is not None:
            conn.execute("UPDATE articles SET comment_count=? WHERE id=?", (int(total), article_id))
    return saved


def get_comments(article_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT comment_id, nick_name, content, like_num, create_time, is_top, replies_json, fetched_at "
            "FROM comments WHERE article_id=? ORDER BY is_top DESC, like_num DESC, create_time ASC",
            (article_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["replies"] = json.loads(d.pop("replies_json") or "[]")
        except Exception:
            d["replies"] = []
        out.append(d)
    return out


def list_article_ids(limit: int = 200, account: str = "") -> list[int]:
    params: list[Any] = []
    clause = ""
    if account:
        clause = "WHERE ac.name=?"
        params.append(account)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT a.id FROM articles a JOIN accounts ac ON ac.id=a.account_id " + clause +
            " ORDER BY a.publish_ts DESC, a.id DESC LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
    return [int(r["id"]) for r in rows]


def metrics_coverage() -> dict[str, Any]:
    with get_conn() as conn:
        a = conn.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN metrics_updated_at > 0 THEN 1 ELSE 0 END),0) AS with_metrics, "
            "COALESCE(SUM(CASE WHEN comments_updated_at > 0 THEN 1 ELSE 0 END),0) AS with_comments, "
            "COALESCE(SUM(comment_count),0) AS comment_count_sum, "
            "COALESCE(MAX(metrics_updated_at),0) AS last_metrics_at "
            "FROM articles"
        ).fetchone()
        c = conn.execute("SELECT COUNT(*) AS c, COALESCE(MAX(fetched_at),0) AS last_at FROM comments").fetchone()
        snaps = conn.execute("SELECT COUNT(*) AS c FROM article_metrics").fetchone()
    return {
        "articles": a["total"],
        "with_metrics": a["with_metrics"],
        "with_comments": a["with_comments"],
        "comment_count_sum": a["comment_count_sum"],
        "last_metrics_at": a["last_metrics_at"],
        "comments": c["c"],
        "last_comments_at": c["last_at"],
        "snapshots": snaps["c"],
    }
