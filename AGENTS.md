# AGENTS.md · 公众号研究台（WeChat Content Studio）

本文件给接手的 AI 或开发者看：只凭本机资料就能继续改这个工具。项目版本见 `collector/config.py` 的 `APP_VERSION`（当前 0.5.1），作者常量也在那里。

## 目标

给个人公众号作者与流量主用的本地研究台：抓取/导入文章 → 拉取阅读、点赞、推荐、分享、收藏、留言 → 产出爆款倍数、四象限、选题研究、公众号画像与单篇拆解。数据只存本机，无云端、无遥测、无账号体系。

## 架构与模块

- `app.py`：FastAPI 路由与静态资源挂载；`run.py` 跨平台启动器（自动建 `.venv`、装依赖、启 uvicorn）；`mcp_server.py` → `collector/mcp_server.py`（stdio MCP，6 个工具）。
- `collector/config.py`：路径、端口、版本与作者常量；数据目录可用 `WX_COLLECTOR_DATA` 覆盖（默认 `BASE_DIR/data`）。
- `collector/db.py`：SQLite 建表/迁移、快照、评论、级联删除。
- `collector/fetcher.py`、`account_history.py`、`parser.py`：公开页抓取、历史文章翻页、正文解析、图片下载。
- `collector/session.py`、`wechat_metrics.py`、`capture_proxy.py`、`wechat_api.py`：微信会话保存/脱敏、cURL 解析、`getappmsgext` / `appmsg_comment` 批量刷新、mitmproxy 插件、官方接口。`collector/remote_sync.py`：本机抓包会话自动推送到远程实例（`/api/capture/push`，服务端用 `WX_SYNC_TOKEN` 校验）。会话里 `biz_keys` 按公众号缓存微信 4.x 的 profile_ext key，`fetch_account_history` 用 `session_for_biz()` 自动选目标号的 key（被拒时 `forget_biz_key()` 清掉并提示重开）。
- `collector/analytics.py`：分析层（v0.5.x 口径），`hot_report` / `quadrant_report` / `small_report` / `growth_report` / `share_report` / `topics_report` / `account_profile` / `article_insight`。
- `collector/tasks.py`：内存后台任务（进度/日志/取消）；`exporter.py`：导出；`collector/mcp_server.py`：MCP 工具。
- `static/`：原生 HTML/CSS/JS 前端（`index.html`、`style.css`、`app.js`，纯 SVG 图表，无构建步骤）。
- `install.bat` / `install.py`：Windows 一键安装脚本；`docs/10分钟抓包教程.md`：抓包教程；`docs/shots/v051/`：截图与动图。

## 开发约定

- 只用标准库 + `requirements.txt` 里的依赖（FastAPI、uvicorn、httpx、bs4、lxml、markdownify、openpyxl、jieba、pytest）；抓包另装 `requirements-capture.txt`（mitmproxy）。新增依赖要说明理由。
- 分析口径改动必须同步 `tests/` 与 README「核心指标口径」；口径是：爆款倍数 = 本篇阅读 ÷ 该账号此前最多 20 篇同位置可比文章中位阅读（`MIN_BASELINE_READ=50`、`HOT_MULTIPLE_MIN=3.0`、`MAX_COMPARABLE=20`、`MIN_CONFIDENT_SAMPLES=10`、`MIN_PRIOR_SAMPLES=5`）。
- 前端无框架、无构建：改 `static/index.html` / `app.js` / `style.css` 后 `node --check static/app.js`，并核对 JS 引用的 DOM id 在 HTML 中都存在。
- 文案与界面只写已实现的功能，不承诺未实现能力；不暴露会话敏感字段（默认折叠、接口脱敏）。
- 不引入默认开启的云端同步、遥测、授权码或后门；保持「本地运行、数据留本机」的边界（远程同步是用户显式配置的本机→自有服务器推送，默认关闭）。
- 测试文件名按字母序运行：分析类测试文件命名要排在 `test_core.py` 之后（如 `test_v05_analytics.py`），避免抢先设置 `WX_COLLECTOR_DATA` 影响其他测试。

## 测试

```bash
cd ~/Desktop/Dev/wechat-article-collector
.venv/bin/python -m pytest -q tests/      # 当前 68 passed
```

改了启动器/安装器时补跑 `tests/test_install.py`；改了分析口径时跑 `tests/test_v05_analytics.py`。

## 部署与运行

- macOS / Linux：`./start.sh`（首次自动建 `.venv` 装依赖）；Windows：双击 `install.bat`（一键安装）或 `start.bat`；Docker：`docker compose up -d --build`。默认监听 `127.0.0.1:8765`。
- 抓包助手：`./capture.sh` / `capture.bat`，监听 `127.0.0.1:8899`，步骤见 `docs/10分钟抓包教程.md` 与 `DEPLOY.md`。
- 本机正式源码在 `~/Desktop/Dev/wechat-article-collector`，旧目录 `~/WorkBuddy/2026-12-23-15-38-40/wechat-article-collector` 是迁移前快照，不要从旧目录启动，避免双开写同一数据库。迁移记录见 LifeOS《工具清单》与 `README.md` 的「备份、恢复与迁移」。

## 数据与权限

- 所有数据在 `data/`：`collector.db`、`media/`、`exports/`、`logs/`，已被 `.gitignore` 忽略，**不得提交**。数据库含微信会话凭据（`config` 表），不要输出、截图或外传到任何地方。
- 仓库为公开仓库（PolyForm Noncommercial 1.0.0）。提交与推送须用户明确授权；当前约定是本地修改 + 本地提交，**不自动 push**。远端推送因本机代理经常失败，必要时用 `git -c http.version=HTTP/1.1` 或 GitHub REST API，但都必须先经用户同意。
- 不要读取或修改项目外目录中的个人数据；不要执行未经授权的系统设置变更（证书、代理等仅在用户明确要求抓包时由用户自行执行）。

## 禁止操作

- 不提交 `data/`、`.venv/`、`docs/` 下被忽略的旧文档/截图；不把含真实会话、真实 token 的内容写进仓库或文档。
- 不删除旧目录（用户未确认）；不双开两个服务写同一数据库；不在迁移未验证前删除备份。
- 不伪造数据、不编造未验证的测试结论；未在 Windows 真机验证过的内容要标明「未实机验证」。
- 不更改 LICENSE 或作者署名；不加入隐藏收集、强制关注、授权校验等行为。

## 已知问题

- Windows 一键安装脚本的快捷方式创建与证书导入只在代码层校验，尚未在 Windows 真机完整跑过。
- `appmsg_token` 按文章发放且有时效（约 15–30 分钟）；评论接口只返回精选留言；阅读「10万+」截断为 100001。
- 增长类指标依赖同一篇文章至少两次快照；抓包相关接口随微信更新可能失效。

## 接续入口

1. 先读 `README.md`（功能、API、口径、备份恢复）与 `CHANGELOG.md`（已实现功能）。
2. 改代码前跑一遍 `pytest`，确认基线 68 passed；跑 `git status` 确认工作区干净。
3. 需要微信会话才能实测的接口，用隔离数据验证，不打印、不提交真实 token。
4. 需要登记到 LifeOS 工具清单时，用 `~/Desktop/Dev/Scripts/tool-registry/register.py wechat-article-collector`（先预览再 `--apply`，根目录 `tool.json` 的字段变化时同步）。
