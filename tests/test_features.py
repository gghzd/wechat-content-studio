"""Tests for v0.4 features: task progress, collection options, videos, management and analytics."""
import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if "WX_COLLECTOR_DATA" not in os.environ:
    os.environ["WX_COLLECTOR_DATA"] = tempfile.mkdtemp(prefix="wxc_feat_")

from collector import analytics, db, parser, tasks  # noqa: E402

db.init_db()


@pytest.fixture(autouse=True)
def _ensure_db():
    """test_core's teardown removes the shared temp dir; recreate schema per test."""
    db.init_db()
    yield

VIDEO_PAGE = """<!DOCTYPE html><html><head>
<meta property="og:title" content="含视频的文章">
<meta property="og:image" content="https://mmbiz.qpic.cn/cover.jpg">
<meta name="description" content="摘要">
<meta name="author" content="作者">
</head><body>
<h1 id="activity-name">含视频的文章</h1>
<a id="js_name">视频测试号</a>
<em id="publish_time">2026-01-02 10:00</em>
<div class="rich_media_content" id="js_content">
  <p>这是一段足够长的正文内容，用来验证正文提取和元数据模式下的行为差异。</p>
  <iframe class="video_iframe" data-mpvid="wxv_123456"
    data-src="https://mp.weixin.qq.com/mp/videoplayer?action=get_mp_video_play_url&vid=wxv_123456"
    data-cover="https://mmbiz.qpic.cn/video_cover.jpg"></iframe>
  <video src="https://mpvideo.qpic.cn/example.mp4" poster="//mmbiz.qpic.cn/poster.jpg"></video>
</div>
<script>
var ct = "1767328800";
var biz = "MzVideo==";
</script>
</body></html>"""


