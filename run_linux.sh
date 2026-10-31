#!/usr/bin/env bash
# 直接从源码启动（Linux/macOS）。SSH 环境下建议加 --headless。
#
#   ./run_linux.sh --headless
#   ./run_linux.sh --gui
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT_DIR="$(dirname "$PKG_DIR")"
PYTHON="${PYTHON:-python3}"

if [ "$(basename "$PKG_DIR")" != "qigumi_grabber" ]; then
    echo "错误：项目目录名必须是 qigumi_grabber（当前为 $(basename "$PKG_DIR")）" >&2
    echo "      因为程序以 python -m qigumi_grabber 的方式导入。" >&2
    exit 1
fi

cd "$PARENT_DIR"
export PYTHONUTF8=1
ulimit -n 65535 2>/dev/null || true
exec "$PYTHON" -m qigumi_grabber "$@"
