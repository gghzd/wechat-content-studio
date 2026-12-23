# 跨平台部署指南

项目本身只依赖 Python 3.10+ 与纯 Python 库，**macOS / Linux / Windows 均可运行**；也提供 Docker 一键部署。下面按「最快能用」到「长期部署」排列，任选其一即可。

| 方式 | 适用场景 | 需要什么 | 一条命令 |
|---|---|---|---|
| A. 本地一键启动 | 个人电脑日常使用（推荐） | Python 3.10+ | macOS/Linux：`./start.sh`；Windows：双击 `start.bat` |
| B. Docker Compose | NAS / 小主机 / 服务器长期运行 | Docker + Docker Compose | `docker compose up -d --build` |
| C. 手动启动 | 已有自己的 Python 环境 / 二次开发 | Python 3.10+ | `pip install -r requirements.txt && python -m uvicorn app:app --port 8765` |

启动后访问：**http://127.0.0.1:8765**（默认只监听本机）。

---

## A. 本地一键启动（macOS / Linux / Windows）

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
  双击 `start.bat`（或在终端执行）。等价于 `py -3 run.py`。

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

首次会安装 `mitmproxy` 到 `.venv`；随后按界面「互动数据」页的步骤信任证书、把系统 HTTP/HTTPS 代理指向 `127.0.0.1:8899`，在微信里打开任意文章即可。**用完请关闭系统代理。**

> 不想装代理也可以：在「互动数据」页粘贴电脑版微信请求的 cURL（Charles / Proxyman / DevTools 均可）导入会话，然后手动点「刷新互动数据」。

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
| Docker 里历史文章抓取失败会话过期 | 会话有 15–30 分钟时效：在电脑版微信重新打开一篇文章刷新抓包会话，或在「互动数据」页导入新的 cURL |
| 需要让手机 / 另一台电脑访问 | 改 `--host 0.0.0.0` 或 compose 端口映射，**仅在可信内网使用**，或走 SSH 端口转发 |
