# 跨平台部署指南

项目本身只依赖 Python 3.10+ 与纯 Python 库，**macOS / Linux / Windows 均可运行**；也提供 Docker 一键部署。下面按「最快能用」到「长期部署」排列，任选其一即可。

| 方式 | 适用场景 | 需要什么 | 一条命令 |
|---|---|---|---|
| A. 本地一键启动 | 个人电脑日常使用（推荐） | Python 3.10+ | macOS/Linux：`./start.sh`；Windows：先双击 `install.bat` 一键安装，之后双击 `start.bat` 或桌面快捷方式 |
| B. Docker Compose | NAS / 小主机 / 服务器长期运行 | Docker + Docker Compose | `docker compose up -d --build` |
| C. 手动启动 | 已有自己的 Python 环境 / 二次开发 | Python 3.10+ | `pip install -r requirements.txt && python -m uvicorn app:app --port 8765` |

启动后访问：**http://127.0.0.1:8765**（默认只监听本机）。

---

## A. 本地一键启动（macOS / Linux / Windows）

### 0. Windows 一键安装（推荐）

双击项目目录里的 `install.bat`（需要 64 位 Python 3.10+；没装时脚本会尝试用 `winget` 安装 Python 3.12，或打开官方下载页）：

- 自动创建 `.venv`，安装 `requirements.txt` + `requirements-capture.txt`（含抓包助手 `mitmproxy`）；官方源失败会自动改用清华镜像重试；
- 生成 `~/.mitmproxy/mitmproxy-ca-cert.cer` 根证书；
- 在桌面创建「公众号研究台」「公众号研究台（抓包助手）」两个快捷方式（图标使用 `static/favicon.ico`）；
- 询问是否把根证书装进「当前用户 → 受信任的根证书颁发机构」：不需要管理员权限，选 Y 后教程 3.1 可直接跳过；选 N 则按教程 3.1 手动导入；
- 可选参数：`install.bat --mirror https://pypi.tuna.tsinghua.edu.cn/simple`、`--no-shortcuts`、`--trust-cert`（不问直接信任根证书）、`--no-trust-cert`、`--no-launch`；删除已安装的根证书：`.venv\Scripts\python.exe install.py --untrust-cert`。

装完后双击桌面「公众号研究台」即可，不需要再手动执行 `start.bat` 装依赖。以下 1–5 节是手动配置方式（macOS / Linux 与自定义场景同样适用）。

### 1. 装 Python

- macOS：`brew install python@3.12`，或从 <https://www.python.org/downloads/> 下载安装包。
- Windows：从 <https://www.python.org/downloads/> 下载安装包，**安装时勾选 “Add python.exe to PATH”**。
- Linux（Debian/Ubuntu）：`sudo apt-get install -y python3 python3-venv python3-pip`。
- 确认版本：`python3 --version` 或 `py -3 --version`，需 **3.10 及以上**。

### 2. 启动

- **macOS / Linux**
  ```bash
  cd wechat-article-collector
  ./start.sh
  ```
  脚本不可执行时用 `chmod +x start.sh capture.sh && ./start.sh`，或直接 `python3 run.py`。
- **Windows**
  已执行过一键安装的，直接双击桌面「公众号研究台」；也可以双击 `start.bat`（或在终端执行）。等价于 `py -3 run.py`。

首次启动会自动创建 `.venv`、安装依赖（约 1–3 分钟，需要联网），然后启动服务并**自动打开浏览器**。

### 3. 常用参数（macOS/Linux/Windows 通用）

```bash
python run.py --port 9000       # 换端口
python run.py --host 0.0.0.0    # 允许局域网访问（见下方安全提示）
python run.py --no-open         # 不自动开浏览器
python run.py --reinstall       # 强制重装依赖
```

Windows 在 `start.bat` 后加参数即可：`start.bat --port 9000`。

### 4. 可选：抓包助手（被动捕获微信会话）

抓包助手用于在电脑版微信里打开文章时被动捕获会话、指标与评论，是可选功能：

- macOS / Linux：`./capture.sh`（可加端口参数 `./capture.sh 8899`）
- Windows：双击 `capture.bat`

首次会安装 `mitmproxy` 到 `.venv`；随后按界面「数据同步」页的步骤信任证书、把系统 HTTP/HTTPS 代理指向 `127.0.0.1:8899`，在微信里打开任意文章即可。**用完请关闭系统代理。**

