"""Tests for v0.5.x: hot multiple / grading / types, quadrant, growth separation,
topics qualification, low-baseline pool, account profile, article insight, new API routes
and v0.5.1 site icon / page rename / capture help."""
import os
import tempfile
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if "WX_COLLECTOR_DATA" not in os.environ:
    os.environ["WX_COLLECTOR_DATA"] = tempfile.mkdtemp(prefix="wxc_v05_")

from collector import analytics, config, db  # noqa: E402

db.init_db()


_CREATED: list[int] = []


@pytest.fixture(autouse=True)
def _ensure_db():
    db.init_db()
    _CREATED.clear()
    yield
    for acc_id in list(_CREATED):
        db.delete_account(acc_id)
    _CREATED.clear()


def _account(prefix: str) -> tuple[str, int]:
    name = f"{prefix}-{uuid.uuid4().hex[:6]}"
    acc = db.upsert_account(name, "Mz" + uuid.uuid4().hex[:8])
    _CREATED.append(acc)
    return name, acc


def _add(acc: int, title: str, read: int, ts: int, *, idx: str = "1", share: int = 0,
         fav: int = 0, like: int = 0, wow: int = 0, comment: int = 0, content: str = "") -> int:
    url = "https://mp.weixin.qq.com/s/v05-" + uuid.uuid4().hex[:8]
    aid = db.save_article({
        "account_id": acc, "title": title, "url": url, "url_hash": db.hash_url(url),
        "publish_ts": ts, "read_count": read, "share_count": share, "fav_count": fav,
        "like_count": like, "wow_count": wow, "comment_count": comment,
        "content_text": content or title, "digest": title, "idx": idx,
    })
    return aid


def _baseline(acc: int, reads: list[int], start_ts: int, *, title_prefix: str = "日常更新") -> None:
    for i, rd in enumerate(reads):
        _add(acc, f"{title_prefix} 第{i + 1}期", rd, start_ts + i * 86400)


def test_hot_multiple_grades_types_and_confidence():
    now = int(time.time())
    base = now - 15 * 86400
    name, acc = _account("倍数口径")
    reads = [100, 110, 90, 120, 95, 105, 115, 85, 100, 110, 90, 100]  # median 100
    _baseline(acc, reads, base)
    test_ts = now - 3600
    super_id = _add(acc, "xyloq 浏览器插件深度实测：3 个技巧值得收藏！", 2500, test_ts,
                    share=120, fav=60, comment=30, like=50, wow=40,
                    content="实测发现这是一个很好用的工具。\n\n第二段继续讲具体用法和对比结果。")
    _add(acc, "xyloq 浏览器插件使用指南", 1200, test_ts)
    _add(acc, "普通爆款文章", 500, test_ts)
    _add(acc, "潜力爆款文章", 300, test_ts)
    _add(acc, "高于常态文章", 100, test_ts)
    _add(acc, "低于常态文章", 50, test_ts)

    hot = analytics.hot_report(account=name, sort="multiple")
    items = hot["items"]
    by_title = {x["title"]: x for x in items}
    assert hot["summary"]["sample"] == 18
    s = by_title["xyloq 浏览器插件深度实测：3 个技巧值得收藏！"]
    assert s["id"] == super_id
    assert s["multiple"] == 25.0 and s["grade"] == "super" and s["grade_label"] == "超级爆款"
    assert s["baseline_read"] == 100.0 and s["baseline_count"] == 12
    assert s["baseline_position"] == "头条" and s["baseline_scope"] == "same_position"
    assert s["confidence"] == "ok"
    assert {t["key"] for t in s["hot_types"]} == {"flow", "spread", "fav", "discuss", "recognize"}
    assert set(s["hot_type_labels"]) == {"流量型", "传播型", "收藏型", "讨论型", "认同型"}
    assert s["share_rate"] == 4.8 and s["fav_rate"] == 2.4 and s["comment_rate"] == 1.2

    expected = {
        "xyloq 浏览器插件使用指南": ("big", "大爆款", 12.0),
        "普通爆款文章": ("hot", "爆款", 5.0),
        "潜力爆款文章": ("potential", "潜力爆款", 3.0),
        "高于常态文章": ("above", "高于常态", 1.0),
        "低于常态文章": ("below", "低于常态", 0.5),
    }
    for title, (grade, label, mult) in expected.items():
        it = by_title[title]
        assert it["grade"] == grade and it["grade_label"] == label and it["multiple"] == mult, title

    assert [x["multiple"] for x in items[:4]] == [25.0, 12.0, 5.0, 3.0]
    assert hot["summary"]["hot_count"] == 4 and hot["summary"]["super_count"] == 1
    gc = hot["summary"]["grade_counts"]
    assert gc["超级爆款"] == 1 and gc["大爆款"] == 1 and gc["爆款"] == 1
    assert gc["潜力爆款"] == 1 and gc["样本不足"] == 0
    assert gc["高于常态"] >= 1 and gc["低于常态"] >= 1
    assert sum(gc.values()) == 18
    assert hot["summary"]["type_counts"]["流量型"] >= 4
    assert "爆款倍数" in hot["summary"]["criteria"]

    filtered = analytics.hot_report(account=name, min_multiple=10)
    assert sorted(x["id"] for x in filtered["items"]) == sorted([super_id, by_title["xyloq 浏览器插件使用指南"]["id"]])
    assert analytics.hot_report(account=name, sort="hot")["items"][0]["id"] == super_id
    assert analytics.hot_report(account=name, sort="read")["items"][0]["id"] == super_id

    db.delete_account(acc)


