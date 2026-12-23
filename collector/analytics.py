"""Content analytics for the local WeChat article library.

All reports are computed from the local SQLite database only. The optional
"AI 选题研究" enhancement calls an OpenAI-compatible chat completions endpoint
that the user configures themselves; the local rule-based report never needs
network access.

Metric definitions (v0.5.0, aligned with the product optimisation review):
- 爆款倍数 (hot multiple) = 本篇阅读 ÷ 该账号此前最多 20 篇可比文章的阅读中位数
  （排除本篇，优先同位置的头条/次条；样本 < 10 篇标记低可信度；基线 < 50 不计）。
- 爆款分级：≥20 超级爆款 / 10–20 大爆款 / 5–10 爆款 / 3–5 潜力爆款 / 1–3 高于常态 / <1 低于常态。
- 综合爆款指数 = 阅读 × √(相对该号平均阅读的倍数)，仅保留为另一种排序方式。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import time
from collections import defaultdict
from typing import Any

import httpx

from . import db

try:  # optional dependency: much better Chinese keyword extraction
    import jieba

    jieba.setLogLevel(logging.WARNING)
except Exception:  # pragma: no cover - fallback path tested by monkeypatching
    jieba = None  # type: ignore[assignment]


class AIError(Exception):
    pass


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
MIN_BASELINE_READ = 50          # a baseline below this is too noisy to divide by
HOT_MULTIPLE_MIN = 3.0          # "爆款" threshold used for counting hot articles
MAX_COMPARABLE = 20             # previous comparable articles per baseline
MIN_CONFIDENT_SAMPLES = 10      # < 10 comparable articles -> low confidence
MIN_PRIOR_SAMPLES = 5           # fewer prior articles -> borrow nearest future ones


def range_start(days: int) -> int:
    days = int(days or 0)
    if days <= 0:
        return 0
    days = min(days, 3650)
    return int(time.time()) - days * 86400


def _fmt(ts: Any) -> str:
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""


def _median(values: list[float] | list[int]) -> float | None:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    return float(statistics.median(vals))


def _pct(numer: float, denom: float, digits: int = 2) -> float:
    return round(numer / denom * 100, digits) if denom else 0.0


def _change_pct(cur: float, prev: float) -> float | None:
    if not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


def _normalize_title(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", title or "").lower()


def _fetch_articles(days: int = 0, account: str = "", min_read: int = 0) -> list[dict[str, Any]]:
    since = range_start(days)
    where = ["1=1"]
    params: list[Any] = []
    if since:
        where.append("a.publish_ts >= ?")
        params.append(since)
    if account:
        where.append("ac.name = ?")
        params.append(account)
    if min_read > 0:
        where.append("a.read_count >= ?")
        params.append(int(min_read))
    sql = (
        "SELECT a.id, a.title, a.author, a.digest, a.url, a.publish_ts, a.content_text, "
        "a.read_count, a.like_count, a.wow_count, a.share_count, a.fav_count, a.comment_count, "
        "a.metrics_updated_at, a.idx AS article_idx, a.source, a.is_original, "
        "ac.id AS account_id, ac.name AS account_name "
        "FROM articles a JOIN accounts ac ON ac.id=a.account_id "
        "WHERE " + " AND ".join(where) + " ORDER BY a.publish_ts DESC, a.id DESC"
    )
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["publish_time"] = _fmt(d.get("publish_ts"))
        out.append(d)
    return out


def _baseline() -> dict[int, dict[str, float]]:
    """All-time per-account read baseline (avg / median / tracked count)."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT ac.id AS account_id, ac.name AS account_name, a.read_count "
            "FROM articles a JOIN accounts ac ON ac.id=a.account_id WHERE a.read_count > 0"
        ).fetchall()
    grouped: dict[int, list[int]] = defaultdict(list)
    names: dict[int, str] = {}
    for r in rows:
        grouped[int(r["account_id"])].append(int(r["read_count"]))
        names[int(r["account_id"])] = r["account_name"]
    out: dict[int, dict[str, float]] = {}
    for aid, reads in grouped.items():
        reads_sorted = sorted(reads)
        n = len(reads_sorted)
        median = _median(reads_sorted) or 0.0
        out[aid] = {
            "account_id": aid,
            "account_name": names.get(aid, ""),
            "avg_read": round(sum(reads_sorted) / n, 1),
            "median_read": round(float(median), 1),
            "tracked_count": n,
        }
    return out