> 不想装代理也可以：在「数据同步」页粘贴电脑版微信请求的 cURL（Charles / Proxyman / DevTools 均可）导入会话，然后手动点「刷新互动数据」。
>
> 第一次配置建议直接跟着 [10 分钟抓包教程](docs/10分钟抓包教程.md) 做，每步都有完成标志与排错表。

### 5. Windows：抓包证书与系统代理配置

Windows 使用 `capture.bat` 时，需要把 mitmproxy 根证书装进 **「受信任的根证书颁发机构」**，并把 Windows 系统代理临时指向 `127.0.0.1:8899`。全部操作只影响本机，用完请恢复。

**① 启动抓包助手**

双击项目目录里的 `capture.bat`（也可以在 PowerShell 中执行 `cd 你的项目路径; .\capture.bat`）。首次会自动在 `.venv` 安装 `mitmproxy`（需要联网，约 1–3 分钟），窗口出现监听 `127.0.0.1:8899` 后保持运行。

**② 安装并信任 mitmproxy 根证书（二选一）**

- 方式 A（推荐，直接导入本机证书文件）：按 `Win + S` 搜索「PowerShell」，右键「以管理员身份运行」，执行：

  ```powershell
  Import-Certificate -FilePath "$env:USERPROFILE\.mitmproxy\mitmproxy-ca-cert.cer" -CertStoreLocation Cert:\LocalMachine\Root
  ```

  首次启动抓包助手后，证书文件通常位于 `C:\Users\<你的用户名>\.mitmproxy\mitmproxy-ca-cert.cer`。
- 方式 B（通过 mitm.it 下载）：先完成第 ③ 步打开代理，再用 Edge / Chrome 访问 `http://mitm.it`，下载 Windows 证书；双击 `mitmproxy-ca-cert.cer` →「安装证书」→「本地计算机」→「将所有的证书都放入下列存储」→ 浏览选择 **受信任的根证书颁发机构** → 完成并确认安全警告。

> 不要装到「个人」或「受信任的发布者」：否则浏览器和微信仍会报证书不受信任。火狐浏览器使用独立证书库，需要在「设置 → 隐私与安全 → 证书 → 查看证书 → 证书颁发机构」中单独导入同一份 `.cer`。

**③ 设置 Windows 系统代理**

图形界面：打开「设置 → 网络和 Internet → 代理 → 手动设置代理」，打开「使用代理服务器」，地址填 `127.0.0.1`、端口填 `8899`，点击保存。

也可以在 PowerShell 中执行（当前用户）：

```powershell
$k='HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty $k ProxyEnable 1
Set-ItemProperty $k ProxyServer '127.0.0.1:8899'
```

验证代理是否生效：

```powershell
curl.exe -x http://127.0.0.1:8899 http://mitm.it
```

能返回 mitm.it 页面即说明代理正常。也可以在浏览器访问 `http://mitm.it` 确认证书已生效（能正常打开证书下载页）。

**④ 在电脑版微信中捕获会话**

保持抓包窗口运行、系统代理开启，打开电脑版微信，在任意公众号文章中打开或刷新一次；抓包窗口出现 `mp.weixin.qq.com` 请求后，回到研究台的「数据同步」页点「刷新状态」，看到「会话可用」即可。若微信没有流量，可完全退出微信后重新打开，再试一次。

**⑤ 抓完恢复系统（建议每次用完都做）**

1. 关闭抓包窗口（或按 `Ctrl + C` 结束 `capture.bat` 进程）。
2. 关闭系统代理：在「设置 → 代理」关闭「使用代理服务器」；或执行：

   ```powershell
   Set-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' ProxyEnable 0
   ```

3. 删除根证书（避免长期信任抓包证书）：按 `Win + R` 输入 `certlm.msc` 回车 →「受信任的根证书颁发机构 → 证书」→ 找到 mitmproxy 相关证书，右键删除。

**Windows 常见问题**

