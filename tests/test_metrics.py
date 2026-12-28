"""Tests for captured-session metrics, comments and proxy ingestion.

Runs against an isolated temp data dir (shared with test_core if both run).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
if "WX_COLLECTOR_DATA" not in os.environ:
    os.environ["WX_COLLECTOR_DATA"] = tempfile.mkdtemp(prefix="wxc_metrics_test_")
sys.path.insert(0, str(ROOT))

from collector import db, parser, session as session_store, wechat_metrics  # noqa: E402
from collector.wechat_metrics import MetricsError, WeChatMetricsClient  # noqa: E402

db.init_db()


@pytest.fixture(autouse=True)
def _ensure_db():
    """test_core's teardown removes the shared temp dir; recreate schema per test."""
    db.init_db()
    session_store.clear_session()
    yield


class FakeResponse:
    def __init__(self, status=200, json_data=None, text=""):
        self.status_code = status
        if json_data is not None:
            self._json = json_data
            self.text = json.dumps(json_data, ensure_ascii=False)
        else:
            self._json = None
            self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


def _save_article(title, url, **extra):
    data = {
        "title": title,
        "account_name": extra.pop("account_name", "指标测试号"),
        "author": "作者",
        "digest": "摘要",
        "url": url,
        "url_hash": db.hash_url(url),
        "publish_ts": 1714465800,
        "content_text": "正文内容" * 10,
        "content_html": "<p>正文</p>",
        "content_md": "正文",
        "source": "url",
    }
    data.update(extra)
    return db.save_article(data)


def test_parse_curl_and_import_session():
    curl = r"""curl 'https://mp.weixin.qq.com/mp/getappmsgext?__biz=MzA1&mid=1001&idx=1&sn=snabc&appmsg_token=123_tok&pass_ticket=PT%2Bx%2Fy&uin=MTIz&key=KEYVALUE&wxtoken=777&devicetype=Windows+10&clientversion=62000000&version=1&f=json' \
  -H 'Cookie: wap_sid2=SIDVALUE; wxuin=12345' \
  -H 'User-Agent: Mozilla/5.0 MicroMessenger' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-raw 'is_only_read=1&req_id=abc'"""
    req = wechat_metrics.parse_curl(curl)
    assert req["method"] == "POST"
    assert "__biz=MzA1" in req["url"] and req["body"] == "is_only_read=1&req_id=abc"
    assert "wap_sid2=SIDVALUE" in req["headers"]["cookie"]

    sess = wechat_metrics.extract_session_from_request(req["method"], req["url"], req["headers"], req["body"])
    assert sess["params"]["appmsg_token"] == "123_tok"
    assert sess["params"]["pass_ticket"] == "PT+x/y"
    assert sess["params"]["key"] == "KEYVALUE"
    assert sess["cookies"]["wap_sid2"] == "SIDVALUE" and sess["cookies"]["wxuin"] == "12345"
    assert sess["seed"]["biz"] == "MzA1" and sess["seed"]["mid"] == "1001" and sess["seed"]["sn"] == "snabc"

    session_store.clear_session()
    assert not session_store.is_usable()
    res = wechat_metrics.import_curl(curl)
    assert res["path"] == "/mp/getappmsgext"
    assert session_store.is_usable()
    st = res["session"]
    assert st["usable"] and st["coverage"]["with_metrics"] >= 0
    # Secrets are masked in the status payload.
    assert st["params"]["pass_ticket"] != "PT+x/y"
    assert "PT+x/y" not in json.dumps(st)
    assert "SIDVALUE" not in json.dumps(st)


def test_parse_raw_http_request_and_missing_fields():
    raw = (
        "GET /mp/getappmsgext?__biz=MzB&mid=2002&idx=2&sn=snB&appmsg_token=tokB HTTP/1.1\n"
        "Host: mp.weixin.qq.com\n"
        "Cookie: wap_sid2=SIDB; wxuin=1\n"
        "User-Agent: MicroMessenger\n\n"
    )
    req = wechat_metrics.parse_curl(raw)
    assert req["method"] == "GET" and req["url"].startswith("https://mp.weixin.qq.com/mp/getappmsgext?__biz=MzB")
    sess = wechat_metrics.extract_session_from_request(req["method"], req["url"], req["headers"], req["body"])
    assert sess["params"]["appmsg_token"] == "tokB" and sess["seed"]["idx"] == "2"
    import_ok = session_store.merge_session(sess, source="test")
    assert import_ok["params"]["appmsg_token"] == "tokB"
    with pytest.raises(MetricsError) as exc:
        wechat_metrics.import_curl("curl https://mp.weixin.qq.com/s/abc -H 'Cookie: foo=bar'")
    assert exc.value.code == "bad_input"
    with pytest.raises(MetricsError):
        wechat_metrics.import_curl("curl https://example.com/s/abc")
    with pytest.raises(MetricsError):
        wechat_metrics.import_curl("")


def test_extract_metrics_shapes():
    legacy = {
        "appmsgstat": {"show": True, "is_login": True, "read_num": 100001, "like_num": 2512, "old_like_num": 800, "real_read_num": 430727},
        "comment_count": 12,
        "reward_total_count": 3,
        "base_resp": {"ret": 0},
    }
    m = wechat_metrics.extract_metrics(legacy)
    # Current WeChat UI: 赞 = old_like_num (800), 推荐/在看 = like_num (2512)
    assert m == {"read_count": 100001, "like_count": 800, "wow_count": 2512, "comment_count": 12, "reward_count": 3}
    assert "share_count" not in m and "fav_count" not in m

    flat = {"read_num": "30", "like_num": 0, "old_like_num": None, "elected_comment_total_cnt": 5, "share_count": 7, "add_to_fav_count": 2}
    assert wechat_metrics.extract_metrics(flat) == {
        "read_count": 30, "like_count": 0, "wow_count": 0, "comment_count": 5, "share_count": 7, "fav_count": 2
    }
    assert wechat_metrics.extract_metrics({"base_resp": {"ret": -1}}) == {}
    assert wechat_metrics.extract_metrics(None) == {}
    assert wechat_metrics.extract_metrics("oops") == {}