def test_low_baseline_and_low_confidence():
    now = int(time.time())
    base = now - 15 * 86400
    ts = now - 3600

    # Baseline read median 20 < 50 → multiple not computed.
    name_b, acc_b = _account("低基线")
    _baseline(acc_b, [20, 20, 20, 20], base)
    aid_b = _add(acc_b, "低基线账号的文章", 200, ts)
    hot_b = analytics.hot_report(account=name_b)
    it_b = next(x for x in hot_b["items"] if x["id"] == aid_b)
    assert it_b["multiple"] is None and it_b["confidence"] == "low_base" and it_b["grade"] == "na"

    # Only 6 comparable prior articles → multiple computed but low confidence.
    name_c, acc_c = _account("低可信度")
    _baseline(acc_c, [100] * 6, base)
    aid_c = _add(acc_c, "样本不足十篇的文章", 300, ts)
    hot_c = analytics.hot_report(account=name_c)
    it_c = next(x for x in hot_c["items"] if x["id"] == aid_c)
    assert it_c["multiple"] == 3.0 and it_c["confidence"] == "low" and it_c["grade"] == "potential"
    assert it_c["baseline_count"] == 6 and it_c["baseline_position"] == "头条"

    db.delete_account(acc_b)
    db.delete_account(acc_c)


def test_quadrant_report_axes_medians_and_quadrants():
    now = int(time.time())
    base = now - 15 * 86400
    name, acc = _account("四象限")
    reads = [100, 120, 90, 110, 100, 100, 95, 105, 100, 110, 90, 100]
    for i, rd in enumerate(reads):
        _add(acc, f"四象限基线 第{i + 1}期", rd, base + i * 86400, share=2)
    ts = now - 3600
    _add(acc, "四象限高分文章", 2000, ts, share=100, fav=40, like=50, comment=10)
    _add(acc, "四象限普通文章", 80, ts, share=1)
    _add(acc, "四象限高阅读低分享", 1500, ts, share=2)

    q = analytics.quadrant_report(x="read", y="share_rate", account=name)
    assert q["sample"] == 15 and len(q["points"]) == 15
    assert q["axes"]["x"]["key"] == "read" and q["axes"]["x"]["log"] is True
    assert q["axes"]["y"]["key"] == "share_rate" and q["axes"]["y"]["log"] is False
    assert sum(q["quadrants"].values()) == 15
    assert q["medians"]["x"] > 0 and q["medians"]["y"] > 0
    assert set(q["quadrant_labels"]) == {"star", "spread", "reach", "normal"}
    assert q["accounts"] and q["accounts"][0]["name"] == name
    for pt in q["points"]:
        assert pt["quadrant"] in q["quadrants"]
        assert pt["x"] == pt["read_count"] and pt["y"] == pt["share_rate"]
        assert pt["bubble_size"] == pt["fav_count"]
        assert pt["color"].startswith("var(--chart-")
    assert any(p["quadrant"] == "star" for p in q["points"])

    q2 = analytics.quadrant_report(x="multiple", y="fav_rate", account=name, min_read=500)
    assert q2["axes"]["x"]["key"] == "multiple" and q2["axes"]["y"]["key"] == "fav_rate"
    assert q2["sample"] == 2
    assert all(p["read_count"] >= 500 for p in q2["points"])
    assert all(p["x"] == p["multiple"] for p in q2["points"])

    db.delete_account(acc)


