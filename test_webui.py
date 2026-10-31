# -*- coding: utf-8 -*-
"""WebUI 不联网测试；运行：PYTHONPATH=.. python3 -m unittest test_webui -v"""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from qigumi_grabber import app_mode
from qigumi_grabber.account import AccountManager
from qigumi_grabber.config import Config
from qigumi_grabber.task_config import TaskConfigManager
from qigumi_grabber.tasks import DuplicateTaskError, TaskManager, TaskRecord
from qigumi_grabber.webui.auth import hash_password, verify_password
from qigumi_grabber.webui.server import WebUIManager
from qigumi_grabber.webui.service import APIError, WebService


class FrontendTests(unittest.TestCase):
    def test_account_login_footer_button_submits_external_form(self):
        path = os.path.join(os.path.dirname(__file__), "webui", "static", "app.js")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        # 按钮位于 dialog.footer，必须显式关联 dialog.body 中的表单。
        self.assertIn('id: `account-login-form-${Date.now()}`', source)
        self.assertIn('type: "submit", form: form.id', source)
        self.assertIn('dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"), submit)', source)


class AuthTests(unittest.TestCase):
    def test_password_hash_and_verification(self):
        encoded = hash_password("correct horse battery", iterations=10_000)
        self.assertTrue(encoded.startswith("pbkdf2_sha256$10000$"))
        self.assertNotIn("correct horse", encoded)
        self.assertTrue(verify_password("correct horse battery", encoded))
        self.assertFalse(verify_password("wrong", encoded))
        self.assertFalse(verify_password("correct horse battery", encoded + "x"))

    def test_short_password_rejected(self):
        with self.assertRaises(ValueError):
            hash_password("short")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="qigumi_webui_test_")
        self.addCleanup(self.temp.cleanup)
        self.accounts = AccountManager(os.path.join(self.temp.name, "accounts"))
        self.config = Config(os.path.join(self.temp.name, "config.json"))
        self.configs = TaskConfigManager(os.path.join(self.temp.name, "configs"))
        self.service = WebService(self.accounts, self.config, self.configs, tasks=FakeTasks())

    def test_account_output_does_not_leak_token(self):
        account = self.accounts.get("13800000000")
        account.data.update({"auth_token": "very-secret-token", "nickname": "测试"})
        account.save()
        output = self.service.list_accounts()["accounts"][0]
        self.assertEqual(output["phone"], "13800000000")
        self.assertTrue(output["logged_in"])
        self.assertNotIn("auth_token", output)
        self.assertNotIn("device", output)

    def test_settings_mask_secrets_and_validate_updates(self):
        self.config.update({"deepseek_api_key": "sk-1234567890", "webui_password_hash": "secret-hash"})
        settings = self.service.get_settings()["settings"]
        self.assertEqual(settings["deepseek_api_key"], "")
        self.assertTrue(settings["deepseek_api_key_configured"])
        self.assertNotIn("webui_password_hash", settings)
        self.service.update_settings({"values": {"deepseek_api_key": "", "default_pay_type": "1"}, "clear": []})
        self.assertEqual(self.config.get("deepseek_api_key"), "sk-1234567890")
        self.assertEqual(self.config.get("default_pay_type"), "1")
        self.service.update_settings({"values": {}, "clear": ["deepseek_api_key"]})
        self.assertEqual(self.config.get("deepseek_api_key"), "")
        with self.assertRaises(APIError):
            self.service.update_settings({"values": {"webui_password_hash": "plaintext"}, "clear": []})

    def test_config_save_and_path_traversal_rejected(self):
        result = self.service.save_config({
            "name": "测试任务",
            "params": {
                "goods_id": "https://example.test/?goods_id=123",
                "sku_id": 456,
                "num": 1,
                "goods_name": "商品",
                "sku_name": "票档",
                "goods_type": "common",
                "answer_mode": "none",
                "notify_mode": "none",
                "deepseek_api_key": "must-not-persist",
            },
        })
        config_id = result["config"]["id"]
        saved = self.service.get_config(config_id)
        self.assertEqual(saved["params"]["goods_id"], 123)
        self.assertNotIn("deepseek_api_key", saved["params"])
        with self.assertRaises(APIError):
            self.service.get_config("../config.json")
        with self.assertRaises(APIError):
            self.service.save_config({"name": "测试任务", "params": saved["params"]})

    def test_legacy_config_and_task_detail_are_sanitized(self):
        secrets = {
            "deepseek_api_key": "key", "materials": "private material",
            "serverchan_sendkey": "sendkey", "proxy_extract_url": "https://proxy",
            "auth_token": "token", "webui_password_hash": "hash",
        }
        path = os.path.join(self.configs.directory, "legacy.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"name": "legacy", "params": {
                "goods_id": 123, "sku_id": 456, "goods_name": "safe", **secrets}}, handle)
        params = self.service.list_configs()["configs"][0]["params"]
        self.assertEqual(params["goods_name"], "safe")
        for key in secrets:
            self.assertNotIn(key, params)
        tasks = FakeTasks()
        tasks.detail_value = {"id": 1, "params": {"goods_id": 123, **secrets}}
        service = WebService(self.accounts, self.config, self.configs, tasks=tasks)
        detail = service.task_detail(1)["task"]["params"]
        self.assertEqual(detail, {"goods_id": 123})

    def test_start_task_validates_account_specific_fields(self):
        account = self.accounts.get("13800000000")
        account.data["auth_token"] = "token"
        account.save()
        item = self.service.save_config({
            "name": "实名任务",
            "params": {"goods_id": 123, "sku_id": 456, "num": 2, "goods_name": "商品",
                       "sku_name": "票档", "goods_type": "ticket", "answer_mode": "none",
                       "notify_mode": "none"},
        })["config"]
        tasks = FakeTasks()
        service = WebService(self.accounts, self.config, self.configs, tasks=tasks)
        prepared = {
            "phone": account.phone, "needs_address": False, "default_write_off_phone": account.phone,
            "needs_buyers": True, "buyer_required_count": 2, "buyer_limit": 2,
            "buyers": [{"buyer_id": 11}, {"buyer_id": 22}], "ticket_reg_type": 2,
        }
        service._prepare_account = lambda _item, _account: prepared
        invalid = service.start_tasks({"config_id": item["id"], "accounts": [
            {"phone": account.phone, "buyer_ids": [11]}]})
        self.assertFalse(invalid["results"][0]["ok"])
        self.assertEqual(tasks.added, [])
        result = service.start_tasks({"config_id": item["id"], "accounts": [
            {"phone": account.phone, "buyer_ids": [11, 22], "write_off_phone": account.phone}]})
        self.assertTrue(result["results"][0]["ok"])
        self.assertEqual(tasks.added[0][1]["buyer_ids"], "11,22")
        self.assertNotIn("buyer_ids", service.get_config(item["id"])["params"])