def test_extract_comments():
    payload = {
        "elected_comment": [
            {
                "content_id": "c1", "nick_name": "读者甲", "content": "写得好", "like_num": 17,
                "create_time": 1714465900, "is_top": 1,
                "reply_list": [{"content_id": "r1", "nick_name": "作者", "content": "谢谢", "like_num": 2, "create_time": 1714466000}],
            },
            {"content_id": "c2", "nick_name": "读者乙", "content": "学到了", "like_num": 3, "create_time": 1714466100},
            {"content_id": "c3", "content": "", "nick_name": ""},
        ],
        "elected_comment_total_cnt": 42,
        "base_resp": {"ret": 0},
    }
    comments, total = wechat_metrics.extract_comments(payload)
    assert total == 42 and len(comments) == 2
    assert comments[0]["is_top"] == 1 and comments[0]["replies"][0]["content"] == "谢谢"
    assert comments[1]["nick_name"] == "读者乙"
    assert wechat_metrics.extract_comments({}) == ([], None)


PAGE_HTML_TMPL = """<html><head>
<meta property="og:title" content="{title}">
<meta property="og:image" content="https://mmbiz.qpic.cn/cover.jpg">
</head><body>
<h1 id="activity-name">{title}</h1>
<a id="js_name">{account}</a>
<em id="publish_time">2024-05-01 08:30</em>
<div class="rich_media_content" id="js_content"><p>这是抓包入库文章的正文内容，长度足够通过解析校验。</p></div>
<script>
var biz = "{biz}";
var mid = "{mid}";
var idx = "{idx}";
var sn = "{sn}";
var comment_id = '{cid}' || '0';
var read_num = "{read}" * 1;
var like_num = "{like}" * 1;
var old_like_num = "{wow}" * 1;
window.appmsg_token = "{token}" || "";
var msg_daily_idx = "1" || "";
</script></body></html>"""


def _page_html(biz="MzFlow==", mid="555", idx="1", sn="sn555", cid="cid555", token="TOK_PAGE", read=111, like=22, wow=33,
               title="抓包自动入库文章", account="抓包测试号"):
    return PAGE_HTML_TMPL.format(
        biz=biz, mid=mid, idx=idx, sn=sn, cid=cid, token=token, read=read, like=like, wow=wow,
        title=title, account=account,
    )


def test_refresh_article_with_mock_transport():
    url = "https://mp.weixin.qq.com/s?__biz=MzFlow==&mid=555&idx=1&sn=sn555"
    aid = _save_article("流程测试文章", url, biz="MzFlow==", mid="555", idx="1", sn="sn555")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/s":
            assert request.url.params.get("pass_ticket") == "pt"
            assert "wap_sid2=abc" in request.headers.get("cookie", "")
            return httpx.Response(200, text=_page_html(), headers={"content-type": "text/html"})
        if request.url.path == "/mp/getappmsgext":
            # Attempt 1 (POST, token in query) is the happy path.
            assert request.method == "POST"
            assert request.url.params.get("appmsg_token") == "TOK_PAGE"
            body = request.content.decode()
            assert "__biz=MzFlow%3D%3D" in body and "mid=555" in body and "is_only_read=1" in body
            return httpx.Response(200, json={
                "appmsgstat": {"show": True, "read_num": 2345, "like_num": 67, "old_like_num": 89, "real_read_num": 3000},
                "comment_count": 8,
                "base_resp": {"ret": 0, "err_msg": "ok"},
            })
        if request.url.path == "/mp/appmsg_comment":
            assert request.url.params.get("comment_id") == "cid555"
            assert request.url.params.get("appmsgid") == "555"
            assert request.url.params.get("appmsg_token") == "TOK_PAGE"
            return httpx.Response(200, json={
                "elected_comment": [
                    {"content_id": "c1", "nick_name": "读者甲", "content": "写得好", "like_num": 17, "create_time": 1714465900, "is_top": 1,
                     "reply_list": [{"content_id": "r1", "nick_name": "作者", "content": "谢谢", "like_num": 2, "create_time": 1714466000}]},
                    {"content_id": "c2", "nick_name": "读者乙", "content": "学到了", "like_num": 3, "create_time": 1714466100},
                ],
                "elected_comment_total_cnt": 2,
                "base_resp": {"ret": 0},
            })
        return httpx.Response(404)

    session_store.merge_session({
        "cookie": "wap_sid2=abc; wxuin=1",
        "params": {"pass_ticket": "pt", "key": "KEY", "uin": "MTIz", "wxtoken": "777"},
        "user_agent": "MicroMessenger Test",
    }, source="test")
    client = WeChatMetricsClient(transport=httpx.MockTransport(handler))
    res = wechat_metrics.refresh_article(aid, include_comments=True, client=client)
    assert res["ok"] and res["source"] == "getappmsgext"
    assert res["metrics"]["read_count"] == 2345 and res["metrics"]["like_count"] == 89 and res["metrics"]["wow_count"] == 67
    assert res["metrics"]["comment_count"] == 8
    assert res["comment_count"] == 2 and res["saved_comments"] == 2
    art = db.get_article(aid)
    assert art["read_count"] == 2345 and art["like_count"] == 89 and art["wow_count"] == 67
    # getappmsgext reported 8; once comments were actually fetched, the comment API's
    # elected total (2) is treated as the displayed 留言数 and becomes authoritative.
    assert art["comment_count"] == 2 and art["sn"] == "sn555" and art["comment_id"] == "cid555"
    assert art["metrics_updated_at"] > 0 and art["metrics_source"] == "getappmsgext"
    hist = db.get_metrics_history(aid)
    assert len(hist) == 1 and hist[0]["read_count"] == 2345 and hist[0]["comment_count"] == 8
    comments = db.get_comments(aid)
    assert len(comments) == 2 and comments[0]["is_top"] == 1 and comments[0]["replies"][0]["nick_name"] == "作者"
    assert calls[0][1] == "/s"