def test_growth_publish_vs_actual_and_none_handling():
    now = int(time.time())

    # No article with multiple snapshots → growth is None, never 0.
    name_d, acc_d = _account("无增长")
    _add(acc_d, "只有一次快照的文章", 300, now - 3600)
    g0 = analytics.growth_report(account=name_d)
    assert g0["summary"]["has_comparable"] is False
    assert g0["summary"]["total_growth"] is None and g0["summary"]["avg_growth_rate"] is None
    # An article without snapshot rows is not "tracked", but still appears in publish trend.
    assert g0["summary"]["tracked_articles"] == 0 and g0["summary"]["multi_snapshot_articles"] == 0
    assert g0["summary"]["snapshots"] == 0
    assert g0["publish_daily"] and g0["publish_daily"][-1]["count"] >= 1
    assert g0["publish_daily"][-1]["read_sum"] == 300
    assert g0["actual_daily"] == []
    assert g0["items"] == []
    assert "发文表现" in g0["summary"]["criteria"] and "实际阅读增长" in g0["summary"]["criteria"]

    # Same article snapshotted 3 times → milestones + last 24h growth.
    name_m, acc_m = _account("多次快照")
    pub = now - 30 * 3600
    aid = _add(acc_m, "多次快照文章", 50, pub)
    db.save_metrics(aid, {"read_count": 100, "share_count": 5}, source="test", ts=pub + 2 * 3600)
    db.save_metrics(aid, {"read_count": 300, "share_count": 10}, source="test", ts=pub + 8 * 3600)
    db.save_metrics(aid, {"read_count": 800, "share_count": 20}, source="test", ts=pub + 30 * 3600)
    g1 = analytics.growth_report(account=name_m)
    assert g1["summary"]["multi_snapshot_articles"] == 1
    assert g1["summary"]["total_growth"] == 700
    assert g1["summary"]["avg_growth_rate"] == 700.0
    it = g1["items"][0]
    assert it["article_id"] == aid and it["snapshots"] == 3
    assert it["first_read"] == 100 and it["last_read"] == 800 and it["growth"] == 700
    assert it["milestones"] == {"h1": 100, "h6": 300, "h24": 800, "h72": None}
    assert it["last_24h_growth"] == 700
    assert [s["delta"] for s in it["series"]] == [0, 200, 500]

    # Snapshots on two consecutive local calendar days → actual delta computed.
    name_a, acc_a = _account("实际增量")
    lt = time.localtime(now)
    today0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    pub2 = today0 - 7200
    aid2 = _add(acc_a, "跨日快照文章", 80, pub2)
    db.save_metrics(aid2, {"read_count": 100}, source="test", ts=today0 - 3600)
    db.save_metrics(aid2, {"read_count": 260}, source="test", ts=today0 + 120)
    g2 = analytics.growth_report(account=name_a)
    last_day = g2["actual_daily"][-1]
    assert last_day["delta_sum"] == 160 and last_day["compared"] == 1
    assert g2["items"][0]["growth"] == 160 and g2["items"][0]["growth_rate"] == 160.0
    assert g2["publish_daily"][0]["read_sum"] == 260

    db.delete_account(acc_d)
    db.delete_account(acc_m)
    db.delete_account(acc_a)


def test_topics_min_count_and_account_coverage():
    now = int(time.time())
    n1, a1 = _account("选题甲")
    n2, a2 = _account("选题乙")
    n3, a3 = _account("选题丙")
    _add(a1, "xyloq 深度评测上篇", 500, now - 4 * 86400)
    _add(a1, "xyloq 深度评测下篇", 400, now - 3 * 86400)
    _add(a2, "xyloq 新手指南", 200, now - 2 * 86400)
    _add(a3, "qwertyz 观点一", 300, now - 5 * 86400)
    _add(a3, "qwertyz 观点二", 300, now - 4 * 86400)
    _add(a3, "soloq 只出现一次的词", 100, now - 86400)

    all_t = analytics.topics_report(days=30, min_count=2)
    kws_all = {k["keyword"].lower(): k for k in all_t["keywords"]}
    assert "xyloq" in kws_all
    assert kws_all["xyloq"]["count"] >= 3 and kws_all["xyloq"]["account_count"] >= 2
    # Appears twice in a single account → excluded in the all-accounts view.
    assert "qwertyz" not in kws_all
    assert "soloq" not in kws_all
    st = all_t["stats"]
    assert st["min_count"] == 2 and "≥ 3" in st["hot_criteria"]
    assert isinstance(all_t["frequent"], list) and isinstance(all_t["performance"], list) and isinstance(all_t["rising"], list)
    assert all(p["count"] >= 2 for p in all_t["patterns"])
    assert all(x["multiple"] is not None and x["multiple"] >= 3 for x in all_t["hot_articles"])
    for k in all_t["keywords"]:
        assert k["count"] >= 2
        assert k["account_count"] >= 2 or k["count"] >= 3
        assert {"median_multiple", "recent_count", "prev_count", "trend_pct", "accounts"} <= set(k)

    t3 = analytics.topics_report(days=30, account=n3, min_count=2)
    kws_t3 = {k["keyword"].lower() for k in t3["keywords"]}
    assert "qwertyz" in kws_t3
    assert "soloq" not in kws_t3 and "xyloq" not in kws_t3
    assert t3["suggestions"], "qualified keyword should produce a local suggestion"
    assert t3["hot_articles"] == []
    assert t3["stats"]["hot_articles"] == 0

    # Raising min_count excludes the 2-article keywords.
    t3_strict = analytics.topics_report(days=30, account=n3, min_count=3)
    assert "qwertyz" not in {k["keyword"].lower() for k in t3_strict["keywords"]}

    db.delete_account(a1)
    db.delete_account(a2)
    db.delete_account(a3)