def _load_histories() -> dict[int, list[dict[str, Any]]]:
    """All articles with read data, grouped per account, for baseline lookup."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, account_id, read_count, publish_ts, idx FROM articles WHERE read_count > 0"
        ).fetchall()
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        out[int(r["account_id"])].append({
            "id": int(r["id"]), "read_count": int(r["read_count"]),
            "publish_ts": int(r["publish_ts"] or 0), "idx": r["idx"] or "",
        })
    return out


def _position(idx: Any) -> str:
    """头条 (idx 1 / unknown) vs 次条 (idx >= 2)."""
    s = str(idx or "").strip()
    if s.isdigit() and int(s) > 1:
        return "secondary"
    return "top"


def _compute_multiple(item: dict[str, Any], histories: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    """Compute the hot multiple against prior comparable articles of the same account."""
    read = int(item.get("read_count") or 0)
    aid = int(item.get("account_id") or 0)
    pos = _position(item.get("article_idx"))
    pos_label = "次条" if pos == "secondary" else "头条"
    hist = [h for h in histories.get(aid, []) if h["id"] != int(item.get("id") or 0)]
    if read <= 0 or not hist:
        return {"multiple": None, "baseline_read": None, "baseline_count": 0,
                "baseline_position": pos_label, "baseline_scope": "none", "confidence": "none"}
    same_pos = [h for h in hist if _position(h["idx"]) == pos]
    pool = same_pos if len(same_pos) >= MIN_PRIOR_SAMPLES else hist
    scope = "same_position" if pool is same_pos else "all_positions"
    ts = int(item.get("publish_ts") or 0)
    prior = sorted([h for h in pool if h["publish_ts"] < ts], key=lambda h: h["publish_ts"], reverse=True)[:MAX_COMPARABLE]
    if len(prior) < MIN_PRIOR_SAMPLES:
        # For new accounts or the earliest articles, borrow the nearest later ones.
        later = sorted([h for h in pool if h["publish_ts"] >= ts], key=lambda h: h["publish_ts"])
        prior = prior + later[: max(0, MAX_COMPARABLE - len(prior))]
    if not prior:
        return {"multiple": None, "baseline_read": None, "baseline_count": 0,
                "baseline_position": pos_label, "baseline_scope": "none", "confidence": "none"}
    baseline = _median([h["read_count"] for h in prior]) or 0.0
    if baseline < MIN_BASELINE_READ:
        return {"multiple": None, "baseline_read": round(baseline, 1), "baseline_count": len(prior),
                "baseline_position": pos_label, "baseline_scope": scope, "confidence": "low_base"}
    multiple = round(read / baseline, 2)
    confidence = "ok" if len(prior) >= MIN_CONFIDENT_SAMPLES else "low"
    return {"multiple": multiple, "baseline_read": round(baseline, 1), "baseline_count": len(prior),
            "baseline_position": pos_label, "baseline_scope": scope, "confidence": confidence}


HOT_GRADES = [
    (20.0, "super", "超级爆款", "var(--grade-super)"),
    (10.0, "big", "大爆款", "var(--grade-big)"),
    (5.0, "hot", "爆款", "var(--grade-hot)"),
    (3.0, "potential", "潜力爆款", "var(--grade-potential)"),
    (1.0, "above", "高于常态", "var(--grade-above)"),
]


def hot_grade(multiple: float | None) -> dict[str, Any]:
    if multiple is None:
        return {"key": "na", "label": "样本不足", "color": "var(--grade-na)", "min": None}
    for threshold, key, label, color in HOT_GRADES:
        if multiple >= threshold:
            return {"key": key, "label": label, "color": color, "min": threshold}
    return {"key": "below", "label": "低于常态", "color": "var(--grade-below)", "min": None}


# 爆款类型（可多选）。阈值是显式规则，避免小样本下被“前 30% 即爆款”稀释。
TYPE_RULES = [
    ("flow", "流量型", "爆款倍数 ≥ 3 或阅读 ≥ 账号均值 3 倍"),
    ("spread", "传播型", "分享率 ≥ 3% 且分享数 ≥ 5"),
    ("fav", "收藏型", "收藏率 ≥ 2% 且收藏数 ≥ 5"),
    ("discuss", "讨论型", "评论率 ≥ 1% 且评论数 ≥ 5"),
    ("recognize", "认同型", "点赞率 + 推荐率 ≥ 3% 且合计 ≥ 5"),
]


def _hot_types(d: dict[str, Any]) -> list[dict[str, str]]:
    read = int(d.get("read_count") or 0)
    if read <= 0:
        return []
    hits: list[dict[str, str]] = []
    multiple = d.get("multiple")
    ratio = d.get("ratio")
    if (multiple is not None and multiple >= 3) or (ratio is not None and ratio >= 3):
        hits.append({"key": "flow", "label": "流量型"})
    if d.get("share_rate", 0) >= 3 and int(d.get("share_count") or 0) >= 5:
        hits.append({"key": "spread", "label": "传播型"})
    if d.get("fav_rate", 0) >= 2 and int(d.get("fav_count") or 0) >= 5:
        hits.append({"key": "fav", "label": "收藏型"})
    if d.get("comment_rate", 0) >= 1 and int(d.get("comment_count") or 0) >= 5:
        hits.append({"key": "discuss", "label": "讨论型"})
    identify = int(d.get("like_count") or 0) + int(d.get("wow_count") or 0)
    if read and identify / read * 100 >= 3 and identify >= 5:
        hits.append({"key": "recognize", "label": "认同型"})
    return hits


def _enrich(item: dict[str, Any], base: dict[int, dict[str, float]],
            histories: dict[int, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    d = dict(item)
    d.pop("content_text", None)
    read = int(d.get("read_count") or 0)
    like = int(d.get("like_count") or 0)
    wow = int(d.get("wow_count") or 0)
    share = int(d.get("share_count") or 0)
    fav = int(d.get("fav_count") or 0)
    comment = int(d.get("comment_count") or 0)
    info = base.get(int(d.get("account_id") or 0)) or {}
    avg = float(info.get("avg_read") or 0)
    ratio = round(read / avg, 2) if avg > 0 and read > 0 else None
    engagement = like + wow + share + fav + comment
    d.update({
        "read_count": read, "like_count": like, "wow_count": wow, "share_count": share,
        "fav_count": fav, "comment_count": comment, "engagement": engagement,
        "account_avg_read": avg,
        "account_median_read": float(info.get("median_read") or 0),
        "account_tracked_count": int(info.get("tracked_count") or 0),
        "ratio": ratio,
        "engagement_rate": round(engagement / read * 100, 2) if read else 0.0,
        "share_rate": round(share / read * 100, 2) if read else 0.0,
        "like_rate": round(like / read * 100, 2) if read else 0.0,
        "wow_rate": round(wow / read * 100, 2) if read else 0.0,
        "fav_rate": round(fav / read * 100, 2) if read else 0.0,
        "comment_rate": round(comment / read * 100, 2) if read else 0.0,
        "hot_score": round(read * math.sqrt(ratio), 1) if ratio else round(read, 1),
    })
    if histories is None:
        histories = _load_histories()
    mult = _compute_multiple(d, histories)
    d.update(mult)
    grade = hot_grade(d.get("multiple"))
    d["grade"] = grade["key"]
    d["grade_label"] = grade["label"]
    d["hot_types"] = _hot_types(d)
    d["hot_type_labels"] = [t["label"] for t in d["hot_types"]]
    return d


def _enrich_many(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base = _baseline()
    histories = _load_histories()
    return [_enrich(a, base, histories) for a in rows]


def _article_icon(item: dict[str, Any]) -> dict[str, Any]:
    """Compact fields reused by overview / profile / topics."""
    return {
        "id": item.get("id"), "title": item.get("title", ""),
        "account_id": item.get("account_id"), "account_name": item.get("account_name", ""),
        "publish_time": item.get("publish_time", ""), "publish_ts": item.get("publish_ts", 0),
        "read_count": int(item.get("read_count") or 0),
        "share_count": int(item.get("share_count") or 0),
        "fav_count": int(item.get("fav_count") or 0),
        "share_rate": item.get("share_rate", 0), "fav_rate": item.get("fav_rate", 0),
        "multiple": item.get("multiple"), "grade": item.get("grade"),
        "grade_label": item.get("grade_label"), "ratio": item.get("ratio"),
        "hot_type_labels": item.get("hot_type_labels", []),
    }


# ---------------------------------------------------------------------------
# 1) 爆款发现
# ---------------------------------------------------------------------------
def hot_report(
    *,
    days: int = 0,
    account: str = "",
    min_read: int = 0,
    min_ratio: float = 0.0,
    min_multiple: float = 0.0,
    sort: str = "multiple",
    limit: int = 50,
) -> dict[str, Any]:
    items = _enrich_many(_fetch_articles(days=days, account=account, min_read=min_read))
    if min_ratio and min_ratio > 0:
        items = [x for x in items if x["ratio"] is not None and x["ratio"] >= min_ratio]
    if min_multiple and min_multiple > 0:
        items = [x for x in items if x["multiple"] is not None and x["multiple"] >= min_multiple]
    key_map = {
        "multiple": lambda x: (x["multiple"] if x["multiple"] is not None else -1, x["read_count"]),
        "hot": lambda x: (x["hot_score"], x["read_count"]),
        "read": lambda x: (x["read_count"], x["hot_score"]),
        "ratio": lambda x: (x["ratio"] or 0, x["read_count"]),
        "engagement": lambda x: (x["engagement_rate"], x["read_count"]),
        "share": lambda x: (x["share_rate"], x["read_count"]),
    }
    items.sort(key=key_map.get(sort, key_map["multiple"]), reverse=True)
    reads = sorted(x["read_count"] for x in items)
    sample_n = len(reads)
    med = _median(reads) or 0
    grade_counts = {label: 0 for _, _, label, _ in HOT_GRADES}
    grade_counts["低于常态"] = 0
    grade_counts["样本不足"] = 0
    type_counts = {label: 0 for _, label, _ in TYPE_RULES}
    for x in items:
        grade_counts[x["grade_label"]] = grade_counts.get(x["grade_label"], 0) + 1
        for t in x["hot_types"]:
            type_counts[t["label"]] = type_counts.get(t["label"], 0) + 1
    hot_items = [x for x in items if x["multiple"] is not None and x["multiple"] >= HOT_MULTIPLE_MIN]
    summary = {
        "sample": sample_n,
        "avg_read": round(sum(reads) / sample_n, 1) if sample_n else 0,
        "median_read": round(float(med), 1) if sample_n else 0,
        "max_read": reads[-1] if sample_n else 0,
        "over_avg": sum(1 for x in items if x["ratio"] is not None and x["ratio"] >= 2),
        "hot_count": len(hot_items),
        "super_count": sum(1 for x in items if x["grade"] == "super"),
        "qualified": sum(1 for x in items if x["confidence"] == "ok"),
        "grade_counts": grade_counts,
        "type_counts": type_counts,
        "criteria": (
            "爆款倍数 = 本篇阅读 ÷ 该账号此前最多 20 篇可比文章（不含本篇，优先同位置的头条/次条）的阅读中位数；"
            "样本不足 10 篇提示低可信度、基线低于 50 不计算。分级：≥20 超级爆款 / 10–20 大爆款 / 5–10 爆款 / "
            "3–5 潜力爆款 / 1–3 高于常态 / <1 低于常态。综合爆款指数（阅读 × √相对均值倍数）仍可作为另一种排序。"
            "爆款类型可多选，按分享率、收藏率、评论率、认同率与爆款倍数判定。"
        ),
    }
    return {
        "summary": summary, "items": items[: max(1, min(limit, 200))],
        "params": {"days": days, "account": account, "min_read": min_read, "min_ratio": min_ratio,
                   "min_multiple": min_multiple, "sort": sort},
    }


# ---------------------------------------------------------------------------
# 1.5) 阅读 × 传播四象限（散点）
# ---------------------------------------------------------------------------
QUAD_AXES = {
    "read": {"label": "阅读量", "log": True},
    "multiple": {"label": "爆款倍数", "log": False},
    "ratio": {"label": "超均值倍数", "log": False},
    "share_rate": {"label": "分享率", "log": False},
    "fav_rate": {"label": "收藏率", "log": False},
    "comment_rate": {"label": "评论率", "log": False},
    "like_rate": {"label": "点赞率", "log": False},
    "engagement_rate": {"label": "互动率", "log": False},
}


def quadrant_report(
    *,
    x: str = "read",
    y: str = "share_rate",
    days: int = 0,
    account: str = "",
    min_read: int = 0,
    limit: int = 300,
) -> dict[str, Any]:
    x = x if x in QUAD_AXES else "read"
    y = y if y in QUAD_AXES else "share_rate"
    xw = "read_count" if x == "read" else x
    yw = "read_count" if y == "read" else y
    items = _enrich_many(_fetch_articles(days=days, account=account, min_read=min_read))
    xs: list[float] = []
    ys: list[float] = []
    for it in items:
        xv, yv = it.get(xw), it.get(yw)
        if xv is None or yv is None:
            continue
        if int(it.get("read_count") or 0) <= 0:
            continue
        xs.append(float(xv))
        ys.append(float(yv))
    x_med = _median(xs) or 0
    y_med = _median(ys) or 0
    accounts = sorted({it["account_name"] for it in items if it.get("account_name")})
    colors = {name: f"var(--chart-{(i % 5) + 1})" for i, name in enumerate(accounts)}
    quads = {"star": 0, "spread": 0, "reach": 0, "normal": 0}
    points: list[dict[str, Any]] = []
    for it in items:
        xv, yv = it.get(xw), it.get(yw)
        if xv is None or yv is None or int(it.get("read_count") or 0) <= 0:
            continue
        hi_x = float(xv) >= x_med
        hi_y = float(yv) >= y_med
        quad = "star" if (hi_x and hi_y) else "spread" if hi_y else "reach" if hi_x else "normal"
        quads[quad] += 1
        points.append({
            **_article_icon(it), "x": float(xv), "y": float(yv),
            "fav_count": int(it.get("fav_count") or 0),
            "bubble_size": int(it.get("fav_count") or 0),
            "quadrant": quad, "color": colors.get(it.get("account_name", ""), "var(--chart-1)"),
        })
    points.sort(key=lambda p: (p["bubble_size"], p["read_count"]), reverse=True)
    return {
        "axes": {"x": {"key": x, **QUAD_AXES[x]}, "y": {"key": y, **QUAD_AXES[y]}},
        "medians": {"x": round(x_med, 2), "y": round(y_med, 2)},
        "quadrants": quads,
        "quadrant_labels": {
            "star": "优质爆款（高阅读 × 高传播）", "spread": "高传播潜力（低阅读 × 高传播）",
            "reach": "高阅读低传播（研究标题与热点）", "normal": "普通内容（暂低优先级）",
        },
        "accounts": [{"name": a, "color": colors[a]} for a in accounts],
        "points": points[: max(1, min(limit, 500))],
        "sample": len(points),
        "params": {"x": x, "y": y, "days": days, "account": account, "min_read": min_read},
    }


# ---------------------------------------------------------------------------
# 2) 小号爆款（低阅读基线账号）
# ---------------------------------------------------------------------------
def small_report(
    *,
    days: int = 0,
    account: str = "",
    max_avg_read: int = 5000,
    min_multiple: float = 2.0,
    min_read: int = 100,
    min_share_rate: float = 0.0,
    min_account_articles: int = 2,
    dedupe: bool = True,
    limit: int = 50,
) -> dict[str, Any]:
    """找“低阅读基线账号”里单篇大幅超过自身常态的内容。

    ``max_avg_read`` 保留原参数名，但基线默认使用账号阅读中位数（更抗单篇爆款干扰）。
    低阅读基线不等于粉丝少，界面上应避免称其为“小号”。
    """
    base = _baseline()
    pool = [
        info for info in base.values()
        if info["median_read"] <= max_avg_read and info["tracked_count"] >= max(1, int(min_account_articles))
    ]
    pool_ids = {int(x["account_id"]) for x in pool}
    if account:
        pool = [x for x in pool if x["account_name"] == account]
        pool_ids = {int(x["account_id"]) for x in pool}
    items: list[dict[str, Any]] = []
    for a in _fetch_articles(days=days, account=account, min_read=min_read):
        if int(a.get("account_id") or 0) not in pool_ids:
            continue
        e = _enrich(a, base)
        multiple = e.get("multiple")
        if multiple is None or multiple < min_multiple:
            continue
        if min_share_rate and e["share_rate"] < min_share_rate:
            continue
        items.append(e)
    if dedupe:
        seen: dict[str, dict[str, Any]] = {}
        for e in items:
            key = _normalize_title(e.get("title", ""))
            if not key:
                key = f"id:{e['id']}"
            old = seen.get(key)
            if old is None or (e.get("multiple") or 0, e["read_count"]) > (old.get("multiple") or 0, old["read_count"]):
                seen[key] = e
        items = list(seen.values())
    items.sort(key=lambda x: (x["multiple"] or 0, x["read_count"]), reverse=True)
    pool_sorted = sorted(pool, key=lambda x: (x["median_read"], x["account_name"]))
    for p in pool_sorted:
        p["low_baseline"] = True
        p["confidence"] = "ok" if p["tracked_count"] >= MIN_CONFIDENT_SAMPLES else "low"
    summary = {
        "pool_accounts": len(pool_sorted),
        "hits": len(items),
        "max_multiple": max((x["multiple"] or 0 for x in items), default=0),
        "max_read": max((x["read_count"] for x in items), default=0),
        "criteria": (
            f"低阅读基线账号：已回填文章阅读中位数 ≤ {max_avg_read}，且至少 {max(1, int(min_account_articles))} 篇；"
            f"命中条件：单篇阅读 ≥ 该号阅读中位数 × {min_multiple}，且单篇阅读 ≥ {min_read}"
            + (f"，分享率 ≥ {min_share_rate}%" if min_share_rate else "")
            + "。阅读基线低不代表粉丝少，仅表示该号历史阅读量级较低；已默认排除重复转载标题。"
        ),
    }
    return {
        "summary": summary,
        "items": items[: max(1, min(limit, 200))],
        "pool": pool_sorted[:100],
        "params": {
            "days": days, "account": account, "max_avg_read": max_avg_read,
            "min_multiple": min_multiple, "min_read": min_read,
            "min_share_rate": min_share_rate, "min_account_articles": min_account_articles,
            "dedupe": dedupe,
        },
    }


# ---------------------------------------------------------------------------
# 3) 阅读增长趋势（基于互动数据快照）
# ---------------------------------------------------------------------------
def growth_report(*, days: int = 0, account: str = "", limit: int = 30) -> dict[str, Any]:
    since = range_start(days)
    where = ["1=1"]
    params: list[Any] = []
    if since:
        where.append("m.ts >= ?")
        params.append(since)
    if account:
        where.append("ac.name = ?")
        params.append(account)
    sql = (
        "SELECT m.article_id, m.ts, m.read_count, m.like_count, m.share_count, m.wow_count, "
        "a.title, a.publish_ts, a.url, a.read_count AS current_read, ac.name AS account_name "
        "FROM article_metrics m JOIN articles a ON a.id=m.article_id JOIN accounts ac ON ac.id=a.account_id "
        "WHERE " + " AND ".join(where) + " ORDER BY m.article_id, m.ts, m.id"
    )
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
        pub_where = ["1=1"]
        pub_params: list[Any] = []
        if since:
            pub_where.append("a.publish_ts >= ?")
            pub_params.append(since)
        if account:
            pub_where.append("ac.name = ?")
            pub_params.append(account)
        pub_rows = conn.execute(
            "SELECT a.id, a.title, a.publish_ts, a.read_count, a.share_count, a.fav_count, a.comment_count, "
            "ac.name AS account_name FROM articles a JOIN accounts ac ON ac.id=a.account_id WHERE "
            + " AND ".join(pub_where) + " ORDER BY a.publish_ts",
            pub_params,
        ).fetchall()
        pub_rows = [dict(r) for r in pub_rows]
    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[int(r["article_id"])].append(dict(r))

    items: list[dict[str, Any]] = []
    total_growth = 0
    rates: list[float] = []
    multi = 0
    for aid, snaps in grouped.items():
        by_ts: dict[int, dict[str, Any]] = {}
        for s in snaps:
            by_ts[int(s["ts"])] = s
        points = [by_ts[t] for t in sorted(by_ts)]
        if len(points) < 2:
            continue
        multi += 1
        first, last = points[0], points[-1]
        first_read = int(first.get("read_count") or 0)
        last_read = int(last.get("read_count") or 0)
        growth = last_read - first_read
        rate = round(growth / first_read * 100, 2) if first_read > 0 else None
        total_growth += growth
        if rate is not None:
            rates.append(rate)
        series = []
        prev = None
        for p in points:
            rd = int(p.get("read_count") or 0)
            series.append({
                "ts": int(p["ts"]), "time": _fmt(p["ts"]), "read_count": rd,
                "delta": (rd - prev) if prev is not None else 0,
                "share_count": int(p.get("share_count") or 0), "like_count": int(p.get("like_count") or 0),
            })
            prev = rd
        # Milestones relative to publish time (closest snapshot after 1h / 6h / 24h / 72h).
        pub_ts = int(points[0].get("publish_ts") or 0)
        milestones: dict[str, Any] = {}
        if pub_ts:
            for label, hours in (("h1", 1), ("h6", 6), ("h24", 24), ("h72", 72)):
                hit = next((p for p in points if int(p["ts"]) - pub_ts >= hours * 3600), None)
                milestones[label] = int(hit["read_count"]) if hit else None
        last_ts = int(points[-1]["ts"])
        older = [p for p in points if last_ts - int(p["ts"]) >= 86400]
        last_24h = (last_read - int(older[-1]["read_count"] or 0)) if older else None
        items.append({
            "article_id": aid, "title": points[0].get("title", ""),
            "account_name": points[0].get("account_name", ""), "url": points[0].get("url", ""),
            "publish_time": _fmt(points[0].get("publish_ts")),
            "first_read": first_read, "last_read": last_read, "growth": growth,
            "growth_rate": rate, "snapshots": len(points), "series": series,
            "first_time": _fmt(first["ts"]), "last_time": _fmt(last["ts"]),
            "milestones": milestones, "last_24h_growth": last_24h,
        })

    items.sort(key=lambda x: ((x["growth_rate"] if x["growth_rate"] is not None else -10**9), x["growth"]), reverse=True)

    # 发文表现趋势：按发布日期统计当天发布的文章数与其累计阅读（注意：不是当天新增阅读）。
    pub_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in pub_rows:
        pub_map[time.strftime("%Y-%m-%d", time.localtime(int(r["publish_ts"] or 0)))].append(dict(r))
    publish_daily = []
    for day in sorted(pub_map):
        rows_day = pub_map[day]
        reads = [int(x.get("read_count") or 0) for x in rows_day]
        publish_daily.append({
            "day": day, "count": len(rows_day), "read_sum": sum(reads),
            "median_read": round(float(_median(reads) or 0), 1),
        })

    # 实际阅读增长趋势：按采样日期汇总当天各文章最新快照阅读，并计算相对上一采样日的增量。
    day_latest: dict[str, dict[int, int]] = defaultdict(dict)
    for aid, snaps in grouped.items():
        for s in snaps:
            day = time.strftime("%Y-%m-%d", time.localtime(int(s["ts"])))
            day_latest[day][aid] = max(day_latest[day].get(aid, 0), int(s.get("read_count") or 0))
    actual_daily = []
    prev_day_reads: dict[int, int] = {}
    for day in sorted(day_latest):
        reads_today = day_latest[day]
        delta_sum = 0
        compared = 0
        for aid, rd in reads_today.items():
            if aid in prev_day_reads:
                delta_sum += rd - prev_day_reads[aid]
                compared += 1
        actual_daily.append({
            "day": day, "articles": len(reads_today), "read_sum": sum(reads_today.values()),
            "delta_sum": delta_sum if compared else None, "compared": compared,
        })
        for aid, rd in reads_today.items():
            prev_day_reads[aid] = rd

    has_comparable = multi > 0
    summary = {
        "tracked_articles": len(grouped),
        "multi_snapshot_articles": multi,
        "snapshots": len(rows),
        "total_growth": total_growth if has_comparable else None,
        "avg_growth_rate": round(sum(rates) / len(rates), 2) if rates else None,
        "has_comparable": has_comparable,
        "publish_articles": len(pub_rows),
        "publish_read_sum": sum(int(r.get("read_count") or 0) for r in pub_rows),
        "actual_days": len(actual_daily),
        "criteria": (
            "「发文表现」按文章发布日期统计当天发布文章的累计阅读（不是当天新增阅读）；"
            "「实际阅读增长」按每次刷新互动数据的采样日期，计算同一文章相邻快照的阅读增量。"
            "同一篇文章至少 2 次快照才进入增长排行；没有可比数据时增长率显示「—」。"
        ),
    }
    return {
        "summary": summary, "items": items[: max(1, min(limit, 100))],
        "publish_daily": publish_daily, "actual_daily": actual_daily, "daily": actual_daily,
        "params": {"days": days, "account": account},
    }


# ---------------------------------------------------------------------------
# 4) 分享率分析
# ---------------------------------------------------------------------------
def share_report(*, days: int = 0, account: str = "", min_read: int = 100, limit: int = 30) -> dict[str, Any]:
    base = _baseline()
    all_items = [_enrich(a, base) for a in _fetch_articles(days=days, account=account) if int(a.get("read_count") or 0) > 0]
    threshold = max(1, int(min_read))
    sample = [x for x in all_items if x["read_count"] >= threshold]

    total_read = sum(x["read_count"] for x in all_items)
    total_share = sum(x["share_count"] for x in all_items)
    total_like = sum(x["like_count"] for x in all_items)
    total_wow = sum(x["wow_count"] for x in all_items)
    total_fav = sum(x["fav_count"] for x in all_items)
    total_comment = sum(x["comment_count"] for x in all_items)
    sample_read = sum(x["read_count"] for x in sample)
    sample_share = sum(x["share_count"] for x in sample)
    rate = lambda num: round(num / total_read * 100, 3) if total_read else 0.0  # noqa: E731

    account_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in all_items:
        account_groups[x["account_name"]].append(x)
    accounts = []
    for name, rows in account_groups.items():
        rd = sum(x["read_count"] for x in rows)
        sh = sum(x["share_count"] for x in rows)
        accounts.append({
            "account_name": name, "article_count": len(rows), "read_sum": rd, "share_sum": sh,
            "share_rate": round(sh / rd * 100, 2) if rd else 0,
            "avg_article_share_rate": round(sum(x["share_rate"] for x in rows) / len(rows), 2) if rows else 0,
            "avg_read": round(rd / len(rows), 1) if rows else 0,
        })
    accounts.sort(key=lambda x: (x["share_rate"], x["share_sum"]), reverse=True)

    buckets_def = [(0, 0.5, "0–0.5%"), (0.5, 1, "0.5–1%"), (1, 2, "1–2%"), (2, 5, "2–5%"), (5, float("inf"), "≥5%")]
    buckets = []
    for lo, hi, label in buckets_def:
        rows = [x for x in sample if lo <= x["share_rate"] < hi]
        buckets.append({"label": label, "count": len(rows), "share_sum": sum(x["share_count"] for x in rows)})
    level_def = [(0, 1000, "<1000"), (1000, 5000, "1000–5000"), (5000, 20000, "5000–2万"),
                 (20000, 100000, "2万–10万"), (100000, float("inf"), "≥10万")]
    by_level = []
    for lo, hi, label in level_def:
        rows = [x for x in sample if lo <= x["read_count"] < hi]
        rd = sum(x["read_count"] for x in rows)
        sh = sum(x["share_count"] for x in rows)
        by_level.append({
            "label": label, "count": len(rows), "read_sum": rd, "share_sum": sh,
            "share_rate": round(sh / rd * 100, 2) if rd else 0,
            "avg_read": round(rd / len(rows), 1) if rows else 0,
        })
    top_rate = sorted(sample, key=lambda x: (x["share_rate"], x["read_count"]), reverse=True)[:limit]
    top_share = sorted(sample, key=lambda x: (x["share_count"], x["read_count"]), reverse=True)[:limit]
    summary = {
        "article_count": len(all_items), "sample_count": len(sample),
        "total_read": total_read, "total_share": total_share, "share_rate": rate(total_share),
        "total_like": total_like, "like_rate": rate(total_like),
        "total_wow": total_wow, "wow_rate": rate(total_wow),
        "total_fav": total_fav, "fav_rate": rate(total_fav),
        "comment_rate": rate(total_comment),
        "sample_read": sample_read, "sample_share": sample_share,
        "sample_share_rate": round(sample_share / sample_read * 100, 2) if sample_read else 0,
        "min_read": threshold,
        "criteria": (
            f"整体指标（第一行 KPI、各公众号、按量级、分布桶）统计全部 {len(all_items)} 篇有阅读数据的文章，"
            f"分享率 = 分享数 ÷ 阅读数；两个排行榜与分布桶仅统计阅读 ≥ {threshold} 的 {len(sample)} 篇文章以避免小样本失真。"
        ),
    }
    scope = {
        "overall_articles": len(all_items), "overall_read": total_read,
        "rank_sample_articles": len(sample), "rank_sample_read": sample_read,
        "min_read": threshold,
        "notes": [
            f"KPI / 公众号 / 量级 / 分布：全部 {len(all_items)} 篇有阅读数据的文章（合计阅读 {total_read:,}）",
            f"分享率最高 / 分享数最多 / 最小阅读限制：阅读 ≥ {threshold} 的 {len(sample)} 篇（合计阅读 {sample_read:,}）",
        ],
    }
    return {
        "summary": summary, "scope": scope, "accounts": accounts, "top_rate": top_rate, "top_share": top_share,
        "buckets": buckets, "by_read_level": by_level,
        "params": {"days": days, "account": account, "min_read": min_read},
    }


# ---------------------------------------------------------------------------
# 5) 选题研究（本地规则 + 可选大模型增强）
# ---------------------------------------------------------------------------
STOPWORDS = {
    "我们", "你们", "他们", "她们", "大家", "自己", "这个", "那个", "这些", "那些", "什么", "怎么",
    "如何", "为什么", "可以", "可能", "已经", "还是", "就是", "但是", "因为", "所以", "如果", "没有",
    "不是", "一个", "一种", "一些", "以及", "关于", "通过", "进行", "对于", "而且", "或者", "不过",
    "只是", "真的", "现在", "今天", "昨天", "明天", "今年", "去年", "明年", "时候", "问题", "情况",
    "方面", "工作", "生活", "需要", "使用", "成为", "表示", "认为", "发现", "发布", "最新", "消息",
    "视频", "图片", "网友", "评论", "新闻", "报道", "记者", "来源", "编辑", "标题", "全文", "阅读",
    "原文", "公众号", "微信", "文章", "内容", "方式", "方法", "产品", "用户", "市场", "公司", "企业",
    "平台", "数据", "时间", "开始", "继续", "关注", "支持", "回应", "通报", "官方", "今天",
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "have", "has", "you",
    "your", "our", "not", "but", "can", "will", "how", "what", "why", "who", "its", "into", "than",
    "about", "over", "after", "before", "new", "top", "via", "vs",
}
PATTERN_WORDS = [
    "实测", "评测", "测评", "横评", "对比", "教程", "指南", "攻略", "复盘", "案例", "清单", "揭秘",
    "曝光", "回应", "通报", "发布", "最新", "突发", "观点", "深度", "独家", "专访", "访谈", "避坑",
    "技巧", "工具", "免费", "开源", "我用", "教你", "为什么", "如何", "怎么", "真相", "翻车", "爆款",
]
_NUM_RE = re.compile(r"^[\d.%+\-]+$")


def _is_valid_token(token: str) -> bool:
    token = token.strip()
    if len(token) < 2:
        return False
    if _NUM_RE.match(token):
        return False
    low = token.lower()
    if low in STOPWORDS:
        return False
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", token):
        return False
    return True


def _extract_terms(text: str) -> list[str]:
    """Extract candidate terms from a title/digest."""
    text = (text or "").strip()
    if not text:
        return []
    if jieba is not None:
        try:
            import jieba.posseg as pseg

            pairs = [(w.word.strip(), w.flag) for w in pseg.cut(text) if w.word.strip()]
        except Exception:
            pairs = [(t, "x") for t in jieba.cut(text) if t.strip()]
        kept: list[str] = []
        for word, flag in pairs:
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9.+#-]*", word):
                if len(word) >= 2 and word.lower() not in STOPWORDS:
                    kept.append(word)
            elif (flag.startswith("n") or flag in ("vn", "eng", "j", "l")) and _is_valid_token(word):
                kept.append(word)
        terms = list(kept)
        for (a, fa), (b, fb) in zip(pairs, pairs[1:]):
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9.+#-]*", a) and re.fullmatch(r"[A-Za-z][A-Za-z0-9.+#-]*", b):
                if len(a) >= 2 and len(b) >= 2 and a.lower() not in STOPWORDS and b.lower() not in STOPWORDS:
                    terms.append(f"{a} {b}")
        return list(dict.fromkeys(terms))
    terms: list[str] = []
    for w in re.findall(r"[A-Za-z][A-Za-z0-9.+#-]{1,}", text):
        if w.lower() not in STOPWORDS:
            terms.append(w)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in (2, 3, 4):
            for i in range(0, len(run) - n + 1):
                g = run[i:i + n]
                if g not in STOPWORDS:
                    terms.append(g)
    return list(dict.fromkeys(terms))


def topics_report(*, days: int = 0, account: str = "", limit: int = 15, min_count: int = 2) -> dict[str, Any]:
    rows = _fetch_articles(days=days, account=account)
    scored = [r for r in rows if int(r.get("read_count") or 0) > 0]
    if not scored:
        scored = rows
    scored.sort(key=lambda x: (int(x.get("read_count") or 0), int(x.get("publish_ts") or 0)), reverse=True)
    enriched = _enrich_many(scored)
    by_id = {int(x["id"]): x for x in enriched}
    overall_avg = (sum(int(x.get("read_count") or 0) for x in enriched) / len(enriched)) if enriched else 0
    hot_items = [x for x in enriched if x.get("multiple") is not None and x["multiple"] >= HOT_MULTIPLE_MIN]
    hot_ids = {int(x["id"]) for x in hot_items}
    now = int(time.time())
    recent_start = now - 7 * 86400
    prev_start = now - 14 * 86400

    # keyword -> matched articles
    kw_docs: dict[str, dict[str, Any]] = {}
    for art in enriched:
        text = f"{art.get('title') or ''} {art.get('digest') or ''}"
        for term in _extract_terms(text):
            key = term.lower().strip()
            if not key:
                continue
            node = kw_docs.get(key)
            if node is None:
                node = {"keyword": term, "articles": []}
                kw_docs[key] = node
            if all(int(a["id"]) != int(art["id"]) for a in node["articles"]):
                node["articles"].append(art)

    raw_keywords: list[dict[str, Any]] = []
    for key, node in kw_docs.items():
        arts = node["articles"]
        if len(arts) < max(1, int(min_count)):
            continue
        reads = [int(a.get("read_count") or 0) for a in arts]
        avg = sum(reads) / len(reads) if reads else 0
        lift = round(avg / overall_avg, 2) if overall_avg > 0 else 0
        accounts_cover = sorted({a.get("account_name", "") for a in arts if a.get("account_name")})
        multiples = [a["multiple"] for a in arts if a.get("multiple") is not None]
        med_mult = round(float(_median(multiples) or 0), 2) if multiples else None
        hot_count = sum(1 for a in arts if int(a["id"]) in hot_ids)
        recent_arts = [a for a in arts if int(a.get("publish_ts") or 0) >= recent_start]
        prev_arts = [a for a in arts if prev_start <= int(a.get("publish_ts") or 0) < recent_start]
        score = round(avg * (1 + min(max(lift - 1, 0), 5)) * (1 + 0.08 * (len(arts) - 1)) * (1 + min(med_mult or 0, 10) * 0.15), 1)
        raw_keywords.append({
            "keyword": node["keyword"], "count": len(arts), "avg_read": round(avg, 1),
            "max_read": max(reads) if reads else 0, "lift": lift, "hot_count": hot_count,
            "median_multiple": med_mult, "account_count": len(accounts_cover),
            "accounts": accounts_cover[:5],
            "score": score,
            "recent_count": len(recent_arts), "prev_count": len(prev_arts),
            "trend_pct": (round((len(recent_arts) - len(prev_arts)) / len(prev_arts) * 100, 0) if prev_arts else None),
            "sample_titles": [{"id": a["id"], "title": a.get("title", ""), "account_name": a.get("account_name", ""),
                               "read_count": int(a.get("read_count") or 0), "multiple": a.get("multiple")}
                              for a in sorted(arts, key=lambda x: (x.get("multiple") or 0, int(x.get("read_count") or 0)), reverse=True)[:3]],
        })

    # Coverage requirement: when analysing all accounts, a topic must appear in
    # at least 2 articles AND (2 accounts or >= 3 articles); single-account view
    # only needs the minimum article count.
    def _qualified(k: dict[str, Any]) -> bool:
        if k["count"] < max(1, int(min_count)):
            return False
        if account:
            return k["account_count"] >= 1
        return k["account_count"] >= 2 or k["count"] >= 3

    keywords = [k for k in raw_keywords if _qualified(k)]
    keywords.sort(key=lambda x: (x["score"], x["median_multiple"] or 0, x["count"]), reverse=True)
    top_keywords = keywords[: max(1, min(limit, 40))]

    frequent = sorted(keywords, key=lambda x: (x["count"], x["account_count"], x["avg_read"]), reverse=True)[: max(1, min(limit, 15))]
    performance = sorted([k for k in keywords if k["median_multiple"] is not None],
                         key=lambda x: (x["median_multiple"], x["avg_read"], x["count"]), reverse=True)[: max(1, min(limit, 15))]
    rising_raw = [k for k in keywords if k["recent_count"] > 0 and (k["recent_count"] > k["prev_count"] or (k["prev_count"] and k["recent_count"] == k["prev_count"]))]
    rising = sorted(rising_raw, key=lambda x: (x["recent_count"], x["trend_pct"] or 0, x["avg_read"]), reverse=True)[: max(1, min(limit, 15))]

    patterns: list[dict[str, Any]] = []
    for word in PATTERN_WORDS:
        matched = [a for a in enriched if word in (a.get("title") or "")]
        if len(matched) < max(1, int(min_count)):
            continue
        multiples = [a["multiple"] for a in matched if a.get("multiple") is not None]
        avg = sum(int(a.get("read_count") or 0) for a in matched) / len(matched)
        patterns.append({
            "pattern": word, "count": len(matched), "avg_read": round(avg, 1),
            "median_multiple": round(float(_median(multiples) or 0), 2) if multiples else None,
            "hot_count": sum(1 for a in matched if int(a["id"]) in hot_ids),
        })
    patterns.sort(key=lambda x: (x["hot_count"], x["median_multiple"] or 0, x["count"], x["avg_read"]), reverse=True)

    suggestions: list[dict[str, Any]] = []
    used_refs: dict[int, int] = {}
    suggestion_pool = sorted(keywords, key=lambda x: ((x["median_multiple"] or 0), x["score"], x["count"]), reverse=True)
    for kw in suggestion_pool:
        if len(suggestions) >= 6:
            break
        refs = kw["sample_titles"]
        if not refs:
            continue
        top_ref = int(refs[0]["id"])
        if used_refs.get(top_ref, 0) >= 2:
            continue
        used_refs[top_ref] = used_refs.get(top_ref, 0) + 1
        keys = [p["pattern"] for p in patterns if p["pattern"] in "".join(r["title"] for r in refs)]
        pattern_hint = keys[0] if keys else ""
        kw_name = kw["keyword"]
        if pattern_hint in ("实测", "评测", "测评", "横评", "对比", "避坑"):
            angles = [
                f"实测对比：{kw_name} 的真实效果、成本与适用场景",
                f"避坑指南：选 {kw_name} 前最容易被忽略的 3 个问题",
                f"案例复盘：用 {kw_name} 做出结果的完整流程",
            ]
        elif pattern_hint in ("通报", "回应", "曝光", "突发", "最新", "发布", "真相", "翻车"):
            angles = [
                f"热点追踪：{kw_name} 事件的完整时间线与关键细节",
                f"解读：{kw_name} 对普通人和行业意味着什么",
                f"多方观点：围绕 {kw_name} 的争议与后续影响",
            ]
        else:
            angles = [
                f"深度拆解：{kw_name} 到底解决了什么问题",
                f"实操清单：{kw_name} 的 5 个关键步骤与工具",
                f"案例复盘：{kw_name} 做得好的 3 篇文章有什么共同点",
            ]
        why = (
            f"「{kw_name}」出现在 {kw['count']} 篇文章（覆盖 {kw['account_count']} 个公众号），"
            f"平均阅读 {int(kw['avg_read']):,}，是样本整体均值的 {kw['lift']} 倍"
            + (f"，爆款倍数中位数 ×{kw['median_multiple']}" if kw["median_multiple"] is not None else "")
            + (f"，其中 {kw['hot_count']} 篇爆款倍数 ≥ {HOT_MULTIPLE_MIN:g}" if kw["hot_count"] else "")
            + f"；最高一篇阅读 {int(kw['max_read']):,}。"
        )
        suggestions.append({
            "keyword": kw_name, "count": kw["count"], "avg_read": kw["avg_read"], "lift": kw["lift"],
            "account_count": kw["account_count"], "median_multiple": kw["median_multiple"],
            "hot_count": kw["hot_count"], "pattern": pattern_hint, "why": why, "angles": angles,
            "references": refs,
        })

    hot_sorted = sorted(hot_items, key=lambda x: ((x.get("multiple") or 0), x["read_count"]), reverse=True)
    hot_articles = [_article_icon(a) for a in hot_sorted[:12]]
    top_kw = top_keywords[0]["keyword"] if top_keywords else ""
    summary = (
        f"共分析 {len(enriched)} 篇有互动数据的文章，其中 {len(hot_items)} 篇爆款倍数 ≥ {HOT_MULTIPLE_MIN:g}（按账号常态判定，"
        f"不再固定取头部 30%），整体平均阅读 {round(overall_avg):,}。"
        + (f"当前表现最突出的选题关键词是「{top_kw}」。" if top_kw else "暂未发现跨文章复现的选题关键词（关键词至少需出现在 2 篇文章中）。")
    )
    note = (
        "关键词至少出现在 2 篇文章中；分析全部公众号时还需覆盖 2 个公众号或出现 ≥3 次，单次出现的词不再当作“高频词”。"
        "“高频选题”按文章数与账号覆盖排序，“高表现选题”按爆款倍数中位数排序，“上升选题”比较最近 7 天与此前 7 天的发文变化。"
        "本报告由本地规则引擎基于已采集文章的标题/摘要与阅读数据生成，不调用任何外部服务；结论是相关性提示，不代表因果。"
        "可在下方选择接入大模型生成更完整的选题研究报告。"
    )
    return {
        "summary": summary, "note": note, "hot_articles": hot_articles, "keywords": top_keywords,
        "frequent": frequent, "performance": performance, "rising": rising,
        "patterns": patterns[:12], "suggestions": suggestions,
        "stats": {
            "articles": len(enriched), "hot_articles": len(hot_items), "overall_avg_read": round(overall_avg, 1),
            "keywords": len(keywords), "min_count": max(1, int(min_count)),
            "has_read_data": any(int(r.get("read_count") or 0) > 0 for r in rows),
            "hot_criteria": f"爆款倍数 ≥ {HOT_MULTIPLE_MIN:g}",
        },
        "params": {"days": days, "account": account, "min_count": min_count},
    }


# ---------------------------------------------------------------------------
# 6) 公众号画像
# ---------------------------------------------------------------------------
CONTENT_TYPE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("产品测评", ("实测", "评测", "测评", "横评", "对比", "上手", "体验", "开箱")),
    ("工具推荐", ("工具", "神器", "插件", "开源", "网站", "软件", "App", "应用", "推荐", "免费", "收藏", "skill")),
    ("使用教程", ("教程", "指南", "攻略", "怎么", "如何", "步骤", "搭建", "配置", "入门", "教你", "方法")),
    ("新闻热点", ("突发", "官宣", "回应", "通报", "最新", "曝光", "事件", "天塌", "发布")),
    ("行业观点", ("行业", "趋势", "观察", "观点", "思考", "未来", "商业", "市场", "时代", "为什么")),
    ("个人经历", ("我用", "我的", "自己", "经历", "复盘", "故事", "年前", "去年", "当年", "终于")),
    ("商业合作", ("广告", "合作", "赞助", "推广", "品牌", "甲方")),
]


def _classify_content(art: dict[str, Any]) -> str:
    text = f"{art.get('title') or ''} {art.get('digest') or ''}".lower()
    for label, words in CONTENT_TYPE_RULES:
        if any(w.lower() in text for w in words):
            return label
    return "其他"


def _title_style(arts: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(arts)
    if not n:
        return {"articles": 0, "avg_length": 0, "digit_pct": 0, "question_pct": 0,
                "first_person_pct": 0, "exclaim_pct": 0, "patterns": []}
    titles = [str(a.get("title") or "") for a in arts]

    def pct(pred) -> float:
        return round(sum(1 for t in titles if pred(t)) / n * 100, 1)

    patterns = []
    for word in PATTERN_WORDS:
        matched = [a for a in arts if word in (a.get("title") or "")]
        if not matched:
            continue
        multiples = [a["multiple"] for a in matched if a.get("multiple") is not None]
        patterns.append({
            "pattern": word, "count": len(matched),
            "avg_read": round(sum(int(a.get("read_count") or 0) for a in matched) / len(matched), 1),
            "median_multiple": round(float(_median(multiples) or 0), 2) if multiples else None,
        })
    patterns.sort(key=lambda x: (x["median_multiple"] or 0, x["count"]), reverse=True)
    return {
        "articles": n,
        "avg_length": round(sum(len(t) for t in titles) / n, 1),
        "digit_pct": pct(lambda t: bool(re.search(r"\d", t))),
        "question_pct": pct(lambda t: any(w in t for w in ("？", "?", "吗", "怎么", "如何", "为什么", "哪", "谁"))),
        "first_person_pct": pct(lambda t: any(w in t for w in ("我", "自己", "本人"))),
        "exclaim_pct": pct(lambda t: any(w in t for w in ("！", "!", "绝了", "必看", "天塌", "震惊"))),
        "patterns": patterns[:10],
    }


def _week_hour(ts: int) -> tuple[int, int]:
    lt = time.localtime(ts)
    return lt.tm_wday, lt.tm_hour  # Monday=0


def account_profile(account_id: int) -> dict[str, Any] | None:
    accounts = db.list_accounts()
    acc = next((a for a in accounts if int(a["id"]) == int(account_id)), None)
    if not acc:
        return None
    base = _baseline()
    histories = _load_histories()
    rows = [a for a in _fetch_articles(account=acc["name"])]
    arts = [_enrich(a, base, histories) for a in rows]
    tracked = [a for a in arts if a["read_count"] > 0]
    reads = sorted(a["read_count"] for a in tracked)
    total_read = sum(reads)
    total_share = sum(a["share_count"] for a in tracked)
    total_fav = sum(a["fav_count"] for a in tracked)
    total_comment = sum(a["comment_count"] for a in tracked)
    hot_items = [a for a in tracked if a.get("multiple") is not None and a["multiple"] >= HOT_MULTIPLE_MIN]
    best = max(tracked, key=lambda a: a["read_count"]) if tracked else None
    kpis = {
        "articles": len(arts), "tracked": len(tracked),
        "untracked": len(arts) - len(tracked),
        "read_sum": total_read,
        "avg_read": round(total_read / len(tracked), 1) if tracked else 0,
        "median_read": round(float(_median(reads) or 0), 1),
        "share_sum": total_share, "share_rate": _pct(total_share, total_read),
        "fav_rate": _pct(total_fav, total_read),
        "comment_rate": _pct(total_comment, total_read),
        "hot_count": len(hot_items),
        "hot_rate": round(len(hot_items) / len(tracked) * 100, 1) if tracked else 0,
        "best_article": _article_icon(best) if best else None,
        "first_publish": _fmt(min((int(a.get("publish_ts") or 0) for a in arts), default=0)),
        "latest_publish": _fmt(max((int(a.get("publish_ts") or 0) for a in arts), default=0)),
    }

    # ① 账号表现趋势：按发布日期聚合（阅读、中位数、篇数）
    day_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in arts:
        ts = int(a.get("publish_ts") or 0)
        if ts:
            day_map[time.strftime("%Y-%m-%d", time.localtime(ts))].append(a)
    trend = []
    for day in sorted(day_map):
        day_rows = day_map[day]
        r = [x["read_count"] for x in day_rows]
        trend.append({
            "day": day, "count": len(day_rows), "read_sum": sum(r),
            "median_read": round(float(_median(r) or 0), 1),
            "share_rate": _pct(sum(x["share_count"] for x in day_rows), sum(r)),
        })
    # 发文频率
    ts_sorted = sorted(int(a.get("publish_ts") or 0) for a in arts if int(a.get("publish_ts") or 0) > 0)
    freq = {}
    if len(ts_sorted) >= 2:
        span_days = max(1.0, (ts_sorted[-1] - ts_sorted[0]) / 86400)
        gaps = [(b - a) / 86400 for a, b in zip(ts_sorted, ts_sorted[1:]) if b > a]
        freq = {
            "span_days": round(span_days, 1),
            "avg_gap_days": round(sum(gaps) / len(gaps), 1) if gaps else 0,
            "posts_per_week": round(len(ts_sorted) / span_days * 7, 2),
        }

    # ② 发文时间热力图：星期 × 小时
    cells: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for a in arts:
        ts = int(a.get("publish_ts") or 0)
        if ts:
            cells[_week_hour(ts)].append(a)
    heatmap_cells = []
    for w in range(7):
        for h in range(24):
            bucket = cells.get((w, h), [])
            r = [x["read_count"] for x in bucket]
            heatmap_cells.append({
                "weekday": w, "hour": h, "count": len(bucket),
                "read_sum": sum(r),
                "median_read": round(float(_median(r) or 0), 1) if r else 0,
                "share_rate": _pct(sum(x["share_count"] for x in bucket), sum(r)) if r else 0,
            })
    top_slots = sorted([c for c in heatmap_cells if c["count"] >= 2],
                       key=lambda c: (c["median_read"], c["count"]), reverse=True)[:5]
    heatmap = {
        "cells": heatmap_cells, "has_enough_for_inference": len(tracked) >= 10,
        "max_count": max((c["count"] for c in heatmap_cells), default=0),
        "top_slots": top_slots,
        "note": (
            "样本足够（≥10 篇有阅读数据的文章）时可参考高表现时段；样本不足时仅展示发文分布，不宜推断最佳发布时间。"
            if len(tracked) >= 10 else "文章数不足 10 篇，仅展示发文时间分布，暂不推断最佳发布时间。"
        ),
    }

    # ③ 内容类型分布（规则分类）
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in arts:
        groups[_classify_content(a)].append(a)
    content_types = []
    for label, rows_t in groups.items():
        r = [x["read_count"] for x in rows_t if x["read_count"] > 0]
        multiples = [x["multiple"] for x in rows_t if x.get("multiple") is not None]
        content_types.append({
            "label": label, "count": len(rows_t), "avg_read": round(sum(r) / len(r), 1) if r else 0,
            "median_read": round(float(_median(r) or 0), 1) if r else 0,
            "median_multiple": round(float(_median(multiples) or 0), 2) if multiples else None,
            "share_rate": _pct(sum(x["share_count"] for x in rows_t), sum(r)),
            "hot_count": sum(1 for x in rows_t if (x.get("multiple") or 0) >= HOT_MULTIPLE_MIN),
        })
    content_types.sort(key=lambda x: x["count"], reverse=True)

    # ④ 标题风格
    title_style = _title_style(tracked or arts)

    # ⑤ 账号爆款规律
    type_perf = sorted([t for t in content_types if t["count"] > 0],
                       key=lambda t: (t["median_multiple"] or 0, t["avg_read"]), reverse=True)
    hot_patterns = {
        "top_articles": [_article_icon(a) for a in sorted(tracked, key=lambda x: ((x.get("multiple") or 0), x["read_count"]), reverse=True)[:8]],
        "type_performance": type_perf,
        "title_patterns": [p for p in title_style.get("patterns", []) if p["count"] >= 1][:6],
        "observations": _profile_observations(kpis, content_types, title_style, hot_patterns_top=hot_items),
    }

    # ⑥ 对标账号对比（全部账号，原始值 + 0-100 相对得分）
    dims = [
        ("read_perf", "阅读表现", "median_read"),
        ("spread", "传播能力", "share_rate"),
        ("fav", "收藏价值", "fav_rate"),
        ("discuss", "讨论度", "comment_rate"),
        ("stability", "稳定性", "stability"),
        ("hot_rate", "爆款率", "hot_rate"),
    ]
    compare_accounts: list[dict[str, Any]] = []
    for a in accounts:
        a_rows = _enrich_many(_fetch_articles(account=a["name"]))
        a_reads = [x["read_count"] for x in a_rows if x["read_count"] > 0]
        total_r = sum(a_reads)
        mean_r = total_r / len(a_reads) if a_reads else 0
        std_r = statistics.pstdev(a_reads) if len(a_reads) >= 2 else 0
        stability = 1 / (1 + (std_r / mean_r)) if mean_r > 0 else 0.0
        hot_n = sum(1 for x in a_rows if (x.get("multiple") or 0) >= HOT_MULTIPLE_MIN)
        raw = {
            "read_perf": round(float(_median(a_reads) or 0), 1),
            "spread": _pct(sum(x["share_count"] for x in a_rows), total_r),
            "fav": _pct(sum(x["fav_count"] for x in a_rows), total_r),
            "discuss": _pct(sum(x["comment_count"] for x in a_rows), total_r),
            "stability": round(stability * 100, 1),
            "hot_rate": round(hot_n / len(a_reads) * 100, 1) if a_reads else 0,
        }
        compare_accounts.append({"id": a["id"], "name": a["name"], "articles": len(a_rows),
                                 "tracked": len(a_reads), "raw": raw, "is_current": int(a["id"]) == int(account_id)})
    for key, _label, raw_key in dims:
        max_val = max((ca["raw"][key] for ca in compare_accounts), default=0) or 0
        for ca in compare_accounts:
            ca.setdefault("score", {})[key] = round(ca["raw"][key] / max_val * 100, 1) if max_val > 0 else 0

    return {
        "account": {"id": acc["id"], "name": acc["name"], "biz": acc.get("biz", "")},
        "kpis": kpis, "trend": trend, "frequency": freq,
        "heatmap": heatmap, "content_types": content_types,
        "title_style": title_style, "hot_patterns": hot_patterns,
        "compare": {
            "dims": [{"key": k, "label": label} for k, label, _ in dims],
            "accounts": compare_accounts,
        },
        "criteria": "账号画像基于本地已采集文章与互动数据；内容类型为规则分类，时间热力图样本不足时仅供参考。",
    }


def _profile_observations(kpis: dict[str, Any], content_types: list[dict[str, Any]],
                          title_style: dict[str, Any], hot_patterns_top: list[dict[str, Any]]) -> list[str]:
    obs: list[str] = []
    if kpis.get("tracked", 0) == 0:
        obs.append("该账号还没有回填互动数据，暂无法分析表现规律；请先到「互动数据」页刷新文章指标。")
        return obs
    if kpis.get("hot_count", 0) > 0:
        obs.append(f"已回填的 {kpis['tracked']} 篇文章中，有 {kpis['hot_count']} 篇爆款倍数 ≥ {HOT_MULTIPLE_MIN:g}，爆款率 {kpis['hot_rate']}%。")
    else:
        obs.append(f"已回填的 {kpis['tracked']} 篇文章暂未出现爆款倍数 ≥ {HOT_MULTIPLE_MIN:g} 的内容，阅读表现相对稳定。")
    if content_types:
        best_type = max(content_types, key=lambda t: (t["median_multiple"] or 0, t["avg_read"]))
        if best_type.get("count") and (best_type.get("median_multiple") or 0) > 0:
            obs.append(f"内容是「{best_type['label']}」类型的文章表现最好：中位阅读 {int(best_type['median_read']):,}，爆款倍数中位数 ×{best_type['median_multiple']}（{best_type['count']} 篇）。")
    if title_style.get("articles"):
        obs.append(
            f"标题平均 {title_style['avg_length']} 字：含数字 {title_style['digit_pct']}%、含疑问 {title_style['question_pct']}%、"
            f"第一人称 {title_style['first_person_pct']}%、强情绪表达 {title_style['exclaim_pct']}%。"
        )
    if hot_patterns_top:
        top = max(hot_patterns_top, key=lambda x: (x.get("multiple") or 0, x["read_count"]))
        obs.append(f"最高爆款倍数来自《{top.get('title', '')}》（阅读 {int(top.get('read_count') or 0):,}，约 ×{top.get('multiple')}）；仅代表该篇相对账号常态的突破，具体原因需结合选题与传播场景判断。")
    if kpis.get("tracked", 0) < 10:
        obs.append(f"注意：当前仅有 {kpis['tracked']} 篇有阅读数据的文章，样本偏少，以上规律仅作线索参考。")
    return obs


# ---------------------------------------------------------------------------
# 7) 单篇拆解与相似文章（抽屉「数据分析 / 相似文章」）
# ---------------------------------------------------------------------------
def article_insight(article_id: int) -> dict[str, Any] | None:
    art = db.get_article(int(article_id))
    if not art:
        return None
    base = _baseline()
    histories = _load_histories()
    item = _enrich(art, base, histories)
    title = art.get("title") or ""
    text = art.get("content_text") or ""
    terms = _extract_terms(f"{title} {art.get('digest') or ''}")
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()] if text else []

    # 相似文章：共享标题关键词 + 同公众号加权
    all_rows = _fetch_articles()
    scored: list[dict[str, Any]] = []
    for r in all_rows:
        if int(r["id"]) == int(article_id):
            continue
        other_terms = set(t.lower() for t in _extract_terms(f"{r.get('title') or ''} {r.get('digest') or ''}"))
        shared = sorted({t for t in terms if t.lower() in other_terms})
        if not shared:
            continue
        score = len(shared) * 2 + (1.5 if int(r.get("account_id") or 0) == int(art.get("account_id") or 0) else 0)
        scored.append((score, shared, r))
    scored.sort(key=lambda x: (x[0], int(x[2].get("read_count") or 0)), reverse=True)
    similar = []
    for score, shared, r in scored[:8]:
        e = _enrich(r, base, histories)
        similar.append({**_article_icon(e), "shared_terms": shared[:5], "similarity": round(score, 1)})

    comments = db.get_comments(article_id)
    comment_terms: dict[str, int] = defaultdict(int)
    for c in comments:
        for t in _extract_terms(c.get("content") or ""):
            if len(t) >= 2:
                comment_terms[t.lower()] += 1
    comment_topics = sorted(comment_terms.items(), key=lambda kv: kv[1], reverse=True)[:8]

    # 规则化拆解（明确标注为推测）
    observations: list[str] = []
    read = item["read_count"]
    grade = item.get("grade_label") or "样本不足"
    if item.get("multiple") is not None:
        observations.append(
            f"流量表现：阅读 {read:,}，爆款倍数 ×{item['multiple']}（{grade}），对比基线为该号 {item['baseline_count']} 篇可比文章的阅读中位数 {int(item['baseline_read'] or 0):,}"
            + ("；可比样本 <10 篇，可信度较低。" if item.get("confidence") == "low" else "。")
        )
    else:
        observations.append(f"流量表现：阅读 {read:,}，暂无可靠基线计算爆款倍数（样本不足或基线过低）。")
    if item.get("hot_type_labels"):
        observations.append("传播结构：" + "、".join(item["hot_type_labels"]) + f"（分享率 {item['share_rate']}%、收藏率 {item['fav_rate']}%、评论率 {item['comment_rate']}%）。")
    else:
        observations.append("传播结构：各项互动率未达到爆款类型阈值，可重点观察其选题与标题是否值得复用。")
    style = _title_style([item])
    observations.append(
        f"标题结构：{len(title)} 字，"
        + ("含数字；" if style["digit_pct"] else "不含数字；")
        + ("使用疑问句；" if style["question_pct"] else "非疑问句式；")
        + ("第一人称叙述；" if style["first_person_pct"] else "非第一人称；")
        + ("带强情绪表达。" if style["exclaim_pct"] else "情绪表达克制。")
    )
    if text:
        observations.append(
            f"正文：约 {len(text):,} 字、{max(1, len(paragraphs))} 段，预计阅读 {max(1, round(len(text) / 400))} 分钟；开头：「{text[:60].strip()}…」。"
        )
    else:
        observations.append("正文：尚未采集正文（仅元数据），无法分析内容结构与开头。")
    if comments:
        observations.append(f"评论区：已抓取 {len(comments)} 条留言" + (f"，高频诉求词：{'、'.join(k for k, _ in comment_topics[:5])}。" if comment_topics else "。"))
    else:
        observations.append(f"评论区：微信显示留言总数 {item['comment_count']} 条，但本地尚未抓取评论正文；到「互动数据」刷新并勾选「同时抓评论」后可分析真实需求。")
    observations.append(
        "推测（非因果）：这类表现通常与选题时机、标题承诺、内容实用价值或传播动机有关；请结合评论区与同类文章交叉验证，不要把相关性直接当作因果结论。"
    )

    angles = [
        f"同题实测/对比：围绕「{terms[0] if terms else '该主题'}」做一次可复现的实测或横评",
        f"经验复盘：把这篇的传播点改成第一人称踩坑与解决过程",
        f"清单延伸：整理 3–5 个同类工具/案例，形成可直接收藏的清单",
    ]
    return {
        "article": _article_icon(item),
        "insight": {
            "metrics": {
                "read_count": item["read_count"], "multiple": item.get("multiple"),
                "baseline_read": item.get("baseline_read"), "baseline_count": item.get("baseline_count"),
                "confidence": item.get("confidence"), "grade": item.get("grade"), "grade_label": item.get("grade_label"),
                "hot_types": item.get("hot_types", []),
                "share_rate": item["share_rate"], "fav_rate": item["fav_rate"],
                "comment_rate": item["comment_rate"], "like_rate": item["like_rate"], "wow_rate": item["wow_rate"],
                "account_median_read": item.get("account_median_read"),
            },
            "title_style": style,
            "char_count": len(text),
            "paragraph_count": len(paragraphs),
            "reading_minutes": max(1, round(len(text) / 400)) if text else None,
            "opening": text[:120].strip() if text else "",
            "terms": terms[:10],
            "comment_topics": [{"term": k, "count": v} for k, v in comment_topics],
            "observations": observations,
            "angles": angles,
        },
        "similar": similar,
        "disclaimer": "以下内容由本地规则引擎生成，属于相关性推测，不代表因果结论；未使用大模型，也不会联网。",
    }


# ---------------------------------------------------------------------------
# 8) 总览洞察（供首页使用）
# ---------------------------------------------------------------------------
def overview_insights(days: int = 30) -> dict[str, Any]:
    days = max(1, int(days or 30))
    now = int(time.time())
    since = now - days * 86400
    prev_since = now - 2 * days * 86400
    items = _enrich_many(_fetch_articles())
    cur = [x for x in items if int(x.get("publish_ts") or 0) >= since]
    prev = [x for x in items if prev_since <= int(x.get("publish_ts") or 0) < since]

    def stats_of(rows: list[dict[str, Any]]) -> dict[str, Any]:
        reads = [x["read_count"] for x in rows if x["read_count"] > 0]
        total_read = sum(reads)
        share = sum(x["share_count"] for x in rows)
        return {
            "articles": len(rows),
            "read_sum": total_read,
            "median_read": round(float(_median(reads) or 0), 1),
            "share_rate": _pct(share, total_read),
            "hot_count": sum(1 for x in rows if (x.get("multiple") or 0) >= HOT_MULTIPLE_MIN),
            "avg_multiple": round(
                sum(x["multiple"] for x in rows if x.get("multiple") is not None) /
                max(1, sum(1 for x in rows if x.get("multiple") is not None)), 2) if any(x.get("multiple") is not None for x in rows) else None,
        }

    cur_s, prev_s = stats_of(cur), stats_of(prev)
    worth = sorted([x for x in cur if x["read_count"] > 0],
                   key=lambda x: ((x.get("multiple") or 0), x["read_count"]), reverse=True)[:8]
    topics = topics_report(days=days, limit=8)
    hot_topics = []
    for t in (topics.get("frequent") or topics.get("keywords") or [])[:6]:
        hot_topics.append({
            "keyword": t["keyword"], "count": t["count"], "account_count": t.get("account_count", 1),
            "median_multiple": t.get("median_multiple"), "avg_read": t.get("avg_read", 0),
            "trend_pct": t.get("trend_pct"), "recent_count": t.get("recent_count", 0),
        })
    return {
        "days": days,
        "current": cur_s,
        "previous": prev_s,
        "changes": {
            "articles_pct": _change_pct(cur_s["articles"], prev_s["articles"]),
            "read_pct": _change_pct(cur_s["read_sum"], prev_s["read_sum"]),
            "hot_delta": cur_s["hot_count"] - prev_s["hot_count"],
        },
        "worth_articles": [_article_icon(x) for x in worth],
        "hot_topics": hot_topics,
        "criteria": "爆款：爆款倍数 ≥ 3；环比对比上一个等长周期；发文表现按发布时间统计累计阅读。",
    }


# ---------------------------- optional AI ----------------------------
def _mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * len(secret)
    return secret[:4] + "…" + secret[-4:]


def get_ai_config() -> dict[str, Any]:
    base_url = (db.get_config("ai_base_url", "") or os.environ.get("WX_AI_BASE_URL", "") or "https://api.openai.com/v1").strip()
    api_key = (db.get_config("ai_api_key", "") or os.environ.get("WX_AI_API_KEY", "")).strip()
    model = (db.get_config("ai_model", "") or os.environ.get("WX_AI_MODEL", "") or "gpt-4o-mini").strip()
    return {"base_url": base_url, "model": model, "api_key": api_key, "has_key": bool(api_key), "key_hint": _mask(api_key)}


def save_ai_config(*, base_url: str | None = None, model: str | None = None, api_key: str | None = None, clear_key: bool = False) -> dict[str, Any]:
    if base_url is not None:
        db.set_config("ai_base_url", base_url.strip() or "https://api.openai.com/v1")
    if model is not None:
        db.set_config("ai_model", model.strip() or "gpt-4o-mini")
    if clear_key:
        db.set_config("ai_api_key", "")
    elif api_key is not None and api_key.strip():
        db.set_config("ai_api_key", api_key.strip())
    cfg = get_ai_config()
    return {"base_url": cfg["base_url"], "model": cfg["model"], "has_key": cfg["has_key"], "key_hint": cfg["key_hint"]}


def _build_ai_prompt(report: dict[str, Any]) -> str:
    lines = ["你是一位资深的微信公众号内容策略顾问。请基于下面的本地数据分析结果，产出一份可落地的选题研究报告。"]
    lines.append("要求：使用简体中文；给出 4-6 个具体选题方向，每个包含：选题角度、为什么值得做（引用数据）、3 个标题示例、内容大纲（3-5 点）、可参考的本地爆款；最后给出下周执行清单与风险提示。数据中的关联只能表述为相关性，不要当作因果；不要编造数据中没有的数字。")
    lines.append("\n## 数据概览")
    lines.append(report.get("summary", ""))
    lines.append("\n## 头部文章（标题 / 公众号 / 阅读 / 爆款倍数 / 分享率%）")
    for a in report.get("hot_articles", [])[:12]:
        lines.append(f"- {a['title']}｜{a['account_name']}｜阅读 {a['read_count']}｜倍数 {a.get('multiple') or '—'}｜分享率 {a['share_rate']}%")
    lines.append("\n## 关键词（关键词 / 出现篇数 / 覆盖账号 / 平均阅读 / 爆款倍数中位数 / 相对均值倍数）")
    for k in report.get("keywords", [])[:16]:
        lines.append(f"- {k['keyword']}｜{k['count']} 篇｜{k.get('account_count', 1)} 个号｜均阅 {k['avg_read']}｜中位倍数 {k.get('median_multiple') or '—'}｜{k['lift']}x")
    lines.append("\n## 标题模式")
    for p in report.get("patterns", [])[:10]:
        lines.append(f"- {p['pattern']}：{p['count']} 篇，均阅 {p['avg_read']}，中位倍数 {p.get('median_multiple') or '—'}")
    if report.get("suggestions"):
        lines.append("\n## 本地规则引擎初步建议")
        for s in report.get("suggestions", [])[:5]:
            lines.append(f"- {s['keyword']}：{s['why']}")
    return "\n".join(lines)


def ai_topic_research(*, days: int = 0, account: str = "", limit: int = 15, extra: str = "") -> dict[str, Any]:
    cfg = get_ai_config()
    if not cfg.get("api_key"):
        raise AIError("还没有配置大模型 API Key。请在「AI 选题研究」页的可选设置中填写兼容 OpenAI 接口的 Base URL、API Key 与模型名称。")
    report = topics_report(days=days, account=account, limit=limit)
    prompt = _build_ai_prompt(report)
    if extra and extra.strip():
        prompt += "\n\n## 额外要求\n" + extra.strip()[:1000]
    base = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base + "/chat/completions"
    payload = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "你擅长微信公众号内容分析与选题策划，回答务实、具体、数据驱动，区分相关性与因果。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "stream": False,
    }
    try:
        with httpx.Client(timeout=90) as client:
            resp = client.post(url, headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}, json=payload)
    except httpx.TimeoutException as exc:
        raise AIError("调用大模型超时（90 秒），请稍后重试或更换更快的模型。") from exc
    except httpx.RequestError as exc:
        raise AIError(f"无法连接大模型接口：{exc.__class__.__name__}，请检查 Base URL 与网络。") from exc
    if resp.status_code >= 400:
        snippet = (resp.text or "")[:300].replace("\n", " ")
        raise AIError(f"大模型接口返回 HTTP {resp.status_code}：{snippet}")
    try:
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
    except Exception as exc:
        raise AIError(f"无法解析大模型响应：{(resp.text or '')[:200]}") from exc
    if not isinstance(text, str) or not text.strip():
        raise AIError("大模型返回了空内容，请重试或更换模型。")
    usage = data.get("usage") if isinstance(data, dict) else None
    return {
        "ok": True, "text": text.strip(), "model": cfg.get("model"),
        "usage": usage or {}, "summary": report.get("summary"), "params": {"days": days, "account": account},
    }