def test_refresh_page_fallback_when_api_fails():
    url = "https://mp.weixin.qq.com/s?__biz=MzFB==&mid=666&idx=1&sn=sn666"
    aid = _save_article("页面回填测试", url, biz="MzFB==", mid="666", idx="1", sn="sn666")

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/s":
            # Logged-in page: has a token AND numbers rendered into the page.
            return httpx.Response(200, text=_page_html(biz="MzFB==", mid="666", sn="sn666", token="TOK_FB", read=77, like=5, wow=6), headers={"content-type": "text/html"})
        # All getappmsgext attempts fail.
        return httpx.Response(200, json={"base_resp": {"ret": -3, "err_msg": "no session"}})

    session_store.merge_session({"cookie": "wap_sid2=abc", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    client = WeChatMetricsClient(transport=httpx.MockTransport(fallback_handler))
    res = wechat_metrics.refresh_article(aid, include_comments=False, client=client)
    assert res["ok"] and res["source"] == "page"
    assert res["metrics"]["read_count"] == 77 and res["metrics"]["like_count"] == 6 and res["metrics"]["wow_count"] == 5
    assert "warning" in res
    art = db.get_article(aid)
    assert art["read_count"] == 77 and art["metrics_source"] == "page"


def test_refresh_articles_stops_after_repeated_session_expiry():
    ids = []
    for n in range(3):
        url = f"https://mp.weixin.qq.com/s?__biz=MzFD==&mid=70{n}&idx=1&sn=s70{n}"
        ids.append(_save_article(f"批量过期测试{n}", url, biz="MzFD==", mid=str(700 + n), idx="1", sn=f"s70{n}"))

    def expired(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/s":
            return httpx.Response(200, text=_page_html(biz="MzFD==", mid="700", sn="", token="", read=0, like=0, wow=0), headers={"content-type": "text/html"})
        return httpx.Response(200, json={"base_resp": {"ret": -3, "err_msg": "no session"}})

    session_store.merge_session({"cookie": "wap_sid2=abc", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    real_client = wechat_metrics.WeChatMetricsClient
    transport = httpx.MockTransport(expired)

    def factory(*a, **k):
        k["transport"] = transport
        return real_client(*a, **k)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wechat_metrics, "WeChatMetricsClient", factory)
        res = wechat_metrics.refresh_articles(ids, include_comments=False, delay_range=(0, 0))
    assert res["ok"] == 0 and res["failed"] == 3
    codes = [r.get("code") for r in res["results"]]
    assert codes[0] == "session_expired" and codes[1] == "session_expired" and codes[2] == "skipped"


def test_refresh_expired_token_raises():
    url = "https://mp.weixin.qq.com/s?__biz=MzFC==&mid=667&idx=1&sn=sn667"
    aid = _save_article("会话过期测试", url, biz="MzFC==", mid="667", idx="1", sn="sn667")

    def expired_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/s":
            return httpx.Response(200, text=_page_html(biz="MzFC==", mid="667", sn="sn667", token="", read=0, like=0, wow=0), headers={"content-type": "text/html"})
        return httpx.Response(200, json={"base_resp": {"ret": -3, "err_msg": "no session"}})

    session_store.merge_session({"cookie": "wap_sid2=abc", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    client = WeChatMetricsClient(transport=httpx.MockTransport(expired_handler))
    with pytest.raises(MetricsError) as exc:
        wechat_metrics.refresh_article(aid, include_comments=False, client=client)
    assert exc.value.code == "session_expired"
    assert "appmsg_token" in str(exc.value) or "过期" in str(exc.value)


def test_stale_token_omitting_appmsgstat_is_session_expired():
    """Real-world signature of a stale token: HTTP 200, ret=0, but no appmsgstat."""
    url = "https://mp.weixin.qq.com/s?__biz=MzFE==&mid=668&idx=1&sn=sn668"
    aid = _save_article("无 appmsgstat 响应测试", url, biz="MzFE==", mid="668", idx="1", sn="sn668")
    gone = {"advertisement_info": [], "appmsg_album_extinfo": {"next_article_title": "x"}, "base_resp": {"ret": 0}, "sec_control": {"ad_violation_middle_page": 0}}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/s":
            return httpx.Response(200, text=_page_html(biz="MzFE==", mid="668", sn="sn668", token="STALE_TOK", read=0, like=0, wow=0), headers={"content-type": "text/html"})
        return httpx.Response(200, json=gone)

    session_store.merge_session({"cookie": "wap_sid2=abc", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    client = WeChatMetricsClient(transport=httpx.MockTransport(handler))
    with pytest.raises(MetricsError) as exc:
        wechat_metrics.refresh_article(aid, include_comments=False, client=client)
    assert exc.value.code == "session_expired"


def test_proxy_ingest_flow():
    # 1) Article page captured → auto-creates the article and stores the session.
    page_url = "https://mp.weixin.qq.com/s?__biz=MzProxy==&mid=777&idx=1&sn=snx&pass_ticket=pt2&key=key2&uin=uu&wxtoken=777&appmsg_token=TOKX"
    headers = {"cookie": "wap_sid2=SIDX; wxuin=99", "user-agent": "MicroMessenger PC"}
    summary = wechat_metrics.ingest_proxy_response(
        url=page_url, method="GET", request_headers=headers, request_body="",
        response_body=_page_html(biz="MzProxy==", mid="777", sn="snx", cid="cid777", token="TOKX", read=50, like=2, wow=3),
        response_headers={"content-type": "text/html; charset=utf-8"},
    )
    assert summary["handled"] and summary.get("created_article")
    aid = summary["created_article"]
    art = db.get_article(aid)
    assert art["title"] == "抓包自动入库文章" and art["biz"] == "MzProxy==" and art["mid"] == "777"
    assert art["read_count"] == 50 and art["wow_count"] == 2 and art["comment_id"] == "cid777" and art["source"] == "capture"
    assert session_store.is_usable()
    assert session_store.get_session()["params"]["appmsg_token"] == "TOKX"

    # 2) getappmsgext response arrives → metrics are stored against the article.
    m_url = "https://mp.weixin.qq.com/mp/getappmsgext?__biz=MzProxy==&mid=777&idx=1&sn=snx&appmsg_token=TOKX&pass_ticket=pt2&f=json"
    summary2 = wechat_metrics.ingest_proxy_response(
        url=m_url, method="POST", request_headers=headers, request_body="is_only_read=1&req_id=abc",
        response_body=json.dumps({"appmsgstat": {"read_num": 54321, "like_num": 321, "old_like_num": 123}, "comment_count": 45, "base_resp": {"ret": 0}}),
    )
    assert summary2["stored"] and summary2["article_id"] == aid
    art = db.get_article(aid)
    assert art["read_count"] == 54321 and art["like_count"] == 123 and art["wow_count"] == 321 and art["comment_count"] == 45
    assert art["metrics_source"] == "getappmsgext"

    # 3) appmsg_comment response arrives → comments stored.
    c_url = "https://mp.weixin.qq.com/mp/appmsg_comment?action=getcomment&__biz=MzProxy==&appmsgid=777&idx=1&comment_id=cid777&appmsg_token=TOKX&pass_ticket=pt2&f=json"
    summary3 = wechat_metrics.ingest_proxy_response(
        url=c_url, method="GET", request_headers=headers, request_body="",
        response_body=json.dumps({
            "elected_comment": [
                {"content_id": "pc1", "nick_name": "抓包读者", "content": "不错", "like_num": 9, "create_time": 1714466200},
                {"content_id": "pc2", "nick_name": "抓包读者2", "content": "收藏了", "like_num": 1, "create_time": 1714466300},
            ],
            "elected_comment_total_cnt": 9,
            "base_resp": {"ret": 0},
        }),
    )
    assert summary3["stored"] and summary3["saved_comments"] == 2 and summary3["total"] == 9
    assert len(db.get_comments(aid)) == 2
    assert db.get_article(aid)["comment_count"] == 9

    # 4) Metrics for an article not in the library are reported as skipped (session is still saved).
    other = wechat_metrics.ingest_proxy_response(
        url="https://mp.weixin.qq.com/mp/getappmsgext?__biz=MzOther==&mid=999&idx=1&sn=o&appmsg_token=t",
        method="POST", request_headers=headers, request_body="is_only_read=1",
        response_body=json.dumps({"appmsgstat": {"read_num": 1}}),
    )
    assert other["stored"] is False and other["reason"] == "article_not_in_library"
    # Non-WeChat hosts are ignored.
    assert wechat_metrics.ingest_proxy_response(url="https://example.com/mp/getappmsgext", response_body="{}")["handled"] is False


def test_capture_api(monkeypatch):
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    session_store.clear_session()
    r = client.get("/api/capture/status")
    assert r.status_code == 200 and r.json()["session"]["usable"] is False
    assert r.json()["proxy"]["port"] == 8899

    url0 = "https://mp.weixin.qq.com/s?__biz=MzAPI==&mid=888&idx=1&sn=s888"
    aid = _save_article("接口刷新测试", url0, biz="MzAPI==", mid="888", idx="1", sn="s888")
    r = client.post("/api/metrics/refresh", json={"all": True, "limit": 5})
    assert r.status_code == 400 and "会话" in r.json()["detail"]

    curl = (
        "curl 'https://mp.weixin.qq.com/s?__biz=MzAPI==&mid=888&idx=1&sn=s888&pass_ticket=PTAPI&key=KEYAPI&uin=UU&appmsg_token=TOKAPI' "
        "-H 'Cookie: wap_sid2=SIDAPI; wxuin=1'"
    )
    r = client.post("/api/capture/import", json={"curl": curl})
    assert r.status_code == 200
    body = r.json()
    assert body["session"]["usable"] is True
    assert "PTAPI" not in json.dumps(body) and "SIDAPI" not in json.dumps(body)

    captured = {}

    def fake_refresh(ids, include_comments=False):
        captured["ids"] = ids
        captured["comments"] = include_comments
        return {"total": len(ids), "ok": len(ids), "failed": 0, "results": [{"ok": True, "article_id": i} for i in ids], "session": session_store.status()}

    monkeypatch.setattr(app_module.wechat_metrics, "refresh_articles", fake_refresh)
    r = client.post("/api/metrics/refresh", json={"ids": [aid], "include_comments": True})
    assert r.status_code == 200 and r.json()["ok"] == 1
    assert captured == {"ids": [aid], "comments": True}

    r = client.get(f"/api/articles/{aid}")
    assert r.status_code == 200
    detail = r.json()
    assert "comments" in detail and "metrics_history" in detail and "wow_count" in detail

    r = client.post("/api/capture/clear")
    assert r.status_code == 200 and r.json()["session"]["usable"] is False


def test_capture_addon_glue():
    """The mitmproxy addon's response() helper forwards only mp.weixin.qq.com flows."""
    from collector import capture_proxy

    class Msg:
        def __init__(self, text, headers):
            self._text = text
            self.headers = headers
            self.content = (text or "").encode("utf-8")

        def get_text(self, strict=False):
            return self._text

    class Req:
        def __init__(self, method, url, headers, body=""):
            from urllib.parse import urlparse
            p = urlparse(url)
            self.method = method
            self.pretty_url = url
            self.pretty_host = p.hostname or ""
            self.path = p.path + (("?" + p.query) if p.query else "")
            self.headers = headers
            self._body = body

        def get_text(self, strict=False):
            return self._body

        def get_content(self, strict=False):
            return self._body.encode("utf-8")

    class Resp:
        def __init__(self, status, headers, body):
            self.status_code = status
            self.headers = headers
            self._body = body

        def get_text(self, strict=False):
            return self._body

        def get_content(self, strict=False):
            return self._body.encode("utf-8")

    class Flow:
        def __init__(self, req, resp):
            self.request = req
            self.response = resp

    # Seed an article + session through the page flow first.
    page_html = _page_html(biz="MzAddon==", mid="901", sn="sn901", cid="cid901", token="TOK_ADDON", read=0, like=0, wow=0)
    page_url = "https://mp.weixin.qq.com/s?__biz=MzAddon==&mid=901&idx=1&sn=sn901&pass_ticket=pt&key=k&uin=u&wxtoken=777"
    headers = {"Cookie": "wap_sid2=ADDON; wxuin=1", "User-Agent": "MicroMessenger PC"}
    addon = capture_proxy.WeChatCapture()
    addon.response(Flow(Req("GET", page_url, headers), Resp(200, {"content-type": "text/html"}, page_html)))
    art = db.find_article_by_ids("MzAddon==", "901", "1")
    assert art is not None and art["title"] == "抓包自动入库文章"

    # A getappmsgext response through the addon updates metrics.
    m_url = "https://mp.weixin.qq.com/mp/getappmsgext?__biz=MzAddon==&mid=901&idx=1&sn=sn901&appmsg_token=TOK_ADDON&f=json"
    m_body = json.dumps({"appmsgstat": {"read_num": 4321, "like_num": 21, "old_like_num": 43}, "comment_count": 7, "base_resp": {"ret": 0}})
    addon.response(Flow(Req("POST", m_url, headers, "is_only_read=1"), Resp(200, {"content-type": "application/json"}, m_body)))
    art = db.get_article(int(art["id"]))
    assert art["read_count"] == 4321 and art["like_count"] == 43 and art["wow_count"] == 21 and art["comment_count"] == 7

    # Other hosts are ignored without raising.
    addon.response(Flow(Req("GET", "https://example.com/s/abc", {}), Resp(200, {"content-type": "text/html"}, "<html></html>")))


def test_wechat_comma_separated_cookie_header_is_parsed():
    """Desktop WeChat separates cookies with ', ' and ';' mixed; wap_sid2 must not be swallowed."""
    cookie = (
        "appmsg_token=TOK%2B1, rewardsn=, wxtokenkey=777, wxuin=4088, devicetype=UnifiedPCMac, "
        "version=f2642050, lang=zh_CN, pass_ticket=PT+1==, wap_sid2=SIDX%2BAB"
    )
    url = "https://mp.weixin.qq.com/s?__biz=MzA==&mid=1&idx=1&sn=s&pass_ticket=PT+1==&key=K&uin=U&appmsg_token=TOK%2B1"
    sess = wechat_metrics.extract_session_from_request(
        "GET", url, {"cookie": cookie, "user-agent": "MicroMessenger PC"}, ""
    )
    assert sess["cookies"]["wap_sid2"] == "SIDX%2BAB"
    assert sess["cookies"]["appmsg_token"] == "TOK%2B1"
    assert sess["cookies"]["wxuin"] == "4088" and "rewardsn" not in sess["cookies"]
    session_store.merge_session(sess, source="proxy")
    st = session_store.status()
    assert st["usable"] is True and st["missing"] == []
    assert "wap_sid2" in st["cookie_names"]


def test_legacy_comma_cookie_session_is_healed():
    raw = {
        "cookies": {"appmsg_token": "TOK%2B1, rewardsn=, wxtokenkey=777, wxuin=99, pass_ticket=PT, wap_sid2=SIDX"},
        "cookie": "appmsg_token=TOK%2B1, rewardsn=, wxtokenkey=777, wxuin=99, pass_ticket=PT, wap_sid2=SIDX",
        "params": {"pass_ticket": "PT", "key": "K", "uin": "U"},
        "source": "proxy",
        "updated_at": 123,
    }
    db.set_config(session_store.SESSION_KEY, json.dumps(raw))
    s = session_store.get_session()
    assert s["cookies"]["wap_sid2"] == "SIDX" and s["cookies"]["appmsg_token"] == "TOK%2B1"
    assert session_store.is_usable(s)


def test_appmsg_token_is_bound_to_article():
    # Article A is opened in WeChat: its page URL carries a per-article appmsg_token.
    url_a = (
        "https://mp.weixin.qq.com/s?__biz=MzA==&mid=801&idx=1&sn=snA&appmsg_token=TOK_A"
        "&pass_ticket=pt&key=k&uin=u&wxtoken=777"
    )
    headers = {
        "Cookie": "appmsg_token=TOK_A, wxtokenkey=777, wxuin=1, pass_ticket=pt, wap_sid2=SID1",
        "User-Agent": "MicroMessenger PC",
    }
    summary = wechat_metrics.ingest_proxy_response(
        url=url_a, method="GET", request_headers=headers, request_body="",
        response_body=_page_html(biz="MzA==", mid="801", sn="snA", cid="cidA", token="TOK_A", read=0, like=0, wow=0),
        response_headers={"content-type": "text/html"},
    )
    aid_a = summary["created_article"]
    sess = session_store.get_session()
    assert sess["article_tokens"][session_store.article_key("MzA==", "801", "1")]["token"] == "TOK_A"

    # Article B is in the library but was never opened in WeChat.
    aid_b = _save_article(
        "未打开文章", "https://mp.weixin.qq.com/s?__biz=MzB==&mid=802&idx=1&sn=snB",
        biz="MzB==", mid="802", idx="1", sn="snB",
    )
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/mp/getappmsgext":
            assert request.url.params.get("appmsg_token") == "TOK_A"
            return httpx.Response(200, json={
                "appmsgstat": {"show": True, "read_num": 10, "like_num": 1, "old_like_num": 2},
                "base_resp": {"ret": 0},
            })
        return httpx.Response(404)

    client = WeChatMetricsClient(transport=httpx.MockTransport(handler))
    res = wechat_metrics.refresh_article(aid_a, client=client)
    assert res["ok"] and res["metrics"]["read_count"] == 10
    # A bound token lets us skip the article-page request entirely.
    assert calls == ["/mp/getappmsgext"]
    calls.clear()
    with pytest.raises(MetricsError) as exc:
        wechat_metrics.refresh_article(aid_b, client=client)
    assert exc.value.code == "no_article_token" and calls == []


BAR_PAGE = """<html><body><div id="js_content"><p>正文足够长，用于通过文章解析校验的测试内容。</p></div>
<script>
window.appmsg_token = "TOK_BAR";
var biz = "MzI0NTgwMzI2MA==";
var mid = "2247483913";
var idx = "1";
var sn = "1f4e411eb7448cb7abee2fc9989e7ffc";
var comment_id = "4833266145543503873";
</script>
<script>
window.appmsg_bar_data = {
  verify_status: '0' * 1,
  show_like: '1' * 1, like_count: '0' * 1,
  show_share: '1' * 1, share_count: '12' * 1,
  show_old_like: '1' * 1, old_like_count: '1' * 1,
  show_collect: '1' * 1, collect_count: '2' * 1,
  comment_enabled: '1' * 1, comment_count: '2' * 1,
  show_friend_seen: '2' * 1, friend_seen_info: { friend_seen_count: '0' * 1 }
};
</script></body></html>"""


def test_page_bar_maps_like_and_wow_like_current_wechat_ui():
    creds = parser.extract_page_credentials(BAR_PAGE)
    # Real page: 👍 赞 1 (=old_like_count), 推荐 0 (=like_count), 分享 12, 收藏 2, 留言 2
    assert creds["like_count"] == 1 and creds["wow_count"] == 0
    assert creds["share_count"] == 12 and creds["fav_count"] == 2 and creds["comment_count"] == 2
    art = parser.parse_article(BAR_PAGE, "https://mp.weixin.qq.com/s?__biz=MzI0NTgwMzI2MA==&mid=2247483913&idx=1&sn=1f4e411eb7448cb7abee2fc9989e7ffc")
    assert art["like_count"] == 1 and art["wow_count"] == 0 and art["comment_count"] == 2 and art["share_count"] == 12


def test_comments_total_count_prefers_overall_message_count():
    payload = {
        "elected_comment": [{"content_id": "c1", "nick_name": "甲", "content": "留言", "like_num": 0, "create_time": 1}],
        "elected_comment_total_cnt": 1,
        "total_count": 2,
        "base_resp": {"ret": 0},
    }
    comments, total = wechat_metrics.extract_comments(payload)
    assert len(comments) == 1 and total == 2


def test_recollect_does_not_wipe_existing_metrics():
    url = "https://mp.weixin.qq.com/s?__biz=MzKeep==&mid=4242&idx=1&sn=keep"
    aid = _save_article("保留指标测试", url, biz="MzKeep==", mid="4242", idx="1", sn="keep")
    db.save_metrics(aid, {"read_count": 1082, "like_count": 1, "wow_count": 0, "comment_count": 2}, source="getappmsgext", ts=1798017444)
    # Re-collecting the same article from a not-logged-in page yields zeros; existing numbers stay.
    db.save_article({"title": "保留指标测试", "url": url, "url_hash": db.hash_url(url), "read_count": 0, "like_count": 0, "comment_count": 0, "content_text": "updated"})
    art = db.get_article(aid)
    assert art["read_count"] == 1082 and art["like_count"] == 1 and art["comment_count"] == 2


def _history_payload(entries):
    return json.dumps({"list": entries})


def test_account_history_parse_and_date_filter():
    from collector import account_history

    e1 = {
        "comm_msg_info": {"datetime": 1797677384, "type": 49},
        "app_msg_ext_info": {
            "title": "头条文章", "digest": "摘要1", "author": "作者甲", "cover": "https://mmbiz.qpic.cn/a.jpg",
            "content_url": "http://mp.weixin.qq.com/s?__biz=MzHbiz==&amp;mid=1001&amp;idx=1&amp;sn=sn1&amp;chksm=xx#rd",
            "is_multi": 1,
            "multi_app_msg_item_list": [
                {"title": "次条文章", "digest": "摘要2", "content_url": "http://mp.weixin.qq.com/s?__biz=MzHbiz==&amp;mid=1001&amp;idx=2&amp;sn=sn2"},
            ],
        },
    }
    e2 = {
        "comm_msg_info": {"datetime": 1797000000, "type": 49},
        "app_msg_ext_info": {"title": "旧文章", "content_url": "http://mp.weixin.qq.com/s?__biz=MzHbiz==&amp;mid=900&amp;idx=1&amp;sn=sn9"},
    }
    parsed = account_history._parse_general_msg_list(_history_payload([e1]))
    assert len(parsed) == 2
    assert parsed[0]["title"] == "头条文章" and parsed[0]["idx"] == "1" and parsed[0]["url"].startswith("https://mp.weixin.qq.com/s?__biz=MzHbiz==")
    assert parsed[1]["title"] == "次条文章" and parsed[1]["idx"] == "2" and parsed[1]["publish_ts"] == 1797677384

    session_store.merge_session({"cookie": "wap_sid2=H; wxuin=1", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")

    def handler(request: httpx.Request) -> httpx.Response:
        offset = request.url.params.get("offset")
        if offset == "0":
            return httpx.Response(200, json={"ret": 0, "errmsg": "ok", "can_msg_continue": 1, "next_offset": 2, "general_msg_list": _history_payload([e1])})
        if offset == "2":
            return httpx.Response(200, json={"ret": 0, "errmsg": "ok", "can_msg_continue": 1, "next_offset": 4, "general_msg_list": _history_payload([e2])})
        return httpx.Response(200, json={"ret": 0, "msg_count": 0, "can_msg_continue": 0, "general_msg_list": "{\"list\":[]}"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = account_history.fetch_account_history(
        "MzHbiz==", since_ts=1797500000, max_pages=5, delay_range=(0, 0), client=client,
    )
    # Page 2 only contains an article older than since_ts → pagination stops there.
    assert res["pages"] == 2 and res["count"] == 2
    assert [it["title"] for it in res["items"]] == ["头条文章", "次条文章"]
    assert res["truncated"] is False


def test_account_history_requires_session():
    from collector import account_history

    session_store.clear_session()
    with pytest.raises(account_history.HistoryError) as exc:
        account_history.fetch_account_history("MzHbiz==")
    assert exc.value.code == "no_session"


def test_account_history_cap_keeps_latest_articles():
    from collector import account_history

    items = [{"title": f"第{i}篇", "publish_ts": 1000 + i} for i in range(1, 6)]
    kept, capped = account_history._cap_to_latest(items, 2)
    assert capped is True
    assert [it["title"] for it in kept] == ["第4篇", "第5篇"]

    same, capped = account_history._cap_to_latest(items, 5)
    assert capped is False and same == items

    one, capped = account_history._cap_to_latest(items, 0)
    assert capped is True and [it["title"] for it in one] == ["第5篇"]


def test_session_key_biz_tracks_account_of_opened_article():
    """WeChat 4.x keys are per Official Account; the session records which account's article supplied it."""
    url = ("https://mp.weixin.qq.com/s?__biz=MzKeyA==&mid=11&idx=1&sn=s1&key=K1&pass_ticket=PT&uin=U1"
           "&appmsg_token=AT%3D")
    inc = wechat_metrics.extract_session_from_request("GET", url, {"cookie": "wap_sid2=H; wxuin=1", "user-agent": "UA"})
    assert inc.get("key_biz") == "MzKeyA=="
    session_store.merge_session(inc, source="test")
    st = session_store.status()
    assert st["key_biz"] == "MzKeyA==" and session_store.get_session()["key_biz"] == "MzKeyA=="


def test_history_key_mismatch_explains_which_account_to_open():
    from collector import account_history

    acc_a = db.upsert_account("账号甲-KEYTEST", "MzKeyA==")
    acc_b = db.upsert_account("账号乙-KEYTEST", "MzKeyB==")
    try:
        incoming = wechat_metrics.extract_session_from_request(
            "GET", "https://mp.weixin.qq.com/s?__biz=MzKeyA==&mid=1&idx=1&key=K&pass_ticket=PT&uin=U",
            {"cookie": "wap_sid2=H; wxuin=1"},
        )
        session_store.merge_session(incoming, source="test")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ret": -3, "errmsg": "no session"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(account_history.HistoryError) as exc:
            account_history.fetch_account_history("MzKeyB==", max_pages=1, delay_range=(0, 0), client=client)
        msg = str(exc.value)
        assert exc.value.code == "session_expired"
        assert "账号甲-KEYTEST" in msg and "账号乙-KEYTEST" in msg and "先" in msg
    finally:
        db.delete_account(acc_a)
        db.delete_account(acc_b)


def test_profile_ext_long_key_updates_session_without_article_page():
    """即使正文页走缓存，公众号主页/历史接口里的长 key 也要能刷新会话并归属到对应公众号。"""
    long_key = "K" * 256
    url = ("https://mp.weixin.qq.com/mp/profile_ext?action=getmsg&__biz=MzLongKey==&f=json"
           f"&uin=U1&key={long_key}&pass_ticket=PT")
    summary = wechat_metrics.ingest_proxy_response(
        url=url,
        method="GET",
        request_headers={"cookie": "wap_sid2=H; wxuin=1", "user-agent": "UA"},
        response_body=json.dumps({"ret": 0, "general_msg_list": "{}"}),
        status=200,
    )
    assert summary.get("kind") == "session"
    assert summary.get("key_updated") is True
    assert summary.get("key_biz") == "MzLongKey=="
    st = session_store.get_session()
    assert st["params"]["key"] == long_key
    assert st["key_biz"] == "MzLongKey=="


def test_jsmonitor_short_key_is_not_taken_as_profile_key():
    """jsmonitor 等埋点请求带的短 key 不是 profile_ext 的 key，不能覆盖已存会话。"""
    before = session_store.get_session()["params"].get("key", "")
    url = "https://mp.weixin.qq.com/mp/jsmonitor?uin=U1&key=" + "a" * 73
    summary = wechat_metrics.ingest_proxy_response(
        url=url,
        method="POST",
        request_headers={"cookie": "wap_sid2=H"},
        response_body="{}",
        status=200,
    )
    assert not summary.get("handled")
    assert session_store.get_session()["params"].get("key", "") == before


def test_history_uses_cached_key_of_other_account_after_switching():
    """打开 B 号文章后，之前抓到的 A 号 key 仍缓存着，抓 A 号历史应自动换回 A 的 key。"""
    from collector import account_history

    acc_a = db.upsert_account("账号甲-CACHEKEY", "MzCachedA==")
    acc_b = db.upsert_account("账号乙-CACHEKEY", "MzCachedB==")
    try:
        inc_a = wechat_metrics.extract_session_from_request(
            "GET", "https://mp.weixin.qq.com/s?__biz=MzCachedA==&mid=1&idx=1&key=KEY-A-123&pass_ticket=PT&uin=U",
            {"cookie": "wap_sid2=H; wxuin=1"},
        )
        session_store.merge_session(inc_a, source="test")
        inc_b = wechat_metrics.extract_session_from_request(
            "GET", "https://mp.weixin.qq.com/s?__biz=MzCachedB==&mid=2&idx=1&key=KEY-B-456&pass_ticket=PT&uin=U",
            {"cookie": "wap_sid2=H; wxuin=1"},
        )
        session_store.merge_session(inc_b, source="test")

        st = session_store.get_session()
        assert st["key_biz"] == "MzCachedB==" and st["params"]["key"] == "KEY-B-456"
        assert st["biz_keys"]["MzCachedA=="]["key"] == "KEY-A-123"
        assert st["biz_keys"]["MzCachedB=="]["key"] == "KEY-B-456"
        status = session_store.status()
        names = [c["account"] for c in status["cached_keys"]]
        assert "账号甲-CACHEKEY" in names and "账号乙-CACHEKEY" in names

        seen_keys = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_keys.append(request.url.params.get("key"))
            entry = {
                "comm_msg_info": {"datetime": 1797000000, "type": 49},
                "app_msg_ext_info": {"title": "甲的文章",
                                     "content_url": "http://mp.weixin.qq.com/s?__biz=MzCachedA==&amp;mid=9&amp;idx=1&amp;sn=s9"},
            }
            return httpx.Response(200, json={"ret": 0, "errmsg": "ok", "can_msg_continue": 0, "next_offset": 0,
                                             "general_msg_list": json.dumps({"list": [entry]})})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        res = account_history.fetch_account_history("MzCachedA==", max_pages=1, delay_range=(0, 0), client=client)
        assert res["count"] == 1 and res["key_source"] == "cached"
        assert seen_keys == ["KEY-A-123"]
        # 主会话里的当前 key 保持为 B 的，不被缓存 key 覆盖
        assert session_store.get_session()["params"]["key"] == "KEY-B-456"
        assert session_store.get_session()["key_biz"] == "MzCachedB=="
    finally:
        db.delete_account(acc_a)
        db.delete_account(acc_b)


def test_stale_cached_key_is_dropped_and_reported():
    """缓存的 A 号 key 被拒（ret=-3）时清掉缓存，并明确提示重新打开 A 号文章。"""
    from collector import account_history

    acc_a = db.upsert_account("账号甲-STALEKEY", "MzStaleA==")
    session_store.merge_session(wechat_metrics.extract_session_from_request(
        "GET", "https://mp.weixin.qq.com/s?__biz=MzStaleA==&mid=1&idx=1&key=STALE-A&pass_ticket=PT&uin=U",
        {"cookie": "wap_sid2=H; wxuin=1"},
    ), source="test")
    session_store.merge_session(wechat_metrics.extract_session_from_request(
        "GET", "https://mp.weixin.qq.com/s?__biz=MzStaleB==&mid=2&idx=1&key=NEW-B&pass_ticket=PT&uin=U",
        {"cookie": "wap_sid2=H; wxuin=1"},
    ), source="test")
    try:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ret": -3, "errmsg": "no session"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(account_history.HistoryError) as exc:
            account_history.fetch_account_history("MzStaleA==", max_pages=1, delay_range=(0, 0), client=client)
        msg = str(exc.value)
        assert exc.value.code == "session_expired"
        assert "账号甲-STALEKEY" in msg and "已失效" in msg
        st = session_store.get_session()
        assert "MzStaleA==" not in st["biz_keys"]
        assert st["key_biz"] == "MzStaleB==" and st["params"]["key"] == "NEW-B"

        # 缓存已清掉，再抓 A 走当前 key（属于 B），报错应说明当前 key 来自 B、要打开 A
        with pytest.raises(account_history.HistoryError) as exc2:
            account_history.fetch_account_history("MzStaleA==", max_pages=1, delay_range=(0, 0), client=client)
        assert "账号甲-STALEKEY" in str(exc2.value) and "MzStaleB==" in str(exc2.value)
    finally:
        db.delete_account(acc_a)


def test_remote_push_merges_biz_keys_cache():
    """远程推送整份会话时，多公众号 key 缓存也要合并过去。"""
    import time

    session_store.clear_session()
    session_store.merge_session(wechat_metrics.extract_session_from_request(
        "GET", "https://mp.weixin.qq.com/s?__biz=MzPushA==&mid=1&idx=1&key=PA&pass_ticket=PT&uin=U",
        {"cookie": "wap_sid2=H; wxuin=1"},
    ), source="test")
    inc = {
        "cookies": {"wap_sid2": "H", "wxuin": "1"},
        "params": {"pass_ticket": "PT", "key": "PB", "uin": "U"},
        "key_biz": "MzPushB==",
        "biz_keys": {
            "MzPushA==": {"key": "PA", "captured_at": int(time.time())},
            "MzPushB==": {"key": "PB", "captured_at": int(time.time())},
        },
    }
    merged = session_store.merge_session(inc, source="remote-sync")
    assert merged["key_biz"] == "MzPushB=="
    assert merged["biz_keys"]["MzPushA=="]["key"] == "PA"
    assert merged["biz_keys"]["MzPushB=="]["key"] == "PB"


def test_history_ret_minus_6_is_rate_limit_not_session_expired():
    """ret=-6 是微信临时频控，不能提示成会话过期让人反复重开文章或刷新会话。"""
    from collector import account_history

    acc_a = db.upsert_account("账号甲-RATELIMIT", "MzRateA==")
    acc_b = db.upsert_account("账号乙-RATELIMIT", "MzRateB==")
    try:
        session_store.merge_session(wechat_metrics.extract_session_from_request(
            "GET", "https://mp.weixin.qq.com/s?__biz=MzRateA==&mid=1&idx=1&key=RATE-A&pass_ticket=PT&uin=U",
            {"cookie": "wap_sid2=H; wxuin=1"},
        ), source="test")
        session_store.merge_session(wechat_metrics.extract_session_from_request(
            "GET", "https://mp.weixin.qq.com/s?__biz=MzRateB==&mid=2&idx=1&key=RATE-B&pass_ticket=PT&uin=U",
            {"cookie": "wap_sid2=H; wxuin=1"},
        ), source="test")

        def handler(request: httpx.Request) -> httpx.Response:
            # 故意带上 key 字样：ret=-6 必须优先按频控处理，不能被误判成会话过期
            return httpx.Response(200, json={"ret": -6, "errmsg": "key freq limit"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(account_history.HistoryError) as exc:
            account_history.fetch_account_history("MzRateA==", max_pages=1, delay_range=(0, 0), client=client)
        msg = str(exc.value)
        assert exc.value.code == "rate_limited"
        assert "操作频繁" in msg and "临时频控" in msg and "稍后再试" in msg
        assert "不是会话" in msg and "重开文章" in msg
        assert "重新打开一篇文章后在「互动数据」页刷新会话" not in msg
        # 频控不是 key 失效：缓存 key 不能被清掉
        st = session_store.get_session()
        assert "MzRateA==" in st["biz_keys"] and "MzRateB==" in st["biz_keys"]
    finally:
        db.delete_account(acc_a)
        db.delete_account(acc_b)


def test_history_freq_limit_html_page_is_rate_limited():
    from collector import account_history

    session_store.merge_session({"cookie": "wap_sid2=H", "params": {"pass_ticket": "PT", "key": "K", "uin": "U"}}, source="test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>操作频繁，请稍后再试</body></html>",
                              headers={"content-type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(account_history.HistoryError) as exc:
        account_history.fetch_account_history("MzRateHtml==", max_pages=1, delay_range=(0, 0), client=client)
    assert exc.value.code == "rate_limited"
    assert "操作频繁" in str(exc.value) and "临时频控" in str(exc.value)


def test_getappmsgext_freq_limit_is_rate_limited_and_stops_batch():
    """getappmsgext 命中频控时不换编码重试、不回落页面，并立即停止整批刷新。"""
    ids = []
    for n in range(3):
        url = f"https://mp.weixin.qq.com/s?__biz=MzFreq==&mid=80{n}&idx=1&sn=s80{n}"
        ids.append(_save_article(f"频控测试{n}", url, biz="MzFreq==", mid=str(800 + n), idx="1", sn=f"s80{n}"))

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/s":
            return httpx.Response(200, text=_page_html(biz="MzFreq==", mid="800", sn="s800", token="TOK_FREQ", read=10, like=1, wow=0),
                                  headers={"content-type": "text/html"})
        return httpx.Response(200, json={"base_resp": {"ret": 200013, "err_msg": "freq limit"}})

    session_store.merge_session({"cookie": "wap_sid2=abc", "params": {"pass_ticket": "pt", "key": "k", "uin": "u"}}, source="test")
    real_client = wechat_metrics.WeChatMetricsClient
    transport = httpx.MockTransport(handler)

    def factory(*a, **k):
        k["transport"] = transport
        return real_client(*a, **k)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wechat_metrics, "WeChatMetricsClient", factory)
        res = wechat_metrics.refresh_articles(ids, include_comments=False, delay_range=(0, 0))

    assert res["ok"] == 0 and res["failed"] == 3
    assert [r.get("code") for r in res["results"]] == ["rate_limited", "skipped", "skipped"]
    assert "操作频繁" in res["results"][0]["error"] and "临时频控" in res["results"][0]["error"]
    assert "操作频繁" in res["results"][1]["error"]
    assert calls.count("/mp/getappmsgext") == 1
    assert calls.count("/s") == 1