def test_small_report_uses_median_filters_and_dedupe():
    now = int(time.time())
    base = now - 15 * 86400
    ts = now - 2 * 3600
    n1, a1 = _account("低基线甲")
    n2, a2 = _account("低基线乙")
    _baseline(a1, [200] * 10, base, title_prefix="甲日常")
    _baseline(a2, [100] * 10, base, title_prefix="乙日常")
    title = "重复转载的同名爆款文章 qwerty"
    hit1 = _add(a1, title, 1000, ts, share=20)   # ×5, share rate 2%
    hit2 = _add(a2, title, 900, ts, share=54)    # ×9, share rate 6%

    deduped = analytics.small_report(max_avg_read=5000, min_multiple=2, min_read=100, dedupe=True)
    same_title = [x for x in deduped["items"] if x["title"] == title]
    assert len(same_title) == 1 and same_title[0]["id"] == hit2 and same_title[0]["multiple"] == 9.0
    assert same_title[0]["account_median_read"] == 100.0

    raw = analytics.small_report(max_avg_read=5000, min_multiple=2, min_read=100, dedupe=False)
    assert sorted(x["id"] for x in raw["items"] if x["title"] == title) == sorted([hit1, hit2])

    filtered = analytics.small_report(max_avg_read=5000, min_multiple=2, min_read=100,
                                      min_share_rate=5, dedupe=False)
    assert [x["id"] for x in filtered["items"] if x["title"] == title] == [hit2]

    pool = {p["account_id"]: p for p in deduped["pool"]}
    assert pool[a1]["median_read"] == 200.0 and pool[a2]["median_read"] == 100.0
    assert pool[a1]["confidence"] == "ok" and pool[a1]["low_baseline"] is True
    assert "低阅读基线账号" in deduped["summary"]["criteria"]
    assert deduped["summary"]["pool_accounts"] >= 2

    # Account sample minimum excludes an account with only 1 article.
    n3, a3 = _account("单篇账号")
    _add(a3, "唯一文章", 500, ts)
    pool3 = {p["account_id"] for p in analytics.small_report(max_avg_read=5000, min_account_articles=2)["pool"]}
    assert a3 not in pool3

    db.delete_account(a1)
    db.delete_account(a2)
    db.delete_account(a3)


def test_account_profile_and_compare():
    now = int(time.time())
    lt = time.localtime(now)
    today0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    base = today0 - 20 * 86400
    name, acc = _account("画像测试号")
    for i in range(12):
        if i < 6:
            title = f"产品实测 {i}：这款工具值得买吗？"
            content = "实测 对比 体验 开箱 这款工具的表现"
            read = 100 + i * 10
            hour = 10
        elif i < 9:
            title = f"新手教程第 {i} 步"
            content = "教程 步骤 配置 搭建"
            read = 80
            hour = 10
        else:
            title = f"我用了三年后的行业观察之{'甲乙丙'[i - 9]}"
            content = "行业 趋势 观点 思考"
            read = [60, 70, 90][i - 9]
            hour = 20
        _add(acc, title, read, base + i * 86400 + hour * 3600, content=content)

    d = analytics.account_profile(acc)
    assert d["account"]["id"] == acc and d["account"]["name"] == name
    k = d["kpis"]
    assert k["articles"] == 12 and k["tracked"] == 12 and k["untracked"] == 0
    assert k["read_sum"] == sum([100, 110, 120, 130, 140, 150, 80, 80, 80, 60, 70, 90])
    assert k["median_read"] == 95.0
    assert k["hot_count"] == 0 and k["hot_rate"] == 0
    assert k["share_rate"] == 0 and k["first_publish"] and k["latest_publish"]

    types = {t["label"]: t for t in d["content_types"]}
    assert types["产品测评"]["count"] == 6 and types["使用教程"]["count"] == 3 and types["行业观点"]["count"] == 3
    assert {"avg_read", "median_read", "median_multiple", "share_rate", "hot_count"} <= set(types["产品测评"])

    ts = d["title_style"]
    assert ts["articles"] == 12
    assert ts["digit_pct"] == 75.0 and ts["question_pct"] == 50.0
    assert ts["first_person_pct"] == 25.0 and ts["exclaim_pct"] == 0.0
    assert ts["avg_length"] > 0 and isinstance(ts["patterns"], list)

    hm = d["heatmap"]
    assert len(hm["cells"]) == 168
    assert sum(c["count"] for c in hm["cells"]) == 12
    assert hm["has_enough_for_inference"] is True
    assert sum(c["count"] for c in hm["cells"] if c["hour"] == 10) == 9
    assert all(0 <= c["weekday"] <= 6 and 0 <= c["hour"] <= 23 for c in hm["cells"])
    assert hm["top_slots"] and {"weekday", "hour", "count", "median_read"} <= set(hm["top_slots"][0])

    freq = d["frequency"]
    assert freq["span_days"] > 0 and freq["posts_per_week"] is not None and freq["avg_gap_days"] is not None
    assert len(d["trend"]) >= 1

    hp = d["hot_patterns"]
    assert len(hp["observations"]) >= 3
    assert any("标题平均" in o for o in hp["observations"])
    assert any("暂时未出现" in o or "暂未出现" in o for o in hp["observations"])
    assert hp["top_articles"] and {"title", "multiple", "grade_label", "hot_type_labels"} <= set(hp["top_articles"][0])
    assert {"type_performance", "title_patterns"} <= set(hp)

    cmp_ = d["compare"]
    dim_keys = [x["key"] for x in cmp_["dims"]]
    assert dim_keys == ["read_perf", "spread", "fav", "discuss", "stability", "hot_rate"]
    current = next(a for a in cmp_["accounts"] if a["is_current"])
    assert current["id"] == acc and current["raw"]["read_perf"] == 95.0
    assert all(0 <= current["score"][k] <= 100 for k in dim_keys)
    assert 0 <= current["raw"]["stability"] <= 100
    assert d["criteria"]

    assert analytics.account_profile(999999) is None
    db.delete_account(acc)