class StorageAndTerminalTests(unittest.TestCase):
    def test_account_cache_and_file_locks_are_shared(self):
        with tempfile.TemporaryDirectory(prefix="qigumi_account_lock_") as directory:
            manager = AccountManager(directory)
            accounts = []
            threads = [threading.Thread(target=lambda: accounts.append(manager.get("13800000000")))
                       for _ in range(20)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
            self.assertEqual(len(accounts), 20)
            self.assertTrue(all(account is accounts[0] for account in accounts))
            other = AccountManager(directory).get("13800000000")
            self.assertIs(other._lock, accounts[0]._lock)
            writers = [threading.Thread(target=account.save) for account in (accounts[0], other) for _ in range(5)]
            for thread in writers:
                thread.start()
            for thread in writers:
                thread.join(timeout=5)
            with open(accounts[0].path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["phone"], "13800000000")
            self.assertFalse([name for name in os.listdir(directory) if name.endswith(".tmp")])

    def test_task_config_concurrent_save_is_atomic(self):
        with tempfile.TemporaryDirectory(prefix="qigumi_config_lock_") as directory:
            managers = [TaskConfigManager(directory), TaskConfigManager(directory)]
            path = os.path.join(directory, "shared.json")
            errors = []

            def save(index):
                try:
                    managers[index % 2].save("shared", {
                        "goods_id": 123, "sku_id": 456, "sku_name": str(index)}, path=path)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=save, args=(index,)) for index in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertEqual(managers[0].load(path)["params"]["goods_id"], 123)
            self.assertFalse([name for name in os.listdir(directory) if name.endswith(".tmp")])

    def test_linux_terminal_argv_contains_program_once(self):
        cases = {
            "x-terminal-emulator": ["-e", "python", "script.py"],
            "gnome-terminal": ["--", "python", "script.py"],
            "konsole": ["-e", "python", "script.py"],
            "kitty": ["--", "python", "script.py"],
            "wezterm": ["start", "--", "python", "script.py"],
        }
        for program, expected in cases.items():
            with self.subTest(program=program):
                with mock.patch.object(app_mode.shutil, "which", side_effect=lambda name: name == program):
                    command = app_mode.linux_terminal_command(["python", "script.py"])
                self.assertEqual(command, [program] + expected)


class TaskManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="qigumi_task_test_")
        self.addCleanup(self.temp.cleanup)
        self.account = AccountManager(self.temp.name).get("13800000000")
        self.account.data["auth_token"] = "token"
        self.params = {
            "goods_id": 123, "sku_id": 456, "num": 1, "answer_mode": "none",
            "target_ts": time.time() + 300, "no_proxy": True, "notify_mode": "none",
        }

    def test_concurrent_reject_duplicate_is_atomic(self):
        manager = TaskManager()
        self.addCleanup(manager.shutdown, 5)
        barrier = threading.Barrier(4)
        rejected = []

        def start():
            barrier.wait(timeout=5)
            try:
                manager.add(self.account, self.params, allow_duplicates=False)
            except DuplicateTaskError:
                rejected.append(1)

        threads = [threading.Thread(target=start) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(rejected), 3)
        self.assertEqual(len(manager.list_records()), 1)
        manager.stop_all()
        self.assertTrue(manager.wait_all(10))

    def test_clear_keeps_record_until_finalization_complete(self):
        manager = TaskManager()
        record = TaskRecord(1, self.account, self.params)
        record.finished = True
        record.finalizing = True
        manager._records.append(record)
        self.assertEqual(manager.clear_finished(), 0)
        self.assertIsNotNone(manager.detail(1))
        record.result = {"pay_url": "https://example.test/pay", "lines": ["done"]}
        record.finalizing = False
        self.assertEqual(manager.clear_finished(), 1)
        self.assertIsNone(manager.detail(1))


class FakeTasks:
    def __init__(self):
        self.added = []

    def find_active(self, *args):
        return None

    def add(self, account, params, label="", allow_duplicates=True):
        self.added.append((account, params, label, allow_duplicates))
        return SimpleNamespace(id=len(self.added))

    def list_records(self):
        return []

    def active_count(self):
        return 0

    def detail(self, task_id):
        return getattr(self, "detail_value", None)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="qigumi_webui_http_")
        self.addCleanup(self.temp.cleanup)
        accounts = AccountManager(os.path.join(self.temp.name, "accounts"))
        config = Config(os.path.join(self.temp.name, "config.json"))
        config.update({
            "webui_enabled": True,
            "webui_host": "127.0.0.1",
            "webui_port": 0,
            "webui_password_hash": hash_password("test-password", iterations=10_000),
            "deepseek_api_key": "do-not-expose",
        })
        configs = TaskConfigManager(os.path.join(self.temp.name, "configs"))
        self.runtime = WebUIManager(accounts, config, configs, tasks=FakeTasks())
        self.runtime.start()
        self.addCleanup(self.runtime.stop)
        self.port = self.runtime.status()["port"]
        self.cookie = ""
        self.csrf = ""

    def request(self, method, path, body=None, *, authenticated=False, csrf=True, origin=None):
        headers = {}
        if body is not None:
            body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if authenticated:
            headers["Cookie"] = self.cookie
            if csrf:
                headers["X-CSRF-Token"] = self.csrf
        if origin:
            headers["Origin"] = origin
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        set_cookie = response.getheader("Set-Cookie") or ""
        content_type = response.getheader("Content-Type") or ""
        connection.close()
        payload = json.loads(raw) if "application/json" in content_type else raw
        return response.status, payload, set_cookie

    def login(self):
        status, payload, cookie = self.request("POST", "/api/login", {"password": "test-password"})
        self.assertEqual(status, 200)
        self.cookie = cookie.split(";", 1)[0]
        self.csrf = payload["data"]["csrf"]

    def test_authentication_csrf_assets_and_settings(self):
        status, payload, _ = self.request("GET", "/api/session")
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["authenticated"])
        status, _, _ = self.request("GET", "/api/accounts")
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/login", {"password": "bad"})
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/login", {"password": "test-password"},
                                    origin="https://evil.example")
        self.assertEqual(status, 403)
        self.login()
        status, payload, _ = self.request("GET", "/api/accounts", authenticated=True, csrf=False)
        self.assertEqual(status, 403)
        status, payload, _ = self.request("GET", "/api/accounts", authenticated=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["accounts"], [])
        status, payload, _ = self.request("GET", "/api/settings", authenticated=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["settings"]["deepseek_api_key"], "")
        self.assertNotIn("webui_password_hash", payload["data"]["settings"])
        status, page, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", page.lower())
        status, script, _ = self.request("GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn(b"api", script)
        self.assertIn(b"form: form.id", script)
        status, stylesheet, _ = self.request("GET", "/static/style.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--bg", stylesheet)

    def test_logout_invalidates_session(self):
        self.login()
        status, _, _ = self.request("POST", "/api/logout", {}, authenticated=True)
        self.assertEqual(status, 200)
        status, _, _ = self.request("GET", "/api/accounts", authenticated=True)
        self.assertEqual(status, 401)

    def test_disable_webui_returns_response_and_stops_listener(self):
        self.login()
        status, payload, _ = self.request("POST", "/api/webui", {
            "enabled": False, "host": "127.0.0.1", "port": 8765,
        }, authenticated=True)
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["running"])
        self.assertFalse(self.runtime.status()["enabled"])
        self.assertEqual(self.runtime._active_requests, 0)
        with self.assertRaises(APIError):
            self.runtime.ensure_accepting()
        self.cookie = ""
        with self.assertRaises(OSError):
            self.request("GET", "/api/session")


if __name__ == "__main__":
    unittest.main()