def _wait(pred, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(0.02)
    return pred()


# ---------------------------- parser options / videos ----------------------------
def test_parse_article_video_extraction_and_options():
    art = parser.parse_article(VIDEO_PAGE, "https://mp.weixin.qq.com/s/video1")
    assert "正文内容" in art["content_text"]
    assert len(art["videos"]) == 2
    vids = {v["vid"] for v in art["videos"]}
    assert "wxv_123456" in vids
    assert any(v["url"].endswith("example.mp4") for v in art["videos"])
    cover = [v for v in art["videos"] if v["vid"] == "wxv_123456"][0]
    assert cover["cover_url"] == "https://mmbiz.qpic.cn/video_cover.jpg"

    meta_only = parser.parse_article(VIDEO_PAGE, "https://mp.weixin.qq.com/s/video1", include_content=False, fetch_videos=False)
    assert meta_only["content_text"] == "" and meta_only["content_html"] == "" and meta_only["content_md"] == ""
    assert meta_only["videos"] == []
    assert meta_only["title"] == "含视频的文章" and meta_only["account_name"] == "视频测试号"


def test_metadata_only_recollect_does_not_wipe_existing_content():
    acc = db.upsert_account("元数据保留测试号", "MzKeep==")
    url = "https://mp.weixin.qq.com/s/keep-content"
    aid = db.save_article({
        "account_id": acc, "title": "保留正文", "url": url, "url_hash": db.hash_url(url),
        "content_text": "已有正文", "content_md": "已有正文", "content_html": "<p>已有正文</p>",
        "publish_ts": 1700000000, "cover_url": "https://mmbiz.qpic.cn/cover.jpg",
    })
    db.save_article({
        "account_id": acc, "title": "保留正文", "url": url, "url_hash": db.hash_url(url),
        "content_text": "", "content_md": "", "content_html": "", "publish_ts": 0, "cover_url": "",
    })
    row = db.get_article(aid)
    assert row["content_text"] == "已有正文" and row["publish_ts"] == 1700000000
    assert row["cover_url"] == "https://mmbiz.qpic.cn/cover.jpg"
    db.delete_account(acc)


# ---------------------------- videos + account management ----------------------------
def test_videos_and_account_cascade_delete():
    acc = db.upsert_account("删除测试号-" + uuid.uuid4().hex[:6], "MzDel==")
    url = "https://mp.weixin.qq.com/s/del-" + uuid.uuid4().hex[:8]
    aid = db.save_article({"account_id": acc, "title": "待删除文章", "url": url, "url_hash": db.hash_url(url), "content_text": "正文"})
    assert db.save_videos(aid, [{"vid": "wxv_1", "url": "https://mp.weixin.qq.com/mp/videoplayer?vid=wxv_1", "cover_url": "https://mmbiz.qpic.cn/c.jpg"}]) == 1
    # Upsert same video is idempotent.
    assert db.save_videos(aid, [{"vid": "wxv_1", "url": "https://mp.weixin.qq.com/mp/videoplayer?vid=wxv_1", "cover_url": "https://mmbiz.qpic.cn/c2.jpg"}]) == 1
    videos = db.get_videos(aid)
    assert len(videos) == 1 and videos[0]["vid"] == "wxv_1" and videos[0]["cover_url"].endswith("c2.jpg")
    db.save_metrics(aid, {"read_count": 12, "share_count": 3}, source="test", ts=1700000000)
    db.save_comments(aid, [{"comment_id": "c1", "content": "留言", "nick_name": "读者"}])

    new_name = "改名后的测试号-" + uuid.uuid4().hex[:6]
    renamed = db.update_account(acc, new_name)
    assert renamed["name"] == new_name
    with pytest.raises(ValueError):
        db.update_account(999999, "不存在的账号")

    res = db.delete_account(acc)
    assert res == {"deleted_accounts": 1, "deleted_articles": 1}
    assert db.get_article(aid) is None
    assert db.get_videos(aid) == [] and db.get_comments(aid) == []


# ---------------------------- background tasks ----------------------------
def test_task_progress_and_cancel():
    def work(task):
        tid = task["id"]
        tasks.report(tid, done=0, total=2, stage="collect", message="start")
        tasks.report(tid, done=1, total=2, ok=1, stage="collect", current="A")
        tasks.report(tid, done=2, total=2, ok=2, stage="collect", current="B", message="ok")
        return {"value": 42}

    task = tasks.submit("collect", "单测任务", work, total=2)
    snap = _wait(lambda: tasks.snapshot(task["id"]) if tasks.snapshot(task["id"])["status"] == "done" else None)
    assert snap is not None
    assert snap["status"] == "done" and snap["percent"] == 100 and snap["done"] == 2 and snap["ok"] == 2
    assert snap["result"] == {"value": 42}
    assert any(x["id"] == task["id"] for x in tasks.list_tasks(limit=50))

    started = threading.Event()

    def cancellable(task):
        started.set()
        deadline = time.time() + 3
        while time.time() < deadline and not tasks.is_cancelled(task["id"]):
            time.sleep(0.01)
        return {"cancelled": tasks.is_cancelled(task["id"])}

    task2 = tasks.submit("history", "可取消任务", cancellable)
    assert started.wait(1.0)
    tasks.cancel(task2["id"])
    snap2 = _wait(lambda: tasks.snapshot(task2["id"]) if tasks.snapshot(task2["id"])["status"] in ("cancelled", "done") else None)
    assert snap2 is not None and snap2["status"] == "cancelled"
    assert snap2["result"] == {"cancelled": True}

    def failing(task):
        raise RuntimeError("boom")

    task3 = tasks.submit("collect", "失败任务", failing)
    snap3 = _wait(lambda: tasks.snapshot(task3["id"]) if tasks.snapshot(task3["id"])["status"] == "error" else None)
    assert snap3 is not None and snap3["status"] == "error" and "boom" in snap3["error"]


# ---------------------------- analytics reports ----------------------------
def test_analytics_reports():
    name = "分析单测号-" + uuid.uuid4().hex[:6]
    acc = db.upsert_account(name, "MzAn==")
    now_ts = int(time.time())

    def add(title, read, share, like=0, wow=0, fav=0):
        url = "https://mp.weixin.qq.com/s/ana-" + uuid.uuid4().hex[:8]
        return db.save_article({
            "account_id": acc, "title": title, "url": url, "url_hash": db.hash_url(url),
            "publish_ts": now_ts, "read_count": read, "share_count": share, "like_count": like,
            "wow_count": wow, "fav_count": fav, "content_text": title, "digest": title,
        })

    a1 = add("Nano Banana 深度实测与对比", 1000, 100, like=50)
    add("Nano Banana 使用指南", 200, 2)
    add("普通行业观察", 200, 0)
    # Two snapshots for a1 → growth report.
    db.save_metrics(a1, {"read_count": 1000, "share_count": 100}, source="test", ts=now_ts - 3600)
    db.save_metrics(a1, {"read_count": 1500, "share_count": 120}, source="test", ts=now_ts)

    hot = analytics.hot_report(account=name)
    assert hot["summary"]["sample"] == 3
    assert hot["items"][0]["id"] == a1 and hot["items"][0]["ratio"] > 2
    assert hot["items"][0]["hot_score"] > hot["items"][0]["read_count"] * 0.9

    small = analytics.small_report(account=name, max_avg_read=1200, min_multiple=2, min_read=100)
    assert small["summary"]["pool_accounts"] == 1
    assert any(x["id"] == a1 for x in small["items"])
    assert small["items"][0]["ratio"] >= 2

    growth = analytics.growth_report(account=name)
    assert growth["summary"]["multi_snapshot_articles"] == 1
    item = growth["items"][0]
    assert item["article_id"] == a1 and item["growth"] == 500 and item["growth_rate"] == 50.0
    assert len(item["series"]) == 2 and item["series"][1]["delta"] == 500

    share = analytics.share_report(account=name, min_read=100)
    assert share["summary"]["total_share"] == 122
    assert share["summary"]["share_rate"] > 0
    assert share["top_rate"][0]["id"] == a1
    assert sum(b["count"] for b in share["buckets"]) == share["summary"]["sample_count"]

    topics = analytics.topics_report(account=name)
    assert topics["keywords"] and topics["suggestions"]
    kws = " ".join(k["keyword"].lower() for k in topics["keywords"])
    assert "nano" in kws or "banana" in kws or "实测" in kws
    assert any(s["references"] for s in topics["suggestions"])

    db.delete_account(acc)


# ---------------------------- API: tasks + analytics ----------------------------
def test_collect_and_analytics_api(monkeypatch):
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)

    r = client.post("/api/collect", json={"urls": ""})
    assert r.status_code == 400
    r = client.post("/api/history/collect", json={"source": ""})
    assert r.status_code == 400

    captured = {}

    def fake_collect(urls, **kwargs):
        captured.update(kwargs)
        progress = kwargs.get("progress")
        if progress:
            progress({"stage": "collect", "done": 0, "total": 2, "ok": 0, "failed": 0, "current": "", "message": "开始"})
            progress({"stage": "collect", "done": 1, "total": 2, "ok": 1, "failed": 0, "current": "A", "message": ""})
        return [{"url": u, "ok": True, "article": {"id": 1, "title": "A"}} for u in urls]

    monkeypatch.setattr(app_module, "collect_many", fake_collect)
    r = client.post("/api/collect", json={
        "urls": "https://mp.weixin.qq.com/s/aa\nhttps://mp.weixin.qq.com/s/bb",
        "fetch_content": False, "download_images": False, "fetch_videos": False, "expand_albums": False,
    })
    assert r.status_code == 200
    task_id = r.json()["task_id"]
    assert captured["fetch_content"] is False and captured["download_images"] is False and captured["fetch_videos"] is False
    snap = _wait(lambda: (lambda s: s if s["status"] in ("done", "error") else None)(client.get(f"/api/tasks/{task_id}").json()), timeout=3)
    assert snap is not None and snap["status"] == "done"
    assert snap["result"]["ok"] == 2 and snap["percent"] == 100
    assert any(t["id"] == task_id for t in client.get("/api/tasks").json()["items"])
    assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 200
    assert client.get("/api/tasks/not-exist").status_code == 404

    for path in ("/api/analytics/hot", "/api/analytics/small", "/api/analytics/growth",
                 "/api/analytics/share", "/api/analytics/topics"):
        resp = client.get(path)
        assert resp.status_code == 200, path
    assert "summary" in client.get("/api/analytics/topics").json()

    # AI config is local-only and never returns the raw key.
    r = client.post("/api/ai/config", json={"base_url": "https://example.invalid/v1", "model": "demo-model", "api_key": "sk-secret-test-key"})
    assert r.status_code == 200 and r.json()["has_key"] is True
    assert "sk-secret-test-key" not in json.dumps(r.json())
    got = client.get("/api/ai/config").json()
    assert got["has_key"] is True and "sk-secret-test-key" not in json.dumps(got)
    assert client.post("/api/ai/config", json={"clear_key": True}).json()["has_key"] is False

    # Account API create via DB then rename/delete through API.
    acc_name = "接口账号-" + uuid.uuid4().hex[:6]
    acc_id = db.upsert_account(acc_name, "MzApi==")
    url = "https://mp.weixin.qq.com/s/api-" + uuid.uuid4().hex[:8]
    aid = db.save_article({"account_id": acc_id, "title": "接口删除测试", "url": url, "url_hash": db.hash_url(url)})
    r = client.patch(f"/api/accounts/{acc_id}", json={"name": acc_name + "-改"})
    assert r.status_code == 200 and r.json()["account"]["name"].endswith("-改")
    r = client.delete(f"/api/accounts/{acc_id}")
    assert r.status_code == 200 and r.json()["deleted_articles"] == 1
    assert db.get_article(aid) is None
    assert client.delete(f"/api/accounts/{acc_id}").status_code == 404