def test_article_insight_and_similar():
    now = int(time.time())
    base = now - 15 * 86400
    name, acc = _account("拆解测试号")
    _baseline(acc, [100] * 10, base)
    _add(acc, "nano 插件使用指南", 300, base + 10 * 86400)
    super_id = _add(
        acc, "nano 插件实测：3 个技巧值得收藏！", 2000, base + 11 * 86400,
        share=100, fav=50, comment=20, like=100, wow=80,
        content="第一段：实测这个插件的核心玩法。\n\n第二段：对比三个同类工具，给出使用建议。\n\n第三段：总结优缺点与适用人群。",
    )
    res = analytics.article_insight(super_id)
    assert res["article"]["id"] == super_id
    ins = res["insight"]
    m = ins["metrics"]
    assert m["multiple"] == 20.0 and m["grade"] == "super" and m["grade_label"] == "超级爆款"
    assert m["baseline_read"] == 100.0 and m["confidence"] == "ok"
    assert set(t["label"] for t in m["hot_types"]) == {"流量型", "传播型", "收藏型", "讨论型", "认同型"}
    assert ins["char_count"] > 0 and ins["paragraph_count"] == 3 and ins["reading_minutes"] >= 1
    assert ins["opening"].startswith("第一段")
    assert ins["terms"] and ins["title_style"]["digit_pct"] == 100.0
    assert len(ins["observations"]) >= 5
    assert any("推测" in o for o in ins["observations"])
    assert any("尚未抓取评论正文" in o for o in ins["observations"])
    assert len(ins["angles"]) == 3
    sim = res["similar"]
    assert sim and any(s["title"] == "nano 插件使用指南" for s in sim)
    first = sim[0]
    assert first["shared_terms"] and first["similarity"] > 0
    assert res["disclaimer"]

    assert analytics.article_insight(999999) is None
    db.delete_account(acc)


def test_overview_insights_cycle_comparison():
    now = int(time.time())
    base = now - 20 * 86400
    name, acc = _account("总览洞察")
    for i in range(10):
        _add(acc, f"历史常态文章 {i}", 100, base + i * 86400)
    _add(acc, "本期超级爆款", 2500, now - 86400, share=100, fav=60)
    before = now - 8 * 86400
    # A previous-window article (8–16 days ago) for cycle comparison.
    _add(acc, "上一周期文章", 500, now - 10 * 86400)

    ins = analytics.overview_insights(days=7)
    assert ins["days"] == 7
    assert {"articles", "read_sum", "median_read", "share_rate", "hot_count", "avg_multiple"} <= set(ins["current"])
    assert {"articles_pct", "read_pct", "hot_delta"} <= set(ins["changes"])
    assert ins["current"]["articles"] >= 1 and ins["previous"]["articles"] >= 1
    assert ins["current"]["hot_count"] >= 1
    assert ins["changes"]["articles_pct"] is not None and ins["changes"]["read_pct"] is not None
    assert ins["worth_articles"] and len(ins["worth_articles"]) <= 8
    assert all("multiple" in w for w in ins["worth_articles"])
    assert isinstance(ins["hot_topics"], list) and ins["criteria"]
    assert before < now

    ins30 = analytics.overview_insights(days=30)
    assert ins30["current"]["articles"] >= ins["current"]["articles"]
    db.delete_account(acc)


