# -*- coding: utf-8 -*-
"""不联网的自检：验证抢票引擎、后台多任务和结果整理能否正常启动/停止。

用于部署后快速确认程序在当前 Linux/SSH 环境可运行：

    python3 -m qigumi_grabber --self-test
    ./QigumiGrabber-linux --self-test

自检不会登录、不会请求奇谷米/DeepSeek/Server酱，也不会打开浏览器。
"""
import tempfile
import time


def run_self_test() -> int:
    from . import app_mode, report, tasks
    from .account import AccountManager
    from .grabber import GrabTask

    # 自检固定按无图形界面模式执行，确保 SSH 路径被覆盖。
    app_mode.set_mode(app_mode.MODE_HEADLESS, "self-test")
    print("[自检] 运行模式:", app_mode.mode_label())

    failures = []

    def check(name, fn):
        try:
            fn()
            print(f"[自检] OK  {name}")
        except Exception as e:
            failures.append((name, e))
            print(f"[自检] FAIL {name}: {e}")

    with tempfile.TemporaryDirectory(prefix="qigumi_selftest_") as env_dir:
        mgr = AccountManager(env_dir)
        acc = mgr.get("13800000000")
        acc.data["auth_token"] = "selftest-token"
        acc.data["nickname"] = "自检账号"
        acc.save()

        params = {
            "goods_id": 999999,
            "sku_id": 999999,
            "goods_name": "自检商品",
            "sku_name": "自检票档",
            "num": 1,
            # 远离开抢时间：自检只验证等待/停止，绝不会触碰下单接口。
            "target_ts": time.time() + 300,
            "answer_mode": "none",
            "no_proxy": True,
            "refresh_delay_ms": 500,
            "order_delay_ms": 500,
            "max_retries": 1,
            "pay_type": "2",
            "notify_mode": "none",
        }

        def engine_start_stop():
            task = GrabTask(acc, params)
            task.start()
            deadline = time.time() + 5
            snap = {}
            while time.time() < deadline:
                snap = task.snapshot()
                if snap["status"] in ("waiting", "pending"):
                    break
                time.sleep(0.05)
            if snap.get("status") not in ("waiting", "pending"):
                raise AssertionError(f"任务未进入等待状态: {snap.get('status')} {snap.get('msg')}")
            task.stop()
            deadline = time.time() + 5
            while time.time() < deadline:
                snap = task.snapshot()
                if snap["status"] == "stopped":
                    return
                time.sleep(0.05)
            raise AssertionError(f"任务未能停止: {snap.get('status')} {snap.get('msg')}")

        check("GrabTask 启动/等待/停止", engine_start_stop)

        def manager_concurrency():
            manager = tasks.TaskManager()
            records = [manager.add(acc, dict(params), label=f"自检{i}") for i in range(3)]
            if manager.active_count() != 3:
                raise AssertionError(f"并发任务数异常: {manager.active_count()}")
            for record in records:
                manager.stop(record.id)
            if not manager.wait_all(10):
                raise AssertionError("并发任务未在 10 秒内全部停止")
            snapshots = manager.list_records()
            if any(item["status"] != "stopped" for item in snapshots):
                raise AssertionError(f"任务状态异常: {[i['status'] for i in snapshots]}")
            if manager.active_count() != 0:
                raise AssertionError("任务结束后 active_count 不为 0")
            manager.clear_finished()

        check("后台多任务并发/停止", manager_concurrency)

        def report_building():
            snap = {
                "status": "success",
                "msg": "抢票成功",
                "order_code": "SELFTEST-ORDER",
                "pay_info": {"payment": "0", "payment_required": False},
                "logs": [],
            }
            result = report.build_result(acc, params, snap)
            if not result.get("success") or not result.get("lines"):
                raise AssertionError("成功结果整理失败")
            if "SELFTEST-ORDER" not in "\n".join(result["lines"]):
                raise AssertionError("结果中缺少订单号")
            stopped = report.build_result(
                acc, params, {"status": "failed", "msg": "自检失败", "logs": []})
            if stopped["success"] or "自检失败" not in "\n".join(stopped["lines"]):
                raise AssertionError("失败结果整理失败")

        check("结果整理（不发送通知）", report_building)

        def alipay_instruction_parsing():
            import base64
            import json

            from . import alipay

            # 用固定的 3DES 密钥伪造网关响应，覆盖真实解析链路且不联网。
            original_post = alipay.requests.post

            class FakeResponse:
                status_code = 200
                text = "{}"

                def __init__(self, res_data):
                    self.res_data = res_data

                def json(self):
                    return {"data": {"params": {"res_data": self.res_data}}}

            def convert(payload):
                encrypted = alipay._encrypt_3des(json.dumps(payload).encode())
                response = FakeResponse(base64.b64encode(encrypted).decode())
                alipay.requests.post = lambda *args, **kwargs: response
                try:
                    return alipay.convert_alipay_to_h5("selftest-sdk")
                finally:
                    alipay.requests.post = original_post

            # 支付宝新版网关只返回 App 内支付指令，必须识别而不是报“切片不足”。
            app_only = {"form": {"onload": {"name": (
                "js://wappay('https://render.alipay.com/p/s/i/index?"
                "backTarget=sdk&pageSkin=skin-h5cashier')")}}}
            try:
                convert(app_only)
            except alipay.AlipayAppOnlyError:
                pass
            else:
                raise AssertionError("App 内专用页面被误判为可支付链接")

            cashier = "https://mclient.alipay.com/cashier/mobilepay.htm?trade=1"
            wappay = {"form": {"onload": {"name": f"js://wappay('{cashier}')"}}}
            if convert(wappay) != cashier:
                raise AssertionError("js://wappay 新格式解析失败")

            legacy_url = "https://mclient.alipay.com/cashier/mobilepay.htm?trade=2"
            legacy = {"form": {"onload": {"name": f"a'b'c'd'e'f'g'{legacy_url}'"}}}
            if convert(legacy) != legacy_url:
                raise AssertionError("旧版第 8 段格式解析失败")

        check("支付宝支付指令解析", alipay_instruction_parsing)

        def webui_auth_and_assets():
            import http.client
            import json
            import os

            from .config import Config
            from .task_config import TaskConfigManager
            from .webui.auth import hash_password
            from .webui.server import WebUIManager

            cfg = Config(os.path.join(env_dir, "webui-selftest", "config.json"))
            cfg.update({
                "webui_enabled": True,
                "webui_host": "127.0.0.1",
                "webui_port": 0,
                "webui_password_hash": hash_password("selftest-password", iterations=10_000),
            })
            runtime = WebUIManager(
                mgr, cfg, TaskConfigManager(os.path.join(env_dir, "webui-configs")),
                tasks=tasks.TaskManager())
            runtime.start()
            try:
                port = runtime.status()["port"]

                def request(method, path, body=None, cookie="", csrf=""):
                    headers = {}
                    if body is not None:
                        body = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    if cookie:
                        headers["Cookie"] = cookie
                    if csrf:
                        headers["X-CSRF-Token"] = csrf
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(method, path, body=body, headers=headers)
                    response = conn.getresponse()
                    raw = response.read()
                    result = (response.status, raw, response.getheader("Set-Cookie") or "")
                    conn.close()
                    return result

                status, _, _ = request("GET", "/api/accounts")
                if status != 401:
                    raise AssertionError(f"未登录接口未拒绝: HTTP {status}")
                status, raw, cookie_header = request(
                    "POST", "/api/login", {"password": "selftest-password"})
                payload = json.loads(raw)
                if status != 200 or not payload.get("ok"):
                    raise AssertionError(f"WebUI 登录失败: HTTP {status} {payload}")
                cookie = cookie_header.split(";", 1)[0]
                csrf = payload["data"]["csrf"]
                status, raw, _ = request("GET", "/api/accounts", cookie=cookie, csrf=csrf)
                payload = json.loads(raw)
                if status != 200 or len(payload["data"]["accounts"]) != 1:
                    raise AssertionError("WebUI 账号接口与 TUI 账号管理器不一致")
                status, raw, _ = request("GET", "/")
                if status != 200 or b"<html" not in raw.lower():
                    raise AssertionError("WebUI 首页静态资源未正确打包")
                status, raw, _ = request("GET", "/static/app.js")
                if status != 200 or b"api" not in raw:
                    raise AssertionError("WebUI JavaScript 静态资源未正确打包")
                status, raw, _ = request("GET", "/static/style.css")
                if status != 200 or b"--bg" not in raw:
                    raise AssertionError("WebUI CSS 静态资源未正确打包")
            finally:
                runtime.stop()

        check("WebUI 鉴权/共享账号/静态资源", webui_auth_and_assets)

        def no_gui_dependency():
            if not app_mode.is_headless():
                raise AssertionError("自检模式不是 headless")
            if app_mode.can_open_browser() and not app_mode.has_display():
                raise AssertionError("无图形环境却判定可打开浏览器")

        check("无图形界面环境判定", no_gui_dependency)

    if failures:
        print(f"\n[自检] 失败 {len(failures)} 项，程序可能无法正常运行。")
        return 1
    print("\n[自检] SELF-TEST OK — 抢票引擎与后台多任务可以正常启动。")
    return 0
