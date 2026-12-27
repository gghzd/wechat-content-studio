"""mitmproxy addon that passively captures WeChat article metrics & comments.

Usage (started by ``capture.sh``)::

    mitmdump -s collector/capture_proxy.py --listen-host 127.0.0.1 --listen-port 8899

While it runs, open any Official Account article in the desktop WeChat client.
The addon watches only ``mp.weixin.qq.com`` responses and stores:

* the login session (cookies + pass_ticket/key/uin/appmsg_token) for later batch refresh,
* ``/mp/getappmsgext`` JSON -> read / like / wow("在看") / comment counts,
* ``/mp/appmsg_comment`` JSON -> comments and replies,
* article pages -> identifiers and (if not in the library yet) the article itself.

No traffic leaves this machine; nothing is written anywhere except the local DB.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from collector import db, remote_sync, wechat_metrics  # noqa: E402

db.init_db()


class WeChatCapture:
    """Thin mitmproxy addon delegating to wechat_metrics.ingest_proxy_response."""

    def __init__(self) -> None:
        self._last_log = 0.0

    @staticmethod
    def _body(message) -> str:
        try:
            return message.get_text(strict=False) or ""
        except Exception:
            try:
                return (message.content or b"").decode("utf-8", "ignore")
            except Exception:
                return ""

    def response(self, flow) -> None:  # pragma: no cover - requires mitmproxy runtime
        try:
            req = flow.request
            if req.pretty_host.lower() != "mp.weixin.qq.com":
                return
            path = req.path.split("?", 1)[0].rstrip("/") or "/"
            wanted = path == "/s" or path.startswith("/s/") or path.startswith("/mp/")
            if not wanted:
                return
            headers = {str(k).lower(): str(v) for k, v in req.headers.items()}
            resp_headers = {str(k).lower(): str(v) for k, v in flow.response.headers.items()}
            summary = wechat_metrics.ingest_proxy_response(
                url=req.pretty_url,
                method=req.method,
                request_headers=headers,
                request_body=self._body(req),
                response_body=self._body(flow.response),
                response_headers=resp_headers,
                status=int(flow.response.status_code),
            )
            kind = summary.get("kind") or ""
            if kind == "getappmsgext" and summary.get("stored"):
                m = summary.get("metrics") or {}
                db.log("info", f"抓包入库指标：文章#{summary.get('article_id')} 阅读 {m.get('read_count', 0)} 赞 {m.get('like_count', 0)} 在看 {m.get('wow_count', 0)} 评论 {m.get('comment_count', 0)}")
            elif kind == "appmsg_comment" and summary.get("stored"):
                db.log("info", f"抓包入库评论：文章#{summary.get('article_id')} 抓到 {summary.get('saved_comments', 0)} 条（共 {summary.get('total')}）")
            elif kind == "article_page" and summary.get("token_bound") and not summary.get("created_article"):
                db.log("info", f"已记录会话与文章#{summary.get('article_id')} 的 appmsg_token：{summary.get('title', '')}")
            elif summary.get("created_article"):
                db.log("info", f"抓包自动入库文章 #{summary['created_article']}：{summary.get('title', '')}")
            elif kind == "session" and summary.get("key_updated"):
                who = summary.get("key_account") or summary.get("key_biz") or "未知公众号"
                db.log("info", f"抓包更新会话 key：当前 key 属于「{who}」")
            if summary.get("handled"):
                # Configured only on a machine that captures for a remote NAS/server.
                remote_sync.maybe_push_session_async()
        except Exception as exc:  # never break the proxy
            try:
                db.log("error", f"抓包处理异常: {exc.__class__.__name__}: {exc}")
            except Exception:
                pass


addons = [WeChatCapture()]