def test_v05_api_routes():
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    now = int(time.time())
    base = now - 15 * 86400
    name, acc = _account("接口画像")
    _baseline(acc, [100] * 10, base)
    aid = _add(acc, "接口拆解超级爆款", 2000, base + 11 * 86400, share=100, fav=50)

    r = client.get("/api/stats")
    assert r.status_code == 200
    data = r.json()
    app_info = data["app"]
    assert app_info["version"] == config.APP_VERSION
    assert app_info["author_name"] == "刚刚好知道"
    assert app_info["author_handle"] == "gghzd"
    assert app_info["author_name_en"] == "Gavin"
    assert "刚刚好知道" in app_info["author"]
    ov = data["overview"]
    for key in ("median_read", "share_rate", "fav_rate", "accounts_with_articles",
                "empty_accounts", "comments_fetched", "articles_with_comments"):
        assert key in ov, key
    ins = data["insights"]
    assert {"days", "current", "previous", "changes", "worth_articles", "hot_topics", "criteria"} <= set(ins)

    r = client.get("/api/analytics/hot", params={"min_multiple": 3, "sort": "hot"})
    assert r.status_code == 200
    j = r.json()
    assert j["params"]["min_multiple"] == 3.0 and j["params"]["sort"] == "hot"
    assert all(x["multiple"] is not None and x["multiple"] >= 3 for x in j["items"])
    assert "grade_counts" in j["summary"] and "type_counts" in j["summary"]

    r = client.get("/api/analytics/quadrant", params={"x": "multiple", "y": "fav_rate"})
    assert r.status_code == 200
    q = r.json()
    assert q["axes"]["x"]["key"] == "multiple" and q["axes"]["y"]["key"] == "fav_rate"
    assert q["sample"] == len(q["points"]) and q["accounts"] is not None

    r = client.get("/api/analytics/small", params={
        "min_share_rate": 1, "dedupe": "false", "min_account_articles": 1, "max_avg_read": 5000,
    })
    assert r.status_code == 200
    ps = r.json()["params"]
    assert ps["min_share_rate"] == 1.0 and ps["dedupe"] is False and ps["min_account_articles"] == 1
    assert all(x["share_rate"] >= 1 for x in r.json()["items"])
    assert all("confidence" in p for p in r.json()["pool"])

    r = client.get("/api/analytics/topics", params={"min_count": 3})
    assert r.status_code == 200
    assert r.json()["params"]["min_count"] == 3 and r.json()["stats"]["min_count"] == 3

    r = client.get(f"/api/accounts/{acc}/profile")
    assert r.status_code == 200
    prof = r.json()
    assert prof["account"]["id"] == acc
    assert {"kpis", "trend", "frequency", "heatmap", "content_types",
            "title_style", "hot_patterns", "compare", "criteria"} <= set(prof)
    assert client.get("/api/accounts/999999/profile").status_code == 404

    r = client.get(f"/api/articles/{aid}/insight")
    assert r.status_code == 200
    art = r.json()
    assert {"article", "insight", "similar", "disclaimer"} <= set(art)
    assert art["insight"]["metrics"]["multiple"] == 20.0
    assert client.get("/api/articles/999999/insight").status_code == 404

    items = client.get("/api/accounts").json()["items"]
    row = next(x for x in items if x["id"] == acc)
    for key in ("dated_count", "median_read", "share_rate"):
        assert key in row, key
    assert row["median_read"] == 100.0

    r = client.get("/")
    assert r.status_code == 200
    assert "公众号研究台" in r.text and f"v{config.APP_VERSION}" in r.text and "刚刚好知道" in r.text
    # static assets referenced with a mtime version so a reload picks up changed JS/CSS
    assert "/static/app.js?v=" in r.text and "/static/style.css?v=" in r.text
    assert "no-store" in r.headers.get("cache-control", "")
    # v0.5.1: renamed nav page and P005-branded site icon.
    assert "数据同步" in r.text and "/static/favicon.svg" in r.text and "apple-touch-icon" in r.text
    for asset in ("/static/favicon.svg", "/static/favicon.ico", "/static/apple-touch-icon.png",
                  "/static/site.webmanifest"):
        ar = client.get(asset)
        assert ar.status_code == 200 and len(ar.content) > 100, asset
    # capture help carries platform proxy commands (used by the in-app guide).
    help_proxy = client.get("/api/capture/status").json()["proxy"]
    assert help_proxy.get("proxy_on_cmd") and help_proxy.get("proxy_off_cmd")

    db.delete_account(acc)


def test_articles_list_returns_all_filtered_ids_for_cross_page_select():
    """文章库接口要返回当前筛选下的全部 id（不止本页），供前端跨页全选后批量下载。"""
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    now = int(time.time())
    name, acc = _account("跨页全选")
    ids = [_add(acc, f"跨页文章{i}", 100 + i, now - (4 - i) * 86400) for i in range(5)]

    d = client.get("/api/articles", params={"account": name, "limit": 2, "offset": 0}).json()
    assert d["total"] == 5 and len(d["items"]) == 2 and len(d["ids"]) == 5
    assert d["ids"] == ids[::-1]

    d2 = client.get("/api/articles", params={"account": name, "limit": 2, "offset": 2}).json()
    assert d2["ids"] == d["ids"]

    # 不要求 id 列表的旧调用方（MCP）仍只有 total/items/limit/offset
    assert "ids" not in db.list_articles(account=name, limit=2)

    page = client.get("/").text
    assert "check-all-filtered" in page and "批量下载" in page
    assert "check-all-filtered" in client.get("/static/app.js").text


