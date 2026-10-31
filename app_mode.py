# -*- coding: utf-8 -*-
"""运行模式：图形界面（每个任务新开终端窗口）或无图形界面（当前终端多任务）。

解析优先级（从高到低）：

1. 命令行 ``--gui`` / ``--headless``（``--no-gui`` 是后者的别名）；
2. 环境变量 ``QIGUMI_UI_MODE``（``gui`` / ``headless`` / ``auto``）；
3. ``config.json`` 中的 ``ui_mode``；
4. 自动检测：没有可用的图形终端时使用无图形界面模式。

只有 SSH、没有 X11/Wayland 的 Linux 会自动落到无图形界面模式；手动执行
``--headless`` 也可以在任何平台强制使用。无图形界面模式下任务在进程内的
后台线程运行，不依赖 ``x-terminal-emulator``、``osascript`` 等外部程序。
"""
import os
import shutil
import sys
import webbrowser

MODE_AUTO = "auto"
MODE_GUI = "gui"
MODE_HEADLESS = "headless"

_VALID_MODES = (MODE_AUTO, MODE_GUI, MODE_HEADLESS)
_current_mode = None
_current_reason = ""

_ENV_MODE = "QIGUMI_UI_MODE"
_ENV_HEADLESS = "QIGUMI_HEADLESS"


def is_windows() -> bool:
    return sys.platform == "win32"


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def is_ssh_session() -> bool:
    """是否运行在 SSH 会话中（无本地图形桌面时最常见的情况）。"""
    return bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY")
                or os.environ.get("SSH_CLIENT"))


def has_display() -> bool:
    """当前会话是否可以打开本地图形程序。

    Linux 必须存在 DISPLAY 或 WAYLAND_DISPLAY；macOS/Windows 在 SSH 会话
    或没有交互式桌面时返回 False，避免尝试弹出本地终端/浏览器。
    """
    if os.environ.get(_ENV_HEADLESS, "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if is_linux():
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if is_macos():
        return not is_ssh_session()
    if is_windows():
        # Windows OpenSSH 会话通常拿不到交互式桌面，弹新控制台不可靠。
        return not is_ssh_session()
    return False


def detect_mode() -> str:
    """自动检测最合适的运行模式。"""
    return MODE_GUI if has_display() else MODE_HEADLESS


def resolve_mode(cli_mode=None, config_mode=None):
    """解析最终运行模式，返回 ``(mode, reason)``。"""
    if cli_mode:
        return _normalize(cli_mode), "命令行参数"
    env_mode = os.environ.get(_ENV_MODE, "").strip().lower()
    if env_mode:
        mode = _normalize(env_mode)
        if mode != MODE_AUTO:
            return mode, f"环境变量 {_ENV_MODE}"
        return detect_mode(), f"环境变量 {_ENV_MODE}=auto 自动检测"
    if config_mode:
        mode = _normalize(config_mode)
        if mode != MODE_AUTO:
            return mode, "配置文件 ui_mode"
        return detect_mode(), "配置 ui_mode=auto 自动检测"
    return detect_mode(), "自动检测"


def _normalize(mode: str) -> str:
    value = str(mode or "").strip().lower()
    aliases = {
        "no-gui": MODE_HEADLESS,
        "nogui": MODE_HEADLESS,
        "cli": MODE_HEADLESS,
        "terminal": MODE_HEADLESS,
        "desktop": MODE_GUI,
        "window": MODE_GUI,
    }
    value = aliases.get(value, value)
    return value if value in _VALID_MODES else MODE_AUTO


def set_mode(mode: str, reason: str = ""):
    """设置本次进程的运行模式。"""
    global _current_mode, _current_reason
    mode = _normalize(mode)
    if mode == MODE_AUTO:
        mode = detect_mode()
    _current_mode = mode
    _current_reason = reason or ""


def get_mode() -> str:
    if _current_mode is None:
        set_mode(*resolve_mode())
    return _current_mode


def get_reason() -> str:
    return _current_reason


def is_headless() -> bool:
    return get_mode() == MODE_HEADLESS


def is_gui() -> bool:
    return get_mode() == MODE_GUI


def mode_label(mode: str = None) -> str:
    mode = mode or get_mode()
    if mode == MODE_HEADLESS:
        return "无图形界面（当前终端多任务）"
    return "图形界面（每个任务新终端窗口）"


def describe_environment() -> str:
    """给启动横幅用的一行环境说明。"""
    bits = [mode_label()]
    if is_ssh_session():
        bits.append("SSH")
    if is_linux():
        bits.append("Linux")
    elif is_macos():
        bits.append("macOS")
    elif is_windows():
        bits.append("Windows")
    return " · ".join(bits)


def can_launch_terminal() -> bool:
    """是否可以尝试打开一个新的图形终端窗口。"""
    if not has_display():
        return False
    if is_linux():
        return bool(_linux_terminal_command([]))
    if is_macos():
        return shutil.which("osascript") is not None
    if is_windows():
        return True
    return False


def _linux_terminal_command(args, executable=None):
    """返回可用的 Linux 终端启动命令；没有则返回 None。

    ``args`` 是终端里要执行的 argv（不含终端程序本身）。
    """
    argv = list(args)
    if executable:
        argv = [executable] + argv
    candidates = (
        ("x-terminal-emulator", ["-e", *argv]),
        ("gnome-terminal", ["--", *argv]),
        ("konsole", ["-e", *argv]),
        ("xfce4-terminal", ["-e", *argv]),
        ("mate-terminal", ["-e", *argv]),
        ("terminator", ["-e", *argv]),
        ("alacritty", ["-e", *argv]),
        ("kitty", ["--", *argv]),
        ("wezterm", ["start", "--", *argv]),
        ("xterm", ["-e", *argv]),
    )
    for program, command in candidates:
        if shutil.which(program):
            return [program] + command
    return None


def linux_terminal_command(args, executable=None):
    """公开给 UI 使用：返回 Linux 终端启动命令或 None。"""
    return _linux_terminal_command(args, executable=executable)


def can_open_browser() -> bool:
    """当前环境是否可能打开浏览器。无图形界面时只打印链接。"""
    if is_linux():
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
                    or os.environ.get("BROWSER"))
    if is_macos():
        return not is_ssh_session()
    if is_windows():
        return not is_ssh_session()
    return False


def open_url(url: str):
    """尝试在浏览器打开 URL，返回 ``(opened, message)``。

    无图形界面/SSH 环境下不会调用 ``webbrowser.open``，避免在没有浏览器的
    机器上卡住或产生误导；调用方应把 URL 直接打印出来。
    """
    if not url:
        return False, "没有可打开的链接"
    if not can_open_browser():
        return False, "当前为无图形界面环境，请手动复制链接到浏览器打开"
    try:
        opened = webbrowser.open(url, new=2)
    except Exception as e:  # pragma: no cover - 依赖具体桌面环境
        return False, f"打开浏览器失败: {e}"
    if opened:
        return True, "已尝试在浏览器中打开链接"
    return False, "系统未找到可用浏览器，请手动打开链接"


def terminal_bell(count: int = 3, interval: float = 0.2):
    """终端响铃（SSH 下可用）。失败时静默忽略。"""
    import time
    for index in range(max(0, int(count))):
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:
            return
        if index + 1 < count:
            time.sleep(interval)