def _hist_entry(mid: int, ts: int, title: str, idx: int = 1) -> dict:
    return {
        "comm_msg_info": {"datetime": ts, "type": 49},
        "app_msg_ext_info": {
            "title": title,
            "content_url": f"http://mp.weixin.qq.com/s?__biz=MzHistory==&amp;mid={mid}&amp;idx={idx}&amp;sn=sn{mid}",
        },
    }


def test_account_history_paginates_when_can_msg_continue_is_zero():
    """WeChat returns can_msg_continue=0 on every page while next_offset keeps advancing."""
    import httpx
    from collector import account_history, session as session_store

    session_store.merge_session({"cookie": "wap_sid2=H; wxuin=1", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    pages = {
        0: (12, [_hist_entry(4, 1797000000, "第四篇"), _hist_entry(3, 1796000000, "第三篇")]),
        12: (24, [_hist_entry(2, 1795000000, "第二篇")]),
        24: (36, [_hist_entry(1, 1794000000, "第一篇")]),
    }
    seen_offsets = []

    def handler(request: httpx.Request) -> httpx.Response:
        off = int(request.url.params.get("offset", "0"))
        seen_offsets.append(off)
        if off in pages:
            nxt, entries = pages[off]
            body = {"ret": 0, "errmsg": "ok", "msg_count": len(entries), "can_msg_continue": 0,
                    "next_offset": nxt, "general_msg_list": json.dumps({"list": entries})}
        else:
            body = {"ret": 0, "errmsg": "ok", "msg_count": 0, "can_msg_continue": 0,
                    "next_offset": off, "general_msg_list": json.dumps({"list": []})}
        return httpx.Response(200, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = account_history.fetch_account_history("MzHistory==", max_pages=10, delay_range=(0, 0), client=client)
    assert seen_offsets == [0, 12, 24, 36]
    assert res["count"] == 4 and res["pages"] == 4 and res["truncated"] is False
    assert [it["title"] for it in res["items"]] == ["第一篇", "第二篇", "第三篇", "第四篇"]


def test_account_history_stops_when_server_repeats_same_page():
    import httpx
    from collector import account_history, session as session_store

    session_store.merge_session({"cookie": "wap_sid2=H; wxuin=1", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        off = int(request.url.params.get("offset", "0"))
        # Server ignores offset and keeps echoing page 1 with a growing next_offset.
        return httpx.Response(200, json={
            "ret": 0, "errmsg": "ok", "can_msg_continue": 0, "next_offset": off + 10,
            "general_msg_list": json.dumps({"list": [_hist_entry(7, 1797000000, "重复页")]}),
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = account_history.fetch_account_history("MzRepeat==", max_pages=8, delay_range=(0, 0), client=client)
    assert calls["n"] <= 3 and res["count"] == 1 and res["pages"] <= 3