def test_capture_push_endpoint_requires_token_and_merges_remote_session(monkeypatch):
    """远程（NAS）实例接收本机推送的会话：无开关拒绝、错误口令拒绝、正确口令合并会话与文章 token。"""
    import json as _json
    from fastapi.testclient import TestClient
    import app as app_module
    from collector import session as session_store

    client = TestClient(app_module.app)
    biz = "MzPush" + uuid.uuid4().hex[:6] + "=="
    name = f"远程推送号-{uuid.uuid4().hex[:6]}"
    _CREATED.append(db.upsert_account(name, biz))
    incoming = {
        "cookies": {"wap_sid2": "H", "wxuin": "1"},
        "cookie": "wap_sid2=H; wxuin=1",
        "params": {"pass_ticket": "PT", "key": "K" * 256, "uin": "1", "appmsg_token": "AT"},
        "user_agent": "UA",
        "last_article_url": f"https://mp.weixin.qq.com/s?__biz={biz}&mid=9&idx=1",
        "key_biz": biz,
        "article_tokens": {f"{biz}|9|1": {"token": "T1", "sn": "S1", "captured_at": int(time.time())}},
    }
    try:
        session_store.clear_session()
        monkeypatch.delenv("WX_SYNC_TOKEN", raising=False)
        r = client.post("/api/capture/push", json={"session": incoming})
        assert r.status_code == 403 and "WX_SYNC_TOKEN" in r.json()["detail"]

        monkeypatch.setenv("WX_SYNC_TOKEN", "sync-secret-123")
        r = client.post("/api/capture/push", json={"session": incoming}, headers={"X-Sync-Token": "wrong"})
        assert r.status_code == 403
        r = client.post("/api/capture/push", json={"session": {"cookies": {}, "params": {}}}, headers={"X-Sync-Token": "sync-secret-123"})
        assert r.status_code == 400

        r = client.post("/api/capture/push", json={"session": incoming}, headers={"X-Sync-Token": "sync-secret-123"})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["key_biz"] == biz and name in body["key_account"]
        st = session_store.get_session()
        assert st["params"]["key"] == "K" * 256 and st["params"]["pass_ticket"] == "PT"
        assert st["key_biz"] == biz
        assert st["article_tokens"][f"{biz}|9|1"]["token"] == "T1"
        assert session_store.is_usable()
        # 响应与脱敏配置都不应回显原始 key / 口令
        assert "K" * 64 not in _json.dumps(body, ensure_ascii=False)
    finally:
        session_store.clear_session()


def test_remote_sync_local_config_push_and_dedupe(monkeypatch):
    """本机端：保存配置（口令脱敏）、推送到 /api/capture/push、会话未变时跳过、异步去抖触发。"""
    import threading
    from collector import remote_sync, session as session_store, wechat_metrics

    session_store.clear_session()
    try:
        cfg = remote_sync.save_config("https://nas.example.com/", "tok-123456")
        assert cfg["url"] == "https://nas.example.com" and cfg["enabled"] and cfg["token_set"]
        assert "tok-123456" not in str(cfg) and cfg["token_masked"].startswith("to")
        with pytest.raises(ValueError):
            remote_sync.save_config("ftp://bad.example.com", "x")

        inc = wechat_metrics.extract_session_from_request(
            "GET",
            "https://mp.weixin.qq.com/s?__biz=MzA==&mid=1&idx=1&sn=s1&key=K&pass_ticket=PT&uin=U&appmsg_token=AT",
            {"cookie": "wap_sid2=H; wxuin=1", "user-agent": "UA"},
        )
        session_store.merge_session(inc, source="test")

        calls = []
        done = threading.Event()

        class FakeResp:
            status_code = 200
            text = ""

            def json(self):
                return {"ok": True, "updated_time": "2026-12-27 21:00:00", "key_biz": "MzA==", "key_account": "远程号"}

        def fake_post(url, payload, token, timeout):
            calls.append((url, payload, token))
            done.set()
            return FakeResp()

        monkeypatch.setattr(remote_sync, "_post_json", fake_post)
        res = remote_sync.push_session(force=True)
        assert res["ok"] and "远程号" in res["detail"]
        assert calls[0][0] == "https://nas.example.com/api/capture/push"
        assert calls[0][1]["session"]["params"]["key"] == "K"
        assert calls[0][2] == "tok-123456"
        assert len(calls) == 1

        res2 = remote_sync.push_session(force=False)
        assert res2.get("skipped") and len(calls) == 1

        # 自动路径：抓包助手每处理一个请求就调用，1.5s 去抖后真正发出
        monkeypatch.setattr(remote_sync, "DEBOUNCE_SECONDS", 0.01)
        remote_sync.save_config("https://nas.example.com", "tok-123456")
        calls.clear()
        done.clear()
        remote_sync.maybe_push_session_async()
        assert done.wait(2.0), "异步推送没有触发"
        assert len(calls) == 1
    finally:
        remote_sync.save_config(clear=True)
        session_store.clear_session()


