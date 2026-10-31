# -*- coding: utf-8 -*-
"""抢票窗口：在独立的图形终端窗口中运行，实时显示抢票进度。

用法: python -m qigumi_grabber.grab_window <env_dir> <phone> <params.json>

无图形界面（SSH）模式下不会使用本模块；任务由 ``tasks.TaskManager`` 在
当前终端进程内并发运行。本模块保留给图形界面模式和手动排查使用。
"""
import json
import os
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qigumi_grabber import report
from qigumi_grabber.account import AccountManager
from qigumi_grabber.grabber import GrabTask


def main():
    if len(sys.argv) < 4:
        print("用法: python -m qigumi_grabber.grab_window <env_dir> <phone> <params.json>")
        sys.exit(1)
    env_dir, phone, params_path = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(params_path, "r", encoding="utf-8") as f:
        params = json.load(f)

    mgr = AccountManager(env_dir)
    account = mgr.get(phone)
    if not account.data.get("auth_token"):
        print(f"[错误] 账号 {phone} 未登录")
        sys.exit(1)

    task = GrabTask(account, params)
    task.start()

    print("=" * 60)
    print(f"  奇谷米抢票任务  goods_id={params.get('goods_id')}  sku_id={params.get('sku_id')}")
    print(f"  账号: {phone}  模式: {params.get('answer_mode', 'none')}")
    print("  按 Ctrl+C 停止任务")
    print("=" * 60)

    last_msg = ""
    try:
        while task.status in ("pending", "waiting", "answering", "grabbing"):
            snap = task.snapshot()
            if snap["msg"] != last_msg:
                print(f"[{time.strftime('%H:%M:%S')}] {snap['msg']}")
                last_msg = snap["msg"]
            if snap["status"] == "success":
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        task.stop()
        print("\n[已发送停止信号]")
        time.sleep(0.5)

    snap = task.snapshot()
    print("-" * 60)
    result = report.build_result(account, params, snap)
    for line in result["lines"]:
        print(line)

    if result["success"]:
        for line in report.deliver_result(result, params, open_browser=True):
            print(line)

        # 抢到提示音：循环播放直到按下任意键。独立窗口模式下这是预期行为。
        notify_mode = params.get("notify_mode", "none")
        if notify_mode in ("beep", "audio", "tts"):
            from qigumi_grabber.notify import Notifier, wait_any_key
            n = Notifier(
                mode=notify_mode,
                audio_file=params.get("notify_audio", ""),
                text=params.get("notify_tts", "抢到了，请尽快支付"),
            )
            n.start()
            try:
                wait_any_key()
            finally:
                n.stop()

    print("=" * 60)
    print("窗口将在 10 秒后自动关闭...")
    time.sleep(10)


if __name__ == "__main__":
    main()