| 现象 | 处理 |
|---|---|
| 浏览器提示证书不受信任 / `NET::ERR_CERT_AUTHORITY_INVALID` | 证书没有装到「受信任的根证书颁发机构」；重新按第 ② 步导入到本地计算机的「受信任的根证书颁发机构」 |
| `Import-Certificate` 提示找不到文件 | 先启动一次 `capture.bat` 让 mitmproxy 生成证书；或改用第 ② 步方式 B 通过 `http://mitm.it` 下载 |
| 微信打开文章抓不到请求 | 确认抓包窗口仍在运行、系统代理已保存；关闭微信重开；检查是否被其他代理软件（Clash、公司 VPN 等）接管；访问 `http://mitm.it` 自检代理是否通畅 |
| `curl.exe` 提示不是内部命令 | 使用 Windows 10/11 自带的 PowerShell 执行 `curl.exe`，不要用旧版 cmd 中的 `curl` 别名；或直接在浏览器验证 |
| 端口 8899 被占用 | 关闭占用程序（如其他 mitmproxy / 代理工具）后重新双击 `capture.bat`；必要时修改 `capture.bat 9000` 并同步修改代理端口 |
| 公司电脑没有管理员权限 | 无法导入本地计算机根证书时，可导入「当前用户」的受信任根证书颁发机构（`Cert:\CurrentUser\Root`）；若仍被策略限制，改用「粘贴 cURL」方式导入会话，不需要证书与代理 |

---

## B. Docker Compose 一键部署（NAS / 服务器）

前提：已安装 Docker（Windows/macOS 用 Docker Desktop；Linux 用 Docker Engine + compose 插件）。

```bash
cd wechat-article-collector
docker compose up -d --build
```

- 访问：<http://127.0.0.1:8765>
- 数据持久化：命名卷 `wx-data` 挂载到容器 `/data`（数据库、图片、导出都在这），`docker compose down` 不会丢数据；`docker compose down -v` 才会删除。
- 镜像基于 `python:3.12-slim`，容器内以非 root 用户（uid 10001）运行，自带健康检查。
- 升级：替换代码后重新 `docker compose up -d --build`。
- 备份：
  ```bash
  docker run --rm -v wechat-article-collector_wx-data:/data -v "$PWD":/backup alpine \
    tar czf /backup/wx-data-backup.tar.gz -C /data .
  ```

### 让局域网 / 其他设备访问

默认只绑定宿主机 `127.0.0.1:8765`，其他设备访问不到。需要时把 `docker-compose.yml` 的端口改为：

```yaml
ports:
  - "8765:8765"
```

> ⚠️ 本工具**没有登录认证**，界面里能看到本地文章、互动数据；如果设备在内网且你清楚风险才这样开。**不要直接把端口映射到公网**。远程访问推荐 SSH 端口转发：
> `ssh -L 8765:127.0.0.1:8765 user@server`，然后本机浏览器打开 <http://127.0.0.1:8765>。

### Docker 下的注意事项

- **抓包助手（`capture.sh` / `capture.bat`）需要操作宿主机系统代理与微信流量，只在本地安装版使用**，Docker 部署下请用「粘贴 cURL 导入」或官方接口提供会话；会话保存在数据库 `config` 表，容器和宿主机各自的 `data/` 不共享。
- 环境变量：`TZ` 可改时区（默认 `Asia/Shanghai`）；如需修改端口，同时改 `ports` 映射与容器内 `WX_COLLECTOR_PORT`。
- 若 NAS 上没有浏览器，可把 `ports` 改成 `8765:8765`，用局域网 IP 访问。

### 远程部署（NAS / 服务器）+ 本机抓包自动同步

服务器上没有电脑版微信，抓包助手只能在本地电脑跑。推荐链路：**本地电脑抓包 → 自动把会话推到远程研究台**，远程 24 小时在线。

1. **远程实例设置同步口令**（必填，否则推送接口直接 403）。Docker 部署时在 `.env` 或环境里设置：

   ```bash
   # .env（与 docker-compose.yml 同目录）
   WX_SYNC_TOKEN=用 openssl rand -hex 24 生成的长随机串
   ```

2. **远程实例不要裸奔**：保持默认 `127.0.0.1:8765:8765`，前面挂 Caddy / Nginx 做 HTTPS + Basic Auth；只把 `/api/capture/push` 排除在 Basic Auth 之外（它自己用 `X-Sync-Token` 校验）。Caddyfile 示例：

   ```
   wx.example.com {
       @notpush not path /api/capture/push
       basic_auth @notpush {
           gavin <caddy hash-password 生成的哈希>
       }
       reverse_proxy wechat-studio:8765
   }
   ```

