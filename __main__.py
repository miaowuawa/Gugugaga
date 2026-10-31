# -*- coding: utf-8 -*-
"""程序入口，同时分派主菜单和独立的抢票进度窗口。

启动模式：
  python -m qigumi_grabber                自动检测（SSH/无 DISPLAY 时用无图形界面）
  python -m qigumi_grabber --headless     强制无图形界面（当前终端多任务）
  python -m qigumi_grabber --gui          强制图形界面（每个任务新开终端窗口）

也支持用 ``QIGUMI_UI_MODE=gui|headless`` 环境变量或 config.json 的
``ui_mode`` 设置默认模式。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _version() -> str:
    try:
        from qigumi_grabber import __version__
    except Exception:
        __version__ = "unknown"
    return f"QigumiGrabber {__version__}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qigumi_grabber",
        description="奇谷米单机抢票器（终端）。默认自动检测图形环境；"
                    "SSH/无图形界面时自动在当前终端并发运行多个任务。",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--gui", dest="mode", action="store_const", const="gui",
        help="图形界面模式：每个任务打开一个新的终端窗口",
    )
    group.add_argument(
        "--headless", "--no-gui", dest="mode", action="store_const",
        const="headless",
        help="无图形界面模式：在当前终端后台并发运行多个任务（SSH 推荐）",
    )
    parser.add_argument(
        "--self-test", action="store_true",
        help="运行不联网的自检（抢票引擎/后台多任务）后退出",
    )
    parser.add_argument("--version", action="version", version=_version())
    return parser


def _configure_stdio():
    """SSH 下 LANG=C 时仍保证中文和表情正常输出，避免编码异常中断任务。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main():
    _configure_stdio()
    argv = sys.argv[1:]

    # 冻结版（PyInstaller）会用 ``--grab-window`` 重新启动自身，以便在新的
    # 控制台显示抢票进度。必须在 argparse 之前分派。
    if argv and argv[0] == "--grab-window":
        from qigumi_grabber.grab_window import main as grab_window_main
        sys.argv = [sys.argv[0]] + argv[1:]
        grab_window_main()
        return

    args = _build_parser().parse_args(argv)

    if args.self_test:
        from qigumi_grabber.self_test import run_self_test
        sys.exit(run_self_test())

    from qigumi_grabber import app_mode
    from qigumi_grabber.config import Config
    cfg = Config()
    mode, reason = app_mode.resolve_mode(args.mode, cfg.get("ui_mode"))
    if mode == app_mode.MODE_GUI and not app_mode.can_launch_terminal():
        print("[提示] 当前环境没有可用的图形终端（可能是 SSH 或没有 DISPLAY），"
              "已自动切换为无图形界面多任务模式。")
        mode = app_mode.MODE_HEADLESS
        reason += "（无图形终端，自动降级）"
    app_mode.set_mode(mode, reason)

    from qigumi_grabber.account import AccountManager
    from qigumi_grabber.ui import main_menu

    mgr = AccountManager()
    # 配置为启用时随 TUI 进程自动启动；Web 与 TUI 共用账号和任务管理器。
    try:
        from qigumi_grabber.webui import get_runtime
        webui = get_runtime(mgr, cfg)
        if cfg.get("webui_enabled", False):
            try:
                status = webui.start()
                print(f"[WebUI] {status['url']}（访问密码已启用）")
            except Exception as exc:
                print(f"[WebUI] 启动失败: {exc}；可进入“设置 → 9”检查配置。")
    except Exception as exc:
        print(f"[WebUI] 初始化失败: {exc}")

    try:
        main_menu(mgr)
    except KeyboardInterrupt:
        print("\n已中断")
    finally:
        # 先停止接收 Web 操作，再停止所有后台任务并等待通知收尾。
        try:
            from qigumi_grabber.webui import stop_runtime
            stop_runtime()
        except Exception:
            pass
        try:
            from qigumi_grabber.tasks import TASKS
            TASKS.shutdown(timeout=5)
        except Exception:
            pass


if __name__ == "__main__":
    main()
