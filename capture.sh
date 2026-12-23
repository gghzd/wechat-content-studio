#!/usr/bin/env bash
# 启动本地抓包助手（mitmproxy 插件），被动捕获微信客户端打开文章时的
# 会话（Cookie / appmsg_token）以及 getappmsgext 互动数据、appmsg_comment 评论。
#
# 用法：
#   ./capture.sh              # 默认监听 127.0.0.1:8899
#   ./capture.sh 8899
#
# 首次使用需要：
#   1) 本脚本会把 mitmproxy 安装到 .venv（requirements-capture.txt）
#   2) 启动后访问 http://mitm.it 安装并信任 mitmproxy 根证书
#      macOS 需在钥匙串中设为「始终信任」；Windows 在「受信任的根证书颁发机构」导入；Linux 放入系统 CA
#   3) 打开系统代理（HTTP/HTTPS）到 127.0.0.1:8899
#      macOS: networksetup -setwebproxy "Wi-Fi" 127.0.0.1 8899 && networksetup -setsecurewebproxy "Wi-Fi" 127.0.0.1 8899
#      Windows: 设置 → 网络和 Internet → 代理 → 手动设置代理 127.0.0.1:8899
#   4) 在电脑版微信里打开任意一篇公众号文章（可刷新一下），看到本窗口出现请求即可
#   5) 用完后关闭本窗口并关掉系统代理
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "[错误] 没有找到 python3。请先安装 Python 3.10+：https://www.python.org/downloads/"
  exit 1
fi
exec "$PYTHON_BIN" capture.py "$@"
