#!/usr/bin/env bash
# 在 Linux 上构建单文件无图形界面可执行程序。
#
# 用法：
#   chmod +x build_linux.sh
#   ./build_linux.sh
#
# 产物：dist/QigumiGrabber-linux
# 注意：PyInstaller 不能跨平台编译，必须在 Linux（或 Linux 容器/CI）上运行。
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT_DIR="$(dirname "$PKG_DIR")"
PYTHON="${PYTHON:-python3}"

if [ "$(basename "$PKG_DIR")" != "qigumi_grabber" ]; then
    echo "错误：项目目录名必须是 qigumi_grabber（当前为 $(basename "$PKG_DIR")）" >&2
    echo "      因为程序以 python -m qigumi_grabber 的方式导入。" >&2
    exit 1
fi

cd "$PKG_DIR"

# PyInstaller 的 Linux 分析阶段需要 objdump（binutils）。
if ! command -v objdump >/dev/null 2>&1; then
    echo "错误：PyInstaller 需要 objdump（binutils）。" >&2
    echo "  Ubuntu/Debian: sudo apt-get update && sudo apt-get install -y binutils python3-venv" >&2
    exit 1
fi

# 优先使用独立 venv，避免 Ubuntu 24.04 等系统的 PEP 668
# “externally-managed-environment” 限制。
VENV="${VENV:-$PKG_DIR/.build-venv}"
if "$PYTHON" -m venv "$VENV" >/dev/null 2>&1; then
    BUILD_PY="$VENV/bin/python"
else
    echo "警告：无法创建 venv（可能缺少 python3-venv），改用系统 Python。" >&2
    echo "      如 pip 报 externally-managed-environment，请先安装 python3-venv。" >&2
    BUILD_PY="$PYTHON"
fi

"$BUILD_PY" -m pip install --upgrade pip
"$BUILD_PY" -m pip install -r requirements.txt
"$BUILD_PY" -m pip install --upgrade pyinstaller

"$BUILD_PY" -m PyInstaller --noconfirm --clean --onefile --console \
    --name QigumiGrabber-linux \
    --paths "$PARENT_DIR" \
    --add-data "$PKG_DIR/webui/static:qigumi_grabber/webui/static" \
    --hidden-import qigumi_grabber.app_mode \
    --hidden-import qigumi_grabber.tasks \
    --hidden-import qigumi_grabber.report \
    --hidden-import qigumi_grabber.self_test \
    --hidden-import qigumi_grabber.grab_window \
    --hidden-import qigumi_grabber.alipay \
    --hidden-import qigumi_grabber.serverchan \
    --hidden-import qigumi_grabber.proxy \
    --hidden-import qigumi_grabber.notify \
    --hidden-import qigumi_grabber.task_config \
    --hidden-import qigumi_grabber.webui \
    --hidden-import qigumi_grabber.webui.server \
    __main__.py

echo
echo "构建成功：$PKG_DIR/dist/QigumiGrabber-linux"
echo "SSH/无图形界面启动：./dist/QigumiGrabber-linux --headless"
