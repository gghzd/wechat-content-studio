"""Core tests. Uses an isolated temporary data directory."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="wxc_test_"))
os.environ["WX_COLLECTOR_DATA"] = str(TMP)
sys.path.insert(0, str(ROOT))

from collector import db, exporter, parser  # noqa: E402
from collector import wechat_api  # noqa: E402
from collector.config import MEDIA_DIR  # noqa: E402

SAMPLE = """<!DOCTYPE html><html><head>
<meta property="og:title" content="测试文章标题">
<meta property="og:image" content="https://mmbiz.qpic.cn/cover.jpg">
<meta name="description" content="这是一段摘要">
<meta name="author" content="张三">
</head><body>
<h1 id="activity-name">测试文章标题</h1>
<a id="js_name">测试公众号</a>
<a id="js_author_name">张三</a>
<em id="publish_time">2024-05-01 08:30</em>
<div class="rich_media_content" id="js_content">
  <p>第一段正文内容，足够长的测试文本，用来验证正文提取和 Markdown 转换。</p>
  <p><img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/abc/640?wx_fmt=jpeg" src="data:image/gif;base64,AAAA"></p>
  <blockquote>引用内容</blockquote>
  <script>alert('x')</script>
</div>
<script>
var ct = "1714465800";
var biz = "MzTestBiz==";
var read_num = "1234";
var like_num = "7";
var old_like_num = "56";
</script>
</body></html>"""


def test_normalize_url():
    u = parser.normalize_url("https://mp.weixin.qq.com/s?__biz=MzA=&mid=1&idx=1&sn=abc&chksm=xx&scene=21#wechat_redirect")
    assert u == "https://mp.weixin.qq.com/s?__biz=MzA=&mid=1&idx=1&sn=abc"
    u2 = parser.normalize_url("https://mp.weixin.qq.com/s/AbCdEf?scene=1&from=timeline")
    assert u2 == "https://mp.weixin.qq.com/s/AbCdEf"
    try:
        parser.normalize_url("https://evil.com/s/abc")
        assert False
    except parser.CollectError:
        pass


def test_parse_article():
    art = parser.parse_article(SAMPLE, "https://mp.weixin.qq.com/s/AbCdEf")
    assert art["title"] == "测试文章标题"
    assert art["account_name"] == "测试公众号"
    assert art["author"] == "张三"
    assert art["biz"] == "MzTestBiz=="
    assert art["read_count"] == 1234 and art["like_count"] == 56
    from datetime import datetime
    assert art["publish_ts"] == int(datetime(2024, 5, 1, 8, 30).timestamp())
    assert "https://mmbiz.qpic.cn/mmbiz_jpg/abc/640?wx_fmt=jpeg" in art["content_html"]
    assert "data:image" not in art["content_html"]
    assert "第一段正文" in art["content_text"]
    assert "alert" not in art["content_html"]
    assert "第一段正文" in art["content_md"]
    assert "![" in art["content_md"]


def test_detect_block():
    assert parser.detect_block("<html><body>当前环境异常，完成验证后即可继续访问</body></html>")
    assert parser.detect_block(SAMPLE) is None


def test_export_and_db():
    db.init_db()
    art = parser.parse_article(SAMPLE, "https://mp.weixin.qq.com/s/AbCdEf")
    art["url"] = "https://mp.weixin.qq.com/s/AbCdEf"
    art["url_hash"] = db.hash_url(art["url"])
    aid = db.save_article(art)
    assert aid > 0
    saved = db.get_article(aid)
    assert saved["account_name"] == "测试公众号"
    # fake localized image
    folder = MEDIA_DIR / str(aid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "img_001.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    db.save_asset(aid, "https://mmbiz.qpic.cn/mmbiz_jpg/abc/640?wx_fmt=jpeg", "img_001.jpg", 4)
    preview = exporter.preview_html(saved)
    assert f"/media/{aid}/img_001.jpg" in preview

    for fmt, suffix in [("md", ".md"), ("html", ".html"), ("txt", ".txt"), ("json", ".json")]:
        res = exporter.export_article(aid, fmt)
        p = Path(res["path"])
        assert p.exists() and p.suffix == suffix
        text = p.read_text(encoding="utf-8")
        assert "测试文章标题" in text
        if fmt in ("md", "html"):
            assert "img_001.jpg" in text
            assert "https://mmbiz.qpic.cn/mmbiz_jpg/abc/640" not in text
            files_dir = p.parent / f"{p.stem}_files"
            assert (files_dir / "img_001.jpg").exists()

    xl = exporter.export_excel([aid])
    assert Path(xl["path"]).exists() and xl["count"] == 1
    batch = exporter.export_batch([aid], ["md", "html"])
    assert Path(batch["zip"]).exists() and batch["zip"].endswith(".zip")

    found = db.list_articles(q="测试")
    assert found["total"] == 1
    assert db.list_accounts()[0]["article_count"] == 1
    assert db.overview_stats()["articles"] == 1


def test_official_api_mock():
    db.init_db()
    page = {
        "total_count": 1,
        "item": [{
            "article_id": "123_456",
            "update_time": 1714600000,
            "content": {
                "update_time": 1714600000,
                "news_item": [{
                    "title": "官方接口文章",
                    "author": "李四",
                    "digest": "官方摘要",
                    "content": '<p>官方接口正文内容，测试文本足够长。</p><img data-src="https://mmbiz.qpic.cn/a.jpg">',
                    "url": "https://mp.weixin.qq.com/s/Official1",
                    "thumb_url": "https://mmbiz.qpic.cn/t.jpg",
                }],
            },
        }],
    }

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, path, payload=None):
            if path.endswith("freepublish/batchget"):
                if payload and payload.get("offset", 0) == 0:
                    return page
                return {"total_count": 1, "item": []}
            if path.endswith("getarticletotal"):
                return {"list": [{"title": "官方接口文章", "daily": [{"int_page_read_count": 888, "share_count": 12, "like_num": 34, "add_to_fav_count": 5}]}]}
            return {}

    with patch.object(wechat_api, "WeChatOfficialClient", FakeClient):
        res = wechat_api.sync_published("wxappid", "secret", "官方号")
        assert res["synced"] == 1
        st = wechat_api.sync_stats("wxappid", "secret", "官方号", 7)
        assert st["matched"] == 1 and st["updated"] == 1
    found = db.list_articles(q="官方接口文章")
    assert found["total"] == 1
    art = found["items"][0]
    assert art["source"] == "official_api" and art["read_count"] == 888 and art["like_count"] == 34


def test_mcp_server():
    env = dict(os.environ)
    env["WX_COLLECTOR_DATA"] = str(TMP)
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "mcp_server.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env,
    )
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "articles_search", "arguments": {"keyword": "测试"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "article_content", "arguments": {"ref": "测试文章"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "stats_daily", "arguments": {"days": 7}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "article_comments", "arguments": {"ref": "测试文章"}}},
    ]
    out, err = proc.communicate("\n".join(json.dumps(m) for m in msgs) + "\n", timeout=20)
    lines = [json.loads(l) for l in out.strip().splitlines() if l.strip()]
    assert lines[0]["result"]["serverInfo"]["name"] == "wechat-article-collector"
    tools = [t["name"] for t in lines[1]["result"]["tools"]]
    assert tools == ["collector_status", "accounts_list", "articles_search", "article_content", "article_comments", "stats_daily"]
    search_text = lines[2]["result"]["content"][0]["text"]
    assert "测试文章标题" in search_text
    content_text = lines[3]["result"]["content"][0]["text"]
    assert "第一段正文" in content_text
    stats_text = lines[4]["result"]["content"][0]["text"]
    assert "total_articles" in stats_text
    comments_text = lines[5]["result"]["content"][0]["text"]
    assert "测试文章标题" in comments_text and "comments" in comments_text


def teardown_module(module):
    shutil.rmtree(TMP, ignore_errors=True)


def test_album_and_format_ts():
    album_html = """<html><body>
      <div id="js_album_list">
        <a href="https://mp.weixin.qq.com/s?__biz=MzA=&amp;mid=1&amp;idx=1&amp;sn=aaa&amp;chksm=x&amp;scene=1">一</a>
        <a href="https://mp.weixin.qq.com/s/AlbumItem2">二</a>
        <a href="https://mp.weixin.qq.com/s/AlbumItem2">重复</a>
        <a href="https://other.example.com/s/x">忽略</a>
      </div>
      <script>window.__DATA__ = "https://mp.weixin.qq.com/s?__biz=MzA=\\u0026mid=1\\u0026idx=2\\u0026sn=bbb";</script>
    </body></html>"""
    links = parser.parse_album(album_html, "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzA=")
    assert "https://mp.weixin.qq.com/s?__biz=MzA=&mid=1&idx=1&sn=aaa" in links
    assert "https://mp.weixin.qq.com/s/AlbumItem2" in links
    assert sum(1 for x in links if x.endswith("AlbumItem2")) == 1
    assert all("other.example.com" not in x for x in links)
    assert parser.is_album_url("https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzA=&album_id=1")
    assert parser.extract_urls("看这篇 https://mp.weixin.qq.com/s/Abc，以及\nhttps://mp.weixin.qq.com/s/Def.") == [
        "https://mp.weixin.qq.com/s/Abc", "https://mp.weixin.qq.com/s/Def"
    ]
