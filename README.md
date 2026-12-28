# 公众号研究台 · WeChat Content Studio

<p>
  <img alt="version" src="https://img.shields.io/badge/version-v0.5.1-245C49">
  <img alt="python" src="https://img.shields.io/badge/Python-3.10%2B-245C49">
  <img alt="local" src="https://img.shields.io/badge/数据-只留在本机-245C49">
  <img alt="platform" src="https://img.shields.io/badge/平台-macOS%20%7C%20Windows%20%7C%20Linux%20%7C%20Docker-245C49">
  <img alt="license" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-245C49">
  <img alt="author" src="https://img.shields.io/badge/作者-刚刚好知道-245C49">
</p>

> 一个完全本地运行的公众号文章采集、互动数据回填与内容研究工具。
>
> 作者：**刚刚好知道**（GitHub：[@gghzd](https://github.com/gghzd) · 英文名 Gavin）　|　公众号：**刚刚好知道**

把公众号文章与关键互动数据收回自己的电脑，再用一套**口径透明**的分析方法回答几个问题：

- 哪篇是真的「爆款」？——不是跟全库比，而是跟**这个号自己的常态**比（爆款倍数）。
- 爆的是流量、传播、收藏、讨论还是认同？——五类爆款类型可多选。
- 哪些账号、选题、标题写法在持续产出高表现内容？——公众号画像、选题研究、四象限。
- 单篇为什么值得研究？——抽屉里的规则拆解与相似文章。

没有云端、没有授权码、没有设备绑定、没有水印；所有数据、会话、导出都在本机 `data/` 目录。

![公众号研究台演示动图：总览、公众号画像、爆款发现、四象限、选题研究、分享率分析](docs/shots/v051/demo.gif)

这是总览、公众号画像、爆款发现、阅读 × 传播四象限、选题研究和分享率分析的实际界面。完整逐页截图在[界面截图](#界面截图)。

这个工具是我自己研究公众号内容和选题时一点点攒出来的，从最初只能抓文章，到后来补上互动数据、爆款倍数和画像，功能还会继续更新。**新版本、使用教程和踩坑记录会首发在公众号「刚刚好知道」**，这个号平时主要写 AI 应用与工作方法，感兴趣的话欢迎关注；觉得工具好用，点个 Star 就是对我最大的鼓励。

---

## 目录

- [功能亮点](#功能亮点)
- [界面截图](#界面截图)
- [更新说明](#更新说明)
- [v0.5.0 更新（对照《优化建议》）](#v050-更新对照优化建议)
- [快速开始](#快速开始)
- [界面与功能](#界面与功能)
- [核心指标口径](#核心指标口径)
- [部署与跨平台](#部署与跨平台)
- [API 一览](#api-一览)
- [MCP 服务](#mcp-服务)
- [项目结构](#项目结构)
- [测试](#测试)
- [安全、隐私与使用边界](#安全隐私与使用边界)
- [已知限制与诚实说明](#已知限制与诚实说明)
- [备份、恢复与迁移](#备份恢复与迁移)
- [支持作者](#支持作者)
- [许可证与商业授权](#许可证与商业授权)
- [写在最后：关于作者](#写在最后关于作者)

---

## 功能亮点

| 能力 | 说明 |
|---|---|
| 文章 / 合集采集 | 粘贴任意公开文章链接或合集链接，批量抓取正文、图片、作者、发布时间、封面与视频引用；可逐项关闭正文 / 图片 / 视频采集 |
| 历史文章翻页 | 用你自己的微信会话按时间段拉取**任意公众号**的历史文章列表（修复 `can_msg_continue=0` 但 `next_offset` 仍前进的提前终止问题） |
| 互动数据 | 通过电脑版微信的本地抓包会话或粘贴 cURL，拉取阅读、赞、推荐（在看）、分享、收藏、留言数与评论正文，按篇绑定 `appmsg_token`，保留每次快照 |
| 远程同步 | 本机抓包、远程（NAS / 服务器）服务：在「数据同步」页填远程地址与同步口令后，抓包助手捕获到新会话或文章 token 时自动推送到远程，远程服务无需手工粘贴 cURL；服务端用 `WX_SYNC_TOKEN` 校验 |
| 官方接口 | 同步**你自己的公众号**已发布文章与官方统计 |
| 数据分析 | 爆款发现（爆款倍数 + 分级 + 类型）、阅读×传播四象限气泡图、低阅读基线账号爆款、发文表现 vs 实际阅读增长、分享率分析、选题研究（本地规则 + 可选大模型） |
| 公众号画像 | 账号表现趋势、发文时间热力图、内容类型分布、标题风格、爆款规律、对标账号横向对比 |
| 单篇拆解 | 文章抽屉内「数据分析」提供规则拆解（流量 / 传播 / 标题 / 正文 / 评论 / 原创方向），「相似文章」按共享标题关键词 + 同号加权 |
| 内容管理 | 公众号重命名 / 级联删除；文章筛选、分页、跨页勾选（「全选筛选结果（跨页）」一键选中当前筛选全部文章，翻页保留勾选）、批量刷新、批量 / 单篇删除；紧凑 / 标准表格密度 |
| 导出 | Markdown + HTML、TXT、JSON、Excel（含评论表）、批量 ZIP；「批量下载 ▾」下拉一键下载所选（支持跨页多选，单次最多 500 篇） |
| MCP | 6 个只读工具，供 AI 客户端读取本地文章库 |
| 后台任务 | 采集 / 历史抓取 / 互动刷新均为后台任务：总进度、当前篇目、成功失败数、实时日志、可取消 |
| Windows 一键安装 | 双击 `install.bat` 自动创建虚拟环境、安装核心依赖与抓包助手 `mitmproxy`、生成抓包根证书、创建桌面快捷方式；可选把根证书装进当前用户受信任根，不需要管理员权限 |

---

## 界面截图

> 以下均为 v0.5.1 实机截图，仅使用作者本人公众号的演示数据；点击任意图片可查看原图。

| 总览 | 公众号画像 |
|:---:|:---:|
| <a href="docs/shots/v051/01-dashboard.png"><img src="docs/shots/v051/01-dashboard.png" width="420" alt="总览"></a> | <a href="docs/shots/v051/02-profile.png"><img src="docs/shots/v051/02-profile.png" width="420" alt="公众号画像"></a> |
| 五张核心指标 + 趋势 / 排行 / 四象限 / 今日值得研究 | 表现趋势、发文时间热力图、内容类型、标题风格、对标对比 |

| 爆款发现 | 阅读 × 传播四象限 |
|:---:|:---:|
| <a href="docs/shots/v051/03-hot.png"><img src="docs/shots/v051/03-hot.png" width="420" alt="爆款发现"></a> | <a href="docs/shots/v051/04-quadrant.png"><img src="docs/shots/v051/04-quadrant.png" width="420" alt="四象限"></a> |
| 爆款倍数、六级分级、五类爆款类型与可信度标注 | 气泡 = 收藏量，颜色 = 公众号，中位数分界，点击预览 |

| 低阅读基线账号 | 发文表现 vs 实际阅读增长 |
|:---:|:---:|
| <a href="docs/shots/v051/05-small.png"><img src="docs/shots/v051/05-small.png" width="420" alt="低阅读基线账号"></a> | <a href="docs/shots/v051/06-growth.png"><img src="docs/shots/v051/06-growth.png" width="420" alt="增长趋势"></a> |
| 以阅读中位数为基线，支持样本数 / 分享率过滤与标题去重 | 两种趋势分开看，无多次快照时显示「—」而不是 0 |

| 分享率分析 | 选题研究 |
|:---:|:---:|
| <a href="docs/shots/v051/07-share.png"><img src="docs/shots/v051/07-share.png" width="420" alt="分享率分析"></a> | <a href="docs/shots/v051/08-topics.png"><img src="docs/shots/v051/08-topics.png" width="420" alt="选题研究"></a> |
| 各模块统计口径与分母透明可见 | 高频 / 高表现 / 上升选题、关键词与标题模式 |

| 文章库 | 数据同步 |
|:---:|:---:|
| <a href="docs/shots/v051/09-articles.png"><img src="docs/shots/v051/09-articles.png" width="420" alt="文章库"></a> | <a href="docs/shots/v051/10-metrics.png"><img src="docs/shots/v051/10-metrics.png" width="420" alt="数据同步"></a> |
| 筛选、分页、跨页全选、批量下载下拉与紧凑密度 | 会话敏感参数默认折叠脱敏，可一键清除 |

截图源文件位于 `docs/shots/v051/`；跨平台与容器部署说明见 [DEPLOY.md](DEPLOY.md)。

> 仓库不提交 `data/` 目录：文章库、公众号列表、微信会话（Cookie / appmsg_token）、指标快照、评论、图片和日志都只保留在本地，首次运行会自动创建并初始化。

---

## 更新说明

只记录功能相关更新；版本号、文档、截图等非功能改动合并为一句话。完整历史见 [CHANGELOG.md](CHANGELOG.md)。

### v0.5.1 · 2026-12-24

- **网站图标**：按 P005 品牌规范（「刚刚好知道」F 版头像：薄荷绿底、深蓝冷帽与红檐、弯眼笑脸、蓝色卫衣）新增 `static/favicon.svg`，并导出 `favicon.ico`（16 / 32 / 48）、16 / 32 PNG、`apple-touch-icon.png`、`icon-192 / 512` 与 `site.webmanifest`；侧栏品牌标记同步使用该图标。
- **「互动数据」页更名为「数据同步」**：统一导航、页面标题与引导文案；页面职责不变（微信会话配置 + 刷新阅读 / 赞 / 推荐 / 评论数据），操作按钮仍叫「刷新互动数据」。
- **Windows 证书与代理配置指引**：应用内「数据同步」页新增可折叠的 Windows 详细步骤（证书导入、系统代理、抓完恢复、常见问题）；`/api/capture/status` 按平台返回可复制的代理开关命令；`DEPLOY.md` 与下文「快速开始」补充完整 Windows 配置说明。
- **Windows 一键安装**：新增 `install.bat` + `install.py`，双击完成虚拟环境、核心依赖与 `mitmproxy` 安装、生成抓包根证书、创建桌面快捷方式，并可选择把根证书装进当前用户受信任根（无需管理员权限）；支持官方源失败自动改用清华镜像与 `--untrust-cert` 移除证书。

其他：版本号更新至 v0.5.1，README 与界面截图同步刷新。

---

## v0.5.0 更新（对照《优化建议》）

### 1. 分析口径：爆款倍数 + 分级 + 类型

- **爆款倍数** = 本篇阅读 ÷ 该账号**此前最多 20 篇可比文章**的阅读中位数。
  - 排除本篇自身；优先取同位置（头条只跟头条比、次条只跟次条比），同位置样本不足 5 篇时退回该号全部位置；
  - 可比样本 &lt; 10 篇标注「低可信度」；账号基线 &lt; 50 不计算倍数（显示「样本不足」）；
  - 综合爆款指数（阅读 × √相对均值倍数）保留为可选排序。
- **六级分级**：≥20 超级爆款 / 10–20 大爆款 / 5–10 爆款 / 3–5 潜力爆款 / 1–3 高于常态 / &lt;1 低于常态（另有「样本不足」）。
- **五类爆款类型（可多选）**：流量型、传播型、收藏型、讨论型、认同型，规则显式写死在 `collector/analytics.py` 的 `TYPE_RULES`，不按「头部 30%」人为划线。

### 2. 阅读 × 传播四象限气泡图

- X 轴默认阅读量（对数坐标），Y 轴默认分享率；可切换：爆款倍数、超均值倍数、收藏率、评论率、点赞率等；
- 气泡大小 = 收藏量，颜色 = 公众号，悬停显示完整指标，点击气泡预览文章；
- 以 X / Y 各自中位数划分四象限（优质爆款 / 高传播潜力 / 高阅读低传播 / 普通内容）；
- 总览页与「数据分析 → 四象限」均有，各自独立切换维度。

### 3. 发文表现趋势 vs 实际阅读增长趋势

- **发文表现趋势**：按文章发布日期统计当天发文数与这些文章的**累计阅读**（明确标注「不是当天新增阅读」）；
- **实际阅读增长趋势**：按每次刷新互动数据的采样日期，计算同一文章相邻快照的阅读增量；
- 没有多次快照时，累计增长 / 平均增长率 / 增量一律显示「—」而不是 0；
- 增长排行新增 **1h / 6h / 24h / 72h 里程碑**与**最近 24h 增量**列。

### 4. 选题研究修正

- 关键词至少出现 2 篇；全部账号视角下还需覆盖 2 个公众号或出现 ≥3 次，单次出现的词不再叫「高频词」；
- 拆为**高频选题**（文章数 + 账号覆盖）、**高表现选题**（爆款倍数中位数）、**上升选题**（近 7 天 vs 此前 7 天）；
- 爆款文章参考不再固定取头部 30%，改为**爆款倍数 ≥ 3**。

### 5. 总览重排

- 五张卡：文章总数、有效公众号（有效 / 已添加 · 空账号数）、区间总阅读、发现爆款、平均分享率，均带环比；
- 发文量与阅读表现趋势（柱 + 线组合图）、公众号表现排行、爆款四象限、热门选题、今日值得研究表；
- 资源与来源统计（来源分布、互动画像、最近入库）折叠展示；
- 区分**有效账号 / 空账号**、**评论计数（接口留言数）与已抓取评论正文**。

### 6. 布局、表格与配色

- 侧栏可折叠（64px，记忆偏好）；宽屏侧栏 200px；统一 SVG 导航图标；
- 数字列右对齐不换行；文章标题最多两行，悬停显示全文；表格支持紧凑 / 标准密度切换；
- 导出合并为「导出 ▾」下拉；文章库新增**收藏**与**分享率**列；排行前三突出；
- 新配色：主色 `#245C49`、背景 `#F6F7F5`、卡片 `#FFFFFF`、正文 `#19251F`、辅助 `#68756E`、高表现 `#D97706`、超级爆款 `#DC2626`、普通数据 `#64748B`；减少阴影、等宽数字。
- 侧栏页脚署名：`by 刚刚好知道 · gghzd`。

### 7. 新增「公众号画像」页

从「公众号」页点击任意账号的「画像」进入：

- 账号表现趋势（发文数 + 阅读中位数组合图）、KPI 与发文频率；
- 发文时间热力图（星期 × 小时，可切换发文数 / 阅读中位数 / 分享率；有阅读数据样本不足 10 篇时只展示分布、不推断最佳时段）；
- 内容类型分布（规则分类：产品测评 / 工具推荐 / 使用教程 / 新闻热点 / 行业观点 / 个人经历 / 商业合作 / 其他）；
- 标题风格分析（平均长度、含数字、疑问句式、第一人称、强情绪表达 + 常见标题模式）；
- 账号爆款规律观察与 Top 文章；
- 对标账号对比：多账号横向表格，同时展示**原始值**与 **0–100 相对分**（阅读表现、传播能力、收藏价值、讨论度、稳定性、爆款率）。

### 8. 小号爆款 → 低阅读基线账号

- 改称「低阅读基线账号」，基线从「平均阅读」改为**阅读中位数**（更抗单篇爆款干扰）；
- 新增最低样本数、分享率过滤、排除重复转载标题（同标题只保留表现更优的一篇）；
- 池内账号标注可信度（可比文章不足 10 篇为低可信度）；界面说明「阅读基线低不等于粉丝少」。

### 9. 文章抽屉「数据分析」「相似文章」

- 「数据分析」：阅读 / 爆款倍数 / 分级 / 分享率 KPI、账号基线与可信度、规则拆解（流量、传播结构、标题结构、正文长度与开头、评论区情况、可延伸原创方向、明确标注为**推测非因果**）；
- 「相似文章」：共享标题关键词 + 同公众号加权的相似列表，可直接点击打开。

### 10. 具体问题修复

- 分享率分析新增「统计口径与分母」卡片：KPI / 公众号 / 量级 / 分布使用全部有阅读数据的文章，排行榜与分布桶仅统计达到最低阅读的样本，并分别显示篇数与合计阅读；
- 「数据同步」页默认隐藏敏感会话参数（折叠展示脱敏值）；
- 增长模块无数据统一显示「—」。

### 11. 差异化方向的落地程度

- 已实现：低门槛关键词候选、单篇规则拆解、相似文章、四象限、账号画像；
- **未实现**：语义聚类式的「选题机会发现」与真正的 AI 深度拆解（当前单篇拆解是本地规则版；大模型仅用于可选的选题研究报告）。这些留作后续方向，现有规则结论均应按「相关性提示」理解。

---

## 快速开始

环境要求：macOS / Linux / Windows，Python 3.10+（也可用 Docker）。

**Windows 首次使用：双击 `install.bat` 一键安装**（约 2–5 分钟）：自动创建 `.venv`、装齐核心依赖与抓包助手 `mitmproxy`、生成抓包根证书，并在桌面创建「公众号研究台」「公众号研究台（抓包助手）」两个快捷方式；还会询问是否把 mitmproxy 根证书装进**当前用户**的受信任根证书颁发机构（不需要管理员权限，之后可用 `.venv\Scripts\python.exe install.py --untrust-cert` 删除）。没装 Python 时，脚本会尝试用 `winget` 自动安装或打开官方下载页。

```bash
cd wechat-article-collector
./start.sh            # macOS / Linux：启动 http://127.0.0.1:8765，首次自动建 venv、装依赖并打开浏览器
# Windows：跑过一次 install.bat 后，双击桌面「公众号研究台」或 start.bat（或执行 py -3 run.py）
# Docker：docker compose up -d --build
```

常用参数：`./start.sh --port 9000`、`./start.sh --host 0.0.0.0`（局域网访问，无认证慎用）、`./start.sh --no-open`。

抓包助手是独立进程，需要互动数据时另开终端运行（首次自动安装 `mitmproxy`）：

```bash
./capture.sh          # macOS / Linux：监听 127.0.0.1:8899，被动捕获电脑版微信打开文章时的数据
# Windows：双击 capture.bat（或执行 .\capture.bat）；一键安装后双击桌面「公众号研究台（抓包助手）」
```

#### Windows 抓包：证书与代理配置

Windows 需要把 mitmproxy 根证书装进 **受信任的根证书颁发机构**，并临时打开系统代理（已用 `install.bat` 并选 Y 信任根证书的，可直接从第 3 步开始）：

1. **启动抓包助手**：双击项目目录里的 `capture.bat`（首次会自动在 `.venv` 安装 `mitmproxy`），保持窗口运行并等待出现监听 `127.0.0.1:8899`。
2. **导入根证书**：按 `Win + S` 搜索 PowerShell，右键以管理员身份运行，执行：

   ```powershell
   Import-Certificate -FilePath "$env:USERPROFILE\.mitmproxy\mitmproxy-ca-cert.cer" -CertStoreLocation Cert:\LocalMachine\Root
   ```

   也可以打开代理后访问 `http://mitm.it` 下载 Windows 证书，双击安装到「本地计算机 → 受信任的根证书颁发机构」（**不要**装到「个人」；火狐浏览器需在设置中单独导入）。
3. **打开系统代理**：打开「设置 → 网络和 Internet → 代理 → 手动设置代理」，打开「使用代理服务器」，地址填 `127.0.0.1`、端口填 `8899` 后保存；或用 PowerShell 执行：

   ```powershell
   $k='HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
   Set-ItemProperty $k ProxyEnable 1
   Set-ItemProperty $k ProxyServer '127.0.0.1:8899'
   ```

   验证：`curl.exe -x http://127.0.0.1:8899 http://mitm.it` 能返回页面即代理生效。
4. **抓取会话**：在电脑版微信里打开任意公众号文章（必要时重启微信），回到研究台的「数据同步」页点「刷新状态」，显示「会话可用」后再刷新指标。
5. **用完恢复**：关闭抓包窗口；在「设置 → 代理」关闭「使用代理服务器」（或执行 `Set-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' ProxyEnable 0`）；建议同时运行 `certlm.msc`，在「受信任的根证书颁发机构 → 证书」中删除 mitmproxy 证书。

完整步骤、命令与常见问题（证书不受信任、抓不到微信请求、端口占用等）见 [DEPLOY.md 的 Windows 章节](DEPLOY.md#5-windows抓包证书与系统代理配置)。

> 不想配置代理和证书时，可以直接在「数据同步」页粘贴电脑版微信请求的 cURL 导入会话。
>
> 第一次操作？照着 [10 分钟抓包教程](docs/10分钟抓包教程.md) 一步步做：6 个步骤都写了「看到什么算成功」，附 14 条排错表和一页纸速查。

数据目录：

```
data/
├── collector.db          # SQLite：公众号、文章、指标快照、评论、图片、导出记录、配置、日志
├── media/<文章id>/       # 下载到本地的图片（含封面）
└── exports/              # 导出的 md / html / txt / json / xlsx / zip
```

---

## 界面与功能

### 总览

五张核心指标卡（带环比）→ 发文量与阅读表现趋势（柱 = 发文数，线 = 累计阅读）→ 公众号表现排行 → 爆款文章四象限 → 热门选题 → 今日值得研究表 → 折叠的「资源与来源统计」。

### 公众号 / 公众号画像

- 公众号页：有效 / 空账号、媒体资源、文章与互动数据覆盖；表格含分类、标签、阅读中位数、平均阅读、分享率，操作含「画像」「查看文章」「分类/标签」「重命名」「删除」。
- 分类与标签：「分类」是单个分组（如科技数码 / 个人成长，留空为未分类），「标签」可多个（逗号分隔），在「分类/标签」弹窗里编辑，已有分类 / 标签可点选；文章库左侧目录按分类树状展示公众号，并可按标签筛选文章；文章接口支持 `category` / `tag` 精确筛选。
- 画像页：见上文「新增公众号画像页」。

### 文章库

- **左侧树状公众号目录**：按「分类 → 公众号」两级展示（未分类的号归入「未分类」），可折叠、可搜索名称 / 分类 / 标签；顶部「全部文章」查看全库，底部列出全部标签，点分类 / 账号 / 标签直接筛选右侧文章；
- 筛选：关键词、公众号、标签、发布日期区间；**数据筛选**支持阅读区间（最低 / 最高）以及赞、推荐、分享、收藏、评论的下限（如「阅读 ≥ 10000」）；筛选条件变化自动清空已勾选项；
- 排序：点表头按 **发布时间、抓取时间、阅读、赞、推荐、分享、收藏、分享率、评论数** 升 / 降序排列（再点切换方向），跨页全选的 id 顺序跟随当前排序；
- 分页；跨页勾选（页内「当页全选」、一键「全选筛选结果（跨页）」，翻到第 2、3 页仍保留已勾选的，筛选条件变化时自动清空）；「刷新互动数据」「批量下载 ▾」「紧凑密度」「删除所选」；
- 表格列：标题（+ 摘要）、公众号、发布时间、抓取时间、阅读、赞、推荐、分享、收藏、分享率、评论数、来源、操作；
- 行内操作：预览、MD、HTML、删除。

### 文章预览抽屉

五个标签页：

1. **渲染正文**：本地图片走 `/media`，视频引用卡片；
2. **Markdown**：原文 Markdown；
3. **评论**：精选留言、回复、置顶、点赞与时间；区分「留言数」与「已抓取正文」；
4. **数据分析**：本地规则拆解（见上）；
5. **相似文章**：共享标题关键词 + 同号加权。

底部可单篇刷新互动数据、导出、删除、打开原文。

### 采集中心

- 链接采集：文章 / 合集链接、采集选项（获取正文、下载图片、获取视频引用、展开合集、最多篇数）、后台任务进度与日志；
- 公众号历史文章：已添加过的公众号直接在下拉框选（自动填入 `__biz`），新号填任意一篇文章链接或 `__biz`，选起止日期、最多翻页与篇数，先「仅预览文章列表」再「抓取正文」；微信 4.x 的会话 key **按公众号发放**，抓哪个号先在那个号打开一次任意文章——工具会**按公众号记住打开过的 key**（会话状态里列出「已记住 key 的公众号」），之后切到别的号，再抓之前打开过的号的历史文章会自动换回它自己的 key，不用反复切回；只有从未打开过（或 key 已失效）的号才会提示先去打开它的文章；
- 翻页终止以 `next_offset` 是否前进为准，并带「连续两页无新文章」保护。

### 数据同步（原「互动数据」）

- 会话管理：抓包捕获或粘贴 cURL / 原始请求导入；敏感参数默认折叠脱敏；可清除会话；
- 远程同步（可选）：在**本地电脑**的「数据同步」页填远程研究台地址和同步口令，保存后抓包助手抓到新会话或文章 token 会自动推送到远程（`POST /api/capture/push`，服务端要设置环境变量 `WX_SYNC_TOKEN`，远程地址走 HTTPS）；也可点「立即推送」手动推一次；
- 刷新互动数据：最近 N 篇、已选文章、预览抽屉单篇刷新；先绑定了 `appmsg_token` 的文章直接调用 `getappmsgext`，未在微信打开过的文章直接提示 `no_article_token` 且不发请求；
- 展示刷新结果明细、评论抓取情况、字段来源说明与调用日志。

### 数据分析

六个标签页：爆款发现、四象限、小号爆款（低阅读基线账号）、阅读增长趋势、分享率分析、选题研究。统一支持时间范围与公众号筛选；选题研究底部可选接入 OpenAI 兼容大模型。

### 接口与说明

- 微信公众平台官方接口同步（已发布文章、互动统计）；
- MCP 配置一键复制；
- 工具边界与使用说明。

---

## 核心指标口径

> 所有分析均在本地 SQLite 上实时计算，不调用外部服务；结论是相关性提示，不代表因果。

| 指标 | 口径 |
|---|---|
| 爆款倍数 | 本篇阅读 ÷ 该账号此前最多 20 篇可比文章（不含本篇、优先同位置）的阅读中位数；样本 &lt;10 篇低可信度；基线 &lt;50 不计算 |
| 分级 | ≥20 超级爆款 / 10–20 大爆款 / 5–10 爆款 / 3–5 潜力爆款 / 1–3 高于常态 / &lt;1 低于常态 / 样本不足 |
| 综合爆款指数 | 阅读 × √相对均值倍数（相对均值 = 本篇阅读 ÷ 账号全部历史平均阅读）；可选排序 |
| 爆款类型 | 流量型（倍数 ≥3 或阅读 ≥ 均值 3 倍）、传播型（分享率 ≥3% 且分享 ≥5）、收藏型（收藏率 ≥2% 且收藏 ≥5）、讨论型（评论率 ≥1% 且评论 ≥5）、认同型（点赞率 + 推荐率 ≥3% 且合计 ≥5），可多选 |
| 四象限 | 以筛选样本内 X、Y 各自中位数为分界；气泡 = 收藏量；坐标与中位数实时计算 |
| 低阅读基线账号 | 账号阅读中位数 ≤ 上限且样本数达标；命中 = 单篇阅读 ≥ 该号阅读中位数 × 倍数（可加最低阅读、最低分享率、标题去重） |
| 发文表现 | 按发布日期统计当天发布文章的累计阅读（不是当天新增） |
| 实际阅读增长 | 同一文章相邻采样快照的阅读增量；至少 2 次快照才可计算；里程碑取发布后 1h / 6h / 24h / 72h 内最近一次快照 |
| 分享率 | 分享数 ÷ 阅读数；整体口径覆盖全部有阅读数据文章，排行榜仅统计达到最低阅读的样本（页面明示） |
| 选题关键词 | 至少出现 2 篇；全部账号视角下还需覆盖 2 个公众号或出现 ≥3 次；高表现按爆款倍数中位数，上升按近 7 天 vs 此前 7 天 |
| 账号画像内容类型 | 规则分类：按标题 + 摘要命中关键词，优先级：产品测评 → 工具推荐 → 使用教程 → 新闻热点 → 行业观点 → 个人经历 → 商业合作 → 其他 |
| 对标相对分 | 各维度原始值 ÷ 全部账号该维度最大值 × 100；稳定性 = 1 / (1 + 阅读量变异系数) × 100 |

---

## 部署与跨平台

- `start.sh` / `start.bat` / `run.py`：跨平台启动器（建 venv、装依赖、启动 uvicorn、可选自动开浏览器）；
- `capture.sh` / `capture.bat` / `capture.py`：抓包助手；
- `Dockerfile` / `docker-compose.yml`：容器部署；
- 完整说明见 [DEPLOY.md](DEPLOY.md)。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WX_COLLECTOR_DATA` | `./data` | 数据目录（数据库、媒体、导出） |
| `WX_COLLECTOR_EXPORT_DIR` | `<数据目录>/exports` | 导出目录 |
| `WX_COLLECTOR_PORT` | `8765` | 服务端口（默认仅监听 `127.0.0.1`） |
| `WX_CAPTURE_PORT` | `8899` | 抓包助手端口（仅监听 `127.0.0.1`） |
| `WX_SYNC_TOKEN` | 空 | 仅远程实例设置：允许本机抓包助手推送会话的共享口令；留空则 `POST /api/capture/push` 一律拒绝 |

---

## API 一览

### 页面与基础

| 方法与路径 | 说明 |
|---|---|
| `GET /` | 研究台界面 |
| `GET /api/stats?days=30` | 总览数据：`overview`、`daily`、`insights`、`top_accounts`、`recent_articles`、`app`（版本与作者信息） |
| `GET /api/accounts` | 公众号列表（含分类 `category`、标签 `tags` 数组、文章数、有指标数、中位阅读、分享率等） |
| `PATCH /api/accounts/{id}` | 修改公众号：`name`、`category`、`tags`（可只传其中一项，标签支持数组或逗号分隔字符串） |
| `DELETE /api/accounts/{id}` | 级联删除公众号及其文章、图片、快照、评论、视频 |
| `GET /api/articles` | 文章筛选分页：`q`、`account`、`category`（`__none__` 表示未分类）、`tag`、`date_from`、`date_to`、`min_read` / `max_read`、`min_like` / `min_wow` / `min_share` / `min_fav` / `min_comment`、`sort`（`publish_ts / fetched_at / updated_at / read_count / like_count / wow_count / share_count / fav_count / comment_count / share_rate`）、`order`（`asc / desc`）；返回 `total`、`items`（含 `fetched_time`）、`ids` |
| `GET /api/articles/{id}` | 文章详情（正文、Markdown、评论、视频等） |
| `DELETE /api/articles` | 批量 / 单篇删除 |
| `POST /api/export`、`GET /api/download` | 导出与下载 |
| `GET /api/logs` | 调用日志 |

### 采集与任务

| 方法与路径 | 说明 |
|---|---|
| `POST /api/collect` | 提交链接 / 合集采集任务 |
| `POST /api/collect/resolve` | 仅解析第一个合集链接 |
| `POST /api/history/preview` / `POST /api/history/collect` | 公众号历史文章预览 / 采集 |
| `POST /api/official/sync` / `POST /api/official/stats` | 官方接口同步 |
| `GET /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/cancel` | 任务列表 / 快照 / 取消 |

### 会话与互动数据

| 方法与路径 | 说明 |
|---|---|
| `GET /api/capture/status` | 抓包会话状态（脱敏） |
| `POST /api/capture/import` / `POST /api/capture/clear` | 导入 cURL / 清除会话 |
| `POST /api/capture/push` | 远程实例接收本机推送的会话（请求头 `X-Sync-Token`，与 `WX_SYNC_TOKEN` 一致） |
| `GET /api/remote/config` · `POST /api/remote/config` · `POST /api/remote/sync` | 本机查看/保存/清除远程同步配置，立即推送一次 |
| `POST /api/metrics/refresh` | 刷新互动数据（默认同步；`async_mode: true` 返回任务） |

### 分析（v0.5.0 口径）

| 方法与路径 | 说明 |
|---|---|
| `GET /api/analytics/hot` | 爆款发现：`days`、`account`、`min_read`、`min_multiple`、`sort=multiple\|hot\|read\|ratio\|engagement\|share`、`limit`；返回 `summary`（含 `grade_counts`、`type_counts`、`hot_count`、`super_count`）与逐篇 `multiple / grade / hot_types / baseline_* / confidence` |
| `GET /api/analytics/quadrant` | 四象限：`x`、`y`（`read / multiple / ratio / share_rate / fav_rate / comment_rate / like_rate / engagement_rate`）、`days`、`account`、`min_read`、`limit`；返回 `axes`、`medians`、`quadrants`、`accounts`、`points`、`sample` |
| `GET /api/analytics/small` | 低阅读基线账号：`max_avg_read`、`min_multiple`、`min_read`、`min_share_rate`、`min_account_articles`、`dedupe`；返回 `pool`、`items`、`summary` |
| `GET /api/analytics/growth` | 增长：返回 `publish_daily`、`actual_daily`，`items` 含 `milestones{h1,h6,h24,h72}`、`last_24h_growth`；无可比数据时 `total_growth / avg_growth_rate` 为 `null` |
| `GET /api/analytics/share` | 分享率：`min_read`；返回 `summary`、`scope`（含 `notes`）、`accounts`、`by_read_level`、`buckets`、`top_rate`、`top_share` |
| `GET /api/analytics/topics` | 选题：`min_count`、`limit`；返回 `frequent`、`performance`、`rising`、`keywords`、`patterns`、`hot_articles`、`suggestions`、`stats` |
| `GET /api/accounts/{id}/profile` | 公众号画像：`kpis`、`trend`、`frequency`、`heatmap`、`content_types`、`title_style`、`hot_patterns`、`compare` |
| `GET /api/articles/{id}/insight` | 单篇拆解与相似文章：`insight`、`similar`、`disclaimer` |

### 选题大模型（可选）

| 方法与路径 | 说明 |
|---|---|
| `GET /api/ai/config` | 查看配置（Key 只回显掩码） |
| `POST /api/ai/config` | 保存 / 清除配置（`clear_key`） |
| `POST /api/analytics/topics/ai` | 生成 AI 选题报告（OpenAI 兼容 `/chat/completions`，超时 90 秒） |
| `GET /api/mcp-info` | 返回本机 MCP 配置片段 |

---

## MCP 服务

只读本地 `data/collector.db`，不发起网络请求。共 6 个工具：

| 工具 | 说明 |
|---|---|
| `collector_status` | 库状态、文章 / 公众号 / 图片数量、导出目录、最近日志 |
| `accounts_list` | 公众号列表、文章数、最新发布时间、总阅读 / 点赞 |
| `articles_search` | 按公众号、关键词、日期范围检索，支持 limit / offset |
| `article_content` | 按 id 或标题片段取正文，含阅读 / 点赞 / 在看 / 评论与更新时间 |
| `article_comments` | 按 id 或标题片段取已抓取评论（含回复、置顶、点赞、时间） |
| `stats_daily` | 近 N 天每日发文数与阅读合计 |

在「接口与说明」页复制配置到你的 AI 客户端即可。

---

## 项目结构

```
wechat-article-collector/
├── app.py                     # FastAPI 路由 + 静态资源
├── mcp_server.py              # MCP stdio 入口
├── AGENTS.md                  # AI 接续开发说明（目标、架构、约定、测试、数据权限）
├── tool.json                  # 本机 Dev 工具登记元数据
├── run.py / capture.py        # 跨平台启动器
├── start.sh / start.bat       # 一键启动
├── capture.sh / capture.bat   # 一键启动抓包助手
├── install.bat / install.py   # Windows 一键安装（虚拟环境、依赖、抓包证书、桌面快捷方式）
├── Dockerfile / docker-compose.yml / DEPLOY.md
├── CHANGELOG.md               # 功能更新说明
├── LICENSE                    # PolyForm Noncommercial License 1.0.0
├── COMMERCIAL.md              # 商业授权说明
├── SPONSOR.md                 # 自愿赞赏方式
├── .github/FUNDING.yml        # GitHub 赞助入口
├── collector/
│   ├── config.py              # 路径、端口、版本与作者常量
│   ├── db.py                  # SQLite 建表 / 迁移、快照、评论、级联删除
│   ├── parser.py              # 链接规范化、正文解析、视频引用、HTML→Markdown
│   ├── fetcher.py             # 公开页抓取、图片并发下载、批量采集
│   ├── account_history.py     # 历史文章翻页与采集
│   ├── tasks.py               # 内存后台任务：进度 / 日志 / 取消
│   ├── analytics.py           # 分析层（v0.5.x 口径：倍数 / 分级 / 类型 / 四象限 / 画像 / 拆解）
│   ├── session.py             # 微信会话本地保存 / 脱敏 / 清除
│   ├── wechat_metrics.py      # cURL 解析、getappmsgext / appmsg_comment、批量刷新
│   ├── capture_proxy.py       # mitmproxy 插件
│   ├── wechat_api.py          # 公众平台官方接口
│   ├── exporter.py            # 导出
│   └── mcp_server.py          # MCP 工具实现
├── static/                    # 原生 HTML / CSS / JS（八视图 + 纯 SVG 图表）、P005 品牌网站图标
├── tests/                     # pytest
└── docs/
    ├── 10分钟抓包教程.md      # 首次配置抓包的分步教程（Windows 为主，附 macOS / Linux 速查）
    ├── shots/v051/            # 界面截图（仅含作者本人公众号的演示数据）
    └── sponsor/wechat-pay.jpg # 微信赞赏收款码
```

技术栈：Python 3 · FastAPI · uvicorn · httpx · BeautifulSoup / lxml · markdownify · openpyxl · jieba · SQLite；可选 mitmproxy。

---

## 测试

```bash
.venv/bin/python -m pytest -q tests/
```

当前 **71 项通过**（`tests/test_install.py` 覆盖 Windows 一键安装脚本的参数、pip 命令与 PowerShell 脚本转义；`tests/test_v05_analytics.py` 覆盖 v0.5.x 分析口径与文章库 / 公众号管理）：

- 爆款倍数、六级分级、五类爆款类型（多选）、低可信度与低基线不计算；
- 四象限坐标轴 / 中位数 / 象限计数 / 气泡与限流；
- 增长报告：无多次快照时 `null` 而非 0、跨日实际增量、1h/6h/24h/72h 里程碑与最近 24h 增量；
- 选题最少出现篇数、全部账号视角的覆盖规则、单账号视角与阈值收紧；
- 低阅读基线账号池：中位数口径、最少样本、分享率过滤、同标题去重保留更优者；
- 公众号画像：KPI、内容类型、标题风格、热力图（168 格）、账号规律、对标原始值与相对分；
- 单篇拆解（指标 / 观察 / 方向 / 免责声明）与相似文章；
- 总览洞察环比；
- 新增与变更的 API 路由（含 404、作者署名、页面版本）；
- 文章库：抓取时间字段、按列排序（含分享率计算列、非法字段回落）、数值区间筛选、分类 / 标签精确筛选；公众号分类 / 标签的 PATCH 局部更新与规范化；
- Windows 安装器：版本判断、pip 命令、PowerShell 脚本单引号转义、只操作 `CurrentUser` 证书存储、非 Windows 跳过与批处理返回码。

---

## 安全、隐私与使用边界

- **会话只在本机**：保存在 `data/collector.db` 的 `config` 表，只用于向 `mp.weixin.qq.com` 发请求；`/api/capture/status` 只返回脱敏字段，页面默认折叠敏感参数，可一键清除会话。仓库不包含任何本地数据库或会话数据（`data/` 已列入 `.gitignore`）。
- **没有云端**：除 `mp.weixin.qq.com`、`api.weixin.qq.com`、图片 CDN 外不连接任何服务。唯一例外是你主动配置的 OpenAI 兼容 `base_url`：只有点击「生成 AI 选题报告」时才发送本地统计摘要（关键词、标题模式、爆款样本）；Key 存在本地 `config` 表、只回显掩码、可随时清除；不配置则完全不联网。
- **抓包是显式可选的**：不运行 `capture.sh`、不导入 cURL 时，不读取微信客户端流量、不设置系统代理、不安装证书。启用后请自行安装并信任 mitmproxy 根证书，用完关闭系统代理。
- **风险提示**：通过会话拉取互动数据 / 评论属于对微信客户端接口的复用，可能违反平台使用条款，并存在账号受限或接口变更的风险；工具已内置限速与失效即停，请自行控制频率与范围，仅用于个人备份、研究或已获授权的内容，不要用于批量商业监控。
- **不做的事**：不绕过验证码 / 付费内容；不伪造签名；没有账号池、云端排队、授权码、设备绑定；不采集付费文章全文。

---

## 已知限制与诚实说明

- **增长类指标依赖多次快照**：同一篇文章需在不同时间刷新 ≥2 次互动数据，否则增长排行为空、增长率显示「—」是正常现象。
- **四象限与画像属于相关性展示**：中位数分界、象限命名、爆款规律均为规则归纳，不是因果结论；样本不足时页面会提示低可信度。
- **小号爆款**：口径上称「低阅读基线账号」，阅读基线低不等于粉丝少；改版后界面标题仍保留「小号爆款」标签名，但说明与指标均按中位数口径。
- **选题关键词是词频 / 词性规则**：可能出现「发给」「代码」等泛词，且不含语义聚类；「选题机会发现」类语义能力尚未实现，规则建议仅供参考。
- **单篇拆解为本地规则版**：未使用大模型深度分析；大模型仅用于可选的选题研究报告，其输出中的因果表述也需自行判断。
- **未实现项**：语义聚类、跨账号内容去重（除小号标题去重外）、最佳发文时间的因果推断、自动追热点等。
- **抓取限制**：`appmsg_token` 按文章发放且有时效（通常 15–30 分钟）；评论接口只返回精选留言（最多 100 条）；阅读「10万+」被截断为 100001；视频仅保存引用与封面，不下载 mp4；公开页面触发「环境异常」等校验时只报错不绕过。
- **删除不可恢复**：删除公众号会级联删除其文章、图片、快照、评论与视频引用；任务记录仅存内存，重启后清空。
- 公开页面与微信接口可能随平台更新而变化，如字段有差异可在 `collector/wechat_metrics.py` 的别名映射中补充。

---

## 备份、恢复与迁移

**数据在哪**：运行数据全部在项目目录的 `data/` 下——`collector.db`（SQLite：账号、文章、快照、会话配置）、`media/`（正文图片与视频封面）、`exports/`（导出文件）、`logs/`。源码、`data/`、`.venv/` 三者分开：`.venv/` 可以随时重建，值得备份的只有 `data/` 和源码。也可以用环境变量 `WX_COLLECTOR_DATA=/path/to/data` 把数据目录指到别处（`WX_COLLECTOR_EXPORT_DIR` 可单独指定导出目录）。

**备份**：

```bash
# 最稳：先停服务，再冷备份数据库并复制整个 data/
sqlite3 data/collector.db ".backup '/path/to/backup/collector.db'"
rsync -a data/ /path/to/backup/data/

# Windows（PowerShell，服务已停）：
# Copy-Item data\* D:\backup\data\ -Recurse
```

不停服务时也可以用 `sqlite3 .backup` 拿一致性数据库快照，但 `media/` 里正在写入的图片可能不完整；重要备份前先停服务。会话（`appmsg_token`、`pass_ticket` 等）明文存在 `collector.db` 的 `config` 表里，备份文件请按凭据保管，不要放进公开仓库或公共网盘。

**恢复 / 换机**：

1. 新机器装 Python 3.10+，拿到同版本源码（`git clone` 或解压备份）；
2. 把备份的 `data/`（至少 `collector.db` 与 `media/`）拷回 `data/`；
3. 运行 `./start.sh`（Windows 双击 `install.bat` 或 `start.bat`）重建 `.venv` 并安装依赖；
4. 打开 `http://127.0.0.1:8765`，账号、文章、快照都在；抓包会话若已失效，重新抓一次或粘贴 cURL 即可。

**迁移源码目录**（本机正式源码在 `~/Desktop/Dev/wechat-article-collector`，规范见 LifeOS《工具开发管理》）：停旧服务 → 备份 `data/`（含 `sqlite3 .backup` 冷备）→ 复制源码与 `data/`，不带 `.venv/` → 新目录重装依赖、跑 `pytest` 验证 → 只从新目录启动，旧目录保留不双开。2026-12-26 迁移前的完整快照在 `~/Library/Application Support/LifeOS-Backups/20261226-2058-wechat-article-collector/`。

**停用与卸载**：工具没有后台服务、定时任务、开机自启或云端账号，删目录即卸载。

1. 停服务：终端窗口 `Ctrl+C`；或用 `lsof -nP -iTCP:8765 -sTCP:LISTEN`（macOS / Linux）/ 任务管理器（Windows）找到进程结束；
2. 若开过抓包：关掉 `capture.sh` / `capture.bat` 窗口，关闭系统代理（macOS：系统设置 → 网络 → 代理；Windows：设置 → 网络和 Internet → 代理），并删除已信任的 mitmproxy 根证书（Windows：`.venv\Scripts\python.exe install.py --untrust-cert`；macOS：在「钥匙串访问」中删除 mitmproxy 证书）；
3. 清除会话：在「数据同步」页点「清除会话」，或删除 `~/.mitmproxy/`；
4. 删除项目目录。`data/` 里有你的文章与数据库，删除前先确认是否已备份；
5. 重新启用：找回源码与 `data/`，按上面「恢复 / 换机」步骤即可。

---

## 支持作者

这个工具会继续免费提供给个人与个人创作者使用。如果它确实帮你节省了时间、找到了选题，欢迎自愿赞赏支持后续维护与更新——**赞赏完全自愿，不影响任何功能、更新与使用**。

<p>
  <a href="SPONSOR.md"><img src="docs/sponsor/wechat-pay.jpg" alt="微信支付收款码（收款方：刚刚好知道）" width="260"></a>
</p>

- 微信扫码即可，收款方显示为「刚刚好知道（**刚）」，是作者本人；
- 赞赏不是购买商业授权，商业用途请看 [商业授权说明](COMMERCIAL.md)；
- 不想赞赏也欢迎点个 Star、把项目分享给需要的朋友，或提 Issue 告诉我你想要的分析口径。

---

## 许可证与商业授权

本项目采用 **[PolyForm Noncommercial License 1.0.0](LICENSE)**（源码公开、非 OSI 开源）：

- **免费**：个人学习、研究、兴趣项目，以及个人创作者运营自己公众号的选题与分析（含流量主、赞赏、广告等平台分成）；
- **需要商业授权**：企业或团队内部使用、代运营 / 咨询 / 培训、转售、打包进付费产品或服务、去除署名后再分发等；
- **保留署名**：分发本软件或其修改版时，请保留 `LICENSE`、`Required Notice` 与作者署名（刚刚好知道 / gghzd）。

商业授权的适用范围与联系方式见 [COMMERCIAL.md](COMMERCIAL.md)。对外交付内容只包含仓库中已实现的功能。

---

## 写在最后：关于作者

我是**刚刚好知道**（GitHub [@gghzd](https://github.com/gghzd)，英文名 **Gavin**）。

平时喜欢研究公众号的内容、选题和增长，也喜欢把反复要做的事情做成顺手的小工具。这个项目最早只是我给自己搭的一个「选题工作台」：想看清楚一个号自己的常态是什么、哪篇算真的爆、哪些选题值得继续写。后来越补越多，就有了现在的采集、互动数据、爆款倍数、四象限、公众号画像和选题研究。

如果你也在做公众号，或者单纯对内容分析感兴趣，欢迎来公众号找我：

- **微信公众号：刚刚好知道** —— 在微信里搜一搜「刚刚好知道」就能找到。这个号主要写 **AI 应用与工作方法**，也会发像这个项目一样的动手复盘和工具实测；这个工具的后续更新、使用教程和口径调整会优先发在公众号里。
- **GitHub：[@gghzd](https://github.com/gghzd)** —— 如果这个项目帮到了你，欢迎 Star、Fork，或者提 Issue 告诉我你想要的分析口径；也欢迎在公众号后台留言交流。
- 使用与分享时请保留作者署名与来源；个人与个人创作者可免费使用，商业用途请先看[商业授权说明](COMMERCIAL.md)。

> 关注公众号「刚刚好知道」，一起研究那些值得写、也值得被看见的内容。