def test_article_library_sort_numeric_filters_and_capture_time():
    """文章库：抓取时间字段、按列排序（含分享率计算列）、阅读等数值区间筛选、分类/标签精确筛选。"""
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    now = int(time.time())
    name, acc = _account("排序筛选")
    db.update_account(acc, category="科技", tags="头部, 日更")
    a1 = _add(acc, "低阅读", 50, now - 3 * 86400, share=5, like=1, fav=2, comment=1)
    a2 = _add(acc, "中阅读", 500, now - 2 * 86400, share=10, like=20, fav=8, comment=3)
    a3 = _add(acc, "高阅读", 5000, now - 86400, share=50, like=30, fav=40, comment=9)
    with db.get_conn() as conn:
        conn.execute("UPDATE articles SET fetched_at=? WHERE id=?", (now - 7200, a1))
        conn.execute("UPDATE articles SET fetched_at=? WHERE id=?", (now - 3600, a2))
        conn.execute("UPDATE articles SET fetched_at=? WHERE id=?", (now - 600, a3))

    def ids(**params):
        params.setdefault("account", name)
        r = client.get("/api/articles", params=params)
        assert r.status_code == 200, r.text
        return [x["id"] for x in r.json()["items"]]

    # 默认仍按发布时间倒序
    assert ids() == [a3, a2, a1]
    # 数值列升 / 降序，且 ids（跨页全选）跟随同一排序
    asc = client.get("/api/articles", params={"account": name, "sort": "read_count", "order": "asc"}).json()
    assert [x["id"] for x in asc["items"]] == [a1, a2, a3] and asc["ids"] == [a1, a2, a3]
    assert ids(sort="read_count", order="desc") == [a3, a2, a1]
    assert ids(sort="like_count", order="desc") == [a3, a2, a1]
    assert ids(sort="fav_count", order="asc") == [a1, a2, a3]
    assert ids(sort="comment_count", order="desc") == [a3, a2, a1]
    # 分享率是计算列：a1=10%、a2=2%、a3=1%
    assert ids(sort="share_rate", order="desc") == [a1, a2, a3]
    # 抓取时间排序与展示字段
    fetched = client.get("/api/articles", params={"account": name, "sort": "fetched_at", "order": "asc"}).json()
    assert [x["id"] for x in fetched["items"]] == [a1, a2, a3]
    assert all(x.get("fetched_time") for x in fetched["items"])
    # 非法排序字段回落到默认的发布时间（仅保留合法方向），不会被拼进 SQL
    assert ids(sort="read_count; DROP TABLE articles", order="asc") == [a1, a2, a3]
    assert ids(sort="read_count; DROP TABLE articles", order="bogus") == [a3, a2, a1]

    # 数值筛选：阅读大于多少 / 区间 / 其他指标下限
    assert ids(min_read=100) == [a3, a2]
    assert ids(min_read=100, max_read=1000) == [a2]
    assert ids(max_read=100) == [a1]
    assert ids(min_like=20) == [a3, a2]
    assert ids(min_share=10, min_fav=8) == [a3, a2]
    assert ids(min_comment=5) == [a3]
    assert ids(min_read=999999) == []

    # 分类 / 标签筛选（标签精确匹配，不能被部分词命中）
    assert ids(category="科技") == [a3, a2, a1]
    assert ids(category="财经") == []
    assert ids(category="__none__") == []
    assert ids(tag="日更") == [a3, a2, a1]
    assert ids(tag="头部") == [a3, a2, a1]
    assert ids(tag="头") == []
    assert ids(tag="日更", min_read=100, sort="read_count", order="desc") == [a3, a2]

    # 文章详情也带抓取时间
    detail = client.get(f"/api/articles/{a1}").json()
    assert detail["fetched_at"] > 0 and detail["fetched_time"]


def test_account_category_and_tags_management():
    """公众号分类 / 标签：PATCH 局部更新、入库规范化、列表返回、前端入口。"""
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    name1, acc1 = _account("标签号一")
    name2, acc2 = _account("标签号二")

    r = client.patch(f"/api/accounts/{acc1}", json={"category": "  科技数码 ", "tags": "头部，日更, 头部 , #爆款"})
    assert r.status_code == 200, r.text
    acc = r.json()["account"]
    assert acc["category"] == "科技数码"
    assert acc["tags"] == ["头部", "日更", "爆款"]

    # 只改标签时不覆盖名称与分类
    r = client.patch(f"/api/accounts/{acc1}", json={"tags": ["对标", "对标", ""]})
    acc = r.json()["account"]
    assert acc["name"] == name1 and acc["category"] == "科技数码" and acc["tags"] == ["对标"]

    # 只改分类时不动标签
    r = client.patch(f"/api/accounts/{acc1}", json={"category": "个人成长"})
    acc = r.json()["account"]
    assert acc["category"] == "个人成长" and acc["tags"] == ["对标"]

    # 重命名仍然可用且不丢分类 / 标签
    r = client.patch(f"/api/accounts/{acc1}", json={"name": name1 + "-改"})
    assert r.status_code == 200, r.text
    acc = r.json()["account"]
    assert acc["name"] == name1 + "-改" and acc["tags"] == ["对标"] and acc["category"] == "个人成长"

    items = client.get("/api/accounts").json()["items"]
    row1 = next(x for x in items if x["id"] == acc1)
    row2 = next(x for x in items if x["id"] == acc2)
    assert row1["category"] == "个人成长" and row1["tags"] == ["对标"]
    assert row2["category"] == "" and row2["tags"] == []

    # 空 payload / 不存在的账号 / 空名称都返回 400
    assert client.patch(f"/api/accounts/{acc1}", json={}).status_code == 400
    assert client.patch("/api/accounts/999999", json={"category": "x"}).status_code == 400
    assert client.patch(f"/api/accounts/{acc1}", json={"name": "   "}).status_code == 400

    # 清空分类与标签
    r = client.patch(f"/api/accounts/{acc1}", json={"category": "", "tags": []})
    assert r.status_code == 200
    assert r.json()["account"]["category"] == "" and r.json()["account"]["tags"] == []

    # 页面与脚本入口
    page = client.get("/").text
    for token in ("acc-tree", "tree-search", "f-tag", "f-min-read", "f-min-like", "acc-meta-mask", "am-category", "am-tags"):
        assert token in page, token
    js = client.get("/static/app.js").text
    for token in ("renderAccountTree", "sortHeader", "openAccMetaModal", "NUM_FILTERS", "data-tree-account"):
        assert token in js, token