3. **本地电脑**（跑着抓包助手、能登录微信的那台）打开「数据同步」页 →「远程同步」卡片，填远程地址（如 `https://wx.example.com`）和同步口令 →「保存配置」→「立即推送」。看到「已推送到远程研究台（key 属于…）」即通。
4. 之后本地抓包助手每捕获到新会话、切换公众号 key、打开新文章（记录 `appmsg_token`），1.5 秒去抖后自动推送；远程刷新指标、抓历史文章就不用再手工粘贴 cURL。
5. 验证服务端：`curl -s -o /dev/null -w '%{http_code}' -X POST https://wx.example.com/api/capture/push -H 'X-Sync-Token: 口令' -H 'Content-Type: application/json' -d '{"session":{}}'`，返回 `400`（口令对了但内容不全）说明鉴权通了；`403` 是口令不对或没设 `WX_SYNC_TOKEN`。

注意事项：

- 同步内容含微信 Cookie / key / appmsg_token，**远程地址务必用 HTTPS**，同步口令按密码对待；本地配置（地址 + 口令）存在本机 `data/collector.db` 的 `config` 表，可随时「清除配置」。
- 微信 4.x 的 key 按公众号发放，`appmsg_token` 按文章发放：本地还是要先在微信里打开目标公众号的文章，新 key / token 才会被抓到并推过去。
- 会话 15–30 分钟过期，远程刷新时若提示过期，本地重新打开一次目标文章即可，推送会自动更新远程会话。

---

## C. 手动启动 / 二次开发

```bash
cd wechat-article-collector
python3 -m venv .venv
source .venv/bin/activate           # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8765
```

- 运行测试：`.venv/bin/python -m pytest -q tests/`（Windows：`.venv\Scripts\python -m pytest -q tests/`）
- MCP 配置：启动后在「接口与说明」页复制 MCP 配置，`command` 会自动使用当前平台的 Python 路径。

---

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WX_COLLECTOR_HOST` | `127.0.0.1` | 监听地址；`0.0.0.0` 表示允许外部访问（无认证，慎用） |
| `WX_COLLECTOR_PORT` | `8765` | 服务端口 |
| `WX_COLLECTOR_DATA` | `<项目>/data` | 数据目录（SQLite、图片、日志）；Docker 内为 `/data` |
| `WX_COLLECTOR_EXPORT_DIR` | `<数据目录>/exports` | 导出目录 |
| `WX_CAPTURE_PORT` | `8899` | 抓包助手监听端口 |
| `WX_SYNC_TOKEN` | 空 | 远程实例专用：接收本机抓包会话推送的共享口令；留空则关闭 `POST /api/capture/push` |
| `WX_COLLECTOR_NO_OPEN` | `0` | 设为 `1` 时启动后不自动开浏览器 |
| `PYTHON_BIN` | `python3` | `start.sh` / `capture.sh` 使用的 Python 解释器 |

---

## 数据与备份

```
data/
├── collector.db          # SQLite：公众号、文章、指标快照、评论、视频引用、任务无关
├── media/<文章id>/       # 图片与封面
├── exports/              # 导出的 md / html / txt / json / xlsx / zip
└── logs/
```

- 备份：直接打包 `data/` 目录（本地部署）或上面的 Docker 卷备份命令。
- 迁移：把整个 `data/` 拷到新机器的项目目录即可，无需改配置。
- 清理：删除文章/公众号可在界面操作（不可恢复）；也可以停服务后删除 `data/collector.db` 重新开始。

---

## 常见问题

| 现象 | 处理 |
|---|---|
| `没有找到 python3` / 未找到 Python | 安装 Python 3.10+；Windows 安装时勾选 Add to PATH；或用 `PYTHON_BIN=/path/to/python ./start.sh` 指定 |
| 端口被占用 | 换端口：`./start.sh --port 8766`（Windows：`start.bat --port 8766`）；或先关掉占用 8765 的旧进程 |
| 依赖安装慢 / 失败 | 检查网络；可先 `python run.py --reinstall`；国内网络可自行给 pip 配镜像源（`pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple`） |
| Windows 双击 `start.bat` 闪退 | 在 cmd 里进入项目目录执行 `start.bat` 查看报错；多为未安装 Python 或版本 < 3.10 |
| 抓包助手装不上 | 需要能访问 PyPI；或改用「粘贴 cURL」方式导入会话，核心功能不受影响 |
| Docker 里历史文章抓取失败会话过期 | 会话有 15–30 分钟时效：在电脑版微信重新打开一篇文章刷新抓包会话，或在「数据同步」页导入新的 cURL |
| 需要让手机 / 另一台电脑访问 | 改 `--host 0.0.0.0` 或 compose 端口映射，**仅在可信内网使用**，或走 SSH 端口转发 |
