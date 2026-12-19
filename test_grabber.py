# -*- coding: utf-8 -*-
"""抢票引擎下单低延迟与兼容性离线测试。

运行：
    PYTHONPATH=.. python -m unittest qigumi_grabber.test_grabber -v
"""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import requests

from qigumi_grabber.account import random_device
from qigumi_grabber.client import QiGuMiClient
from qigumi_grabber.grabber import GrabTask


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def _ok(body=None, msg="ok"):
    return FakeResponse({"h": {"code": 200, "msg": msg, "success": True}, "b": body or {}})


def _err(code=400, msg="fail", status_code=200):
    return FakeResponse({"h": {"code": code, "msg": msg, "success": False}, "b": None},
                        status_code=status_code)


class FakeAccount:
    def __init__(self, client):
        self._client = client
        self.phone = "13800000000"
        self.data = {"phone": self.phone, "nickname": "测试", "auth_token": "tok"}

    def new_client(self):
        return self._client


class ClientSessionAndRetryTests(unittest.TestCase):
    def test_client_uses_persistent_session_and_resets_on_proxy_change(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        self.addCleanup(client.close)
        first_session = client.session
        self.assertIsInstance(first_session, requests.Session)

        # 相同代理不重置连接池。
        client.set_proxies(None)
        self.assertIs(client.session, first_session)

        # 切换代理时必须重置连接池。
        client.set_proxies({"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"})
        second_session = client.session
        self.assertIsNot(second_session, first_session)

    def test_order_confirm_retries_once_on_stale_keepalive_without_sleep(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        self.addCleanup(client.close)
        calls = []

        def fake_post(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise requests.exceptions.ConnectionError(
                    "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))"
                )
            return _ok({"payment": "88.00"})

        with mock.patch.object(client.session, "post", side_effect=fake_post), \
                mock.patch("qigumi_grabber.client.time.sleep") as mock_sleep:
            resp = client.order_confirm(sku_id=1, num=1, retry=0)

        self.assertEqual(len(calls), 2)
        self.assertEqual(resp.json()["b"]["payment"], "88.00")
        mock_sleep.assert_not_called()

    def test_create_order_does_not_auto_retry_on_stale_keepalive(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        self.addCleanup(client.close)
        calls = []

        def fake_post(*args, **kwargs):
            calls.append(kwargs)
            raise requests.exceptions.ConnectionError(
                "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))"
            )

        with mock.patch.object(client.session, "post", side_effect=fake_post):
            with self.assertRaises(requests.exceptions.ConnectionError):
                client.create_order(goods_id=1, sku_id=2, num=1, payment="88.00", retry=0)

        self.assertEqual(len(calls), 1)

    def test_order_hot_path_with_retry_zero_has_no_hidden_backoff(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        self.addCleanup(client.close)

        # code=300 属于 RETRYABLE_CODES；retry=0 时必须立刻返回，不得 sleep 0.8s+。
        with mock.patch.object(client.session, "post", return_value=_err(code=300, msg="系统繁忙")) as mock_post, \
                mock.patch("qigumi_grabber.client.time.sleep") as mock_sleep:
            resp = client.order_confirm(sku_id=1, num=1, retry=0)

        self.assertEqual(mock_post.call_count, 1)
        self.assertEqual(resp.json()["h"]["code"], 300)
        mock_sleep.assert_not_called()


class GrabberLatencyTests(unittest.TestCase):
    def _make_params(self, **overrides):
        params = {
            "goods_id": 300083295,
            "sku_id": 32619,
            "num": 1,
            "venue_id": 10563,
            "buyer_ids": "1001",
            "write_off_phone": "13800000000",
            "answer_mode": "none",
            "no_proxy": True,
            "refresh_delay_ms": 500,
            "order_delay_ms": 500,
            "max_retries": 3,
            "target_ts": 0,
            "pay_type": "2",
        }
        params.update(overrides)
        return params

    def test_non_answer_ticket_presyncs_buyer_and_orders_without_extra_roundtrip(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        call_order = []

        def fake_post(url, *args, **kwargs):
            if url.endswith("/buyer/saveSelectedBuyer"):
                call_order.append("saveSelectedBuyer")
                return _ok()
            if url.endswith("/pay/orderConfirm"):
                call_order.append("orderConfirm")
                return _ok({"payment": "88.00"})
            if url.endswith("/pay/createOrder"):
                call_order.append("createOrder")
                return _ok({"order_code": "ORD-1"})
            if url.endswith("/pay/payOrder"):
                call_order.append("payOrder")
                return _ok({"pay_url": "https://mclient.alipay.com/pay"})
            raise AssertionError(f"Unexpected URL: {url}")

        task = GrabTask(FakeAccount(client), self._make_params())
        with mock.patch.object(client.session, "post", side_effect=fake_post), \
                mock.patch("qigumi_grabber.client.time.sleep") as mock_client_sleep:
            # 模拟开抢前预热回调先执行。
            task._prepare_before_sale(client)
            self.assertEqual(call_order, ["saveSelectedBuyer"])
            self.assertTrue(task._buyer_synced)

            # 到点下单：不再重复调用 saveSelectedBuyer。
            call_order.clear()
            result = task._try_order(client, 1)

        self.assertTrue(result["ok"])
        self.assertEqual(result["order_code"], "ORD-1")
        self.assertEqual(call_order, ["orderConfirm", "createOrder", "payOrder"])
        mock_client_sleep.assert_not_called()

    def test_buyer_sync_runs_once_across_retries_and_resyncs_on_buyer_error(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        call_order = []
        confirm_calls = 0

        def fake_post(url, *args, **kwargs):
            nonlocal confirm_calls
            if url.endswith("/buyer/saveSelectedBuyer"):
                call_order.append("saveSelectedBuyer")
                return _ok()
            if url.endswith("/pay/orderConfirm"):
                confirm_calls += 1
                call_order.append(f"orderConfirm#{confirm_calls}")
                if confirm_calls == 1:
                    return _err(code=300, msg="系统繁忙")
                if confirm_calls == 2:
                    return _err(code=400, msg="请先选择实名购买人")
                return _ok({"payment": "88.00"})
            if url.endswith("/pay/createOrder"):
                call_order.append("createOrder")
                return _ok({"order_code": "ORD-2"})
            if url.endswith("/pay/payOrder"):
                call_order.append("payOrder")
                return _ok({"pay_url": "https://mclient.alipay.com/pay"})
            raise AssertionError(f"Unexpected URL: {url}")

        task = GrabTask(FakeAccount(client), self._make_params())
        with mock.patch.object(client.session, "post", side_effect=fake_post), \
                mock.patch("qigumi_grabber.client.time.sleep") as mock_client_sleep:
            r1 = task._try_order(client, 1)
            r2 = task._try_order(client, 2)
            r3 = task._try_order(client, 3)

        self.assertFalse(r1["ok"])
        self.assertFalse(r2["ok"])
        self.assertTrue(r3["ok"])
        # 第 1 次同步购买人；第 2 次跳过重复同步；第 2 次报实名购买人错误后，第 3 次自动重新同步。
        self.assertEqual(
            call_order,
            [
                "saveSelectedBuyer", "orderConfirm#1",
                "orderConfirm#2",
                "saveSelectedBuyer", "orderConfirm#3", "createOrder", "payOrder",
            ],
        )
        # 底层 client._do_request 遇到 code=300 时不能静默指数退避。
        mock_client_sleep.assert_not_called()

    def test_presync_failure_falls_back_cleanly_at_order_time(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        buyer_attempts = 0

        def fake_post(url, *args, **kwargs):
            nonlocal buyer_attempts
            if url.endswith("/buyer/saveSelectedBuyer"):
                buyer_attempts += 1
                if buyer_attempts == 1:
                    return _err(code=400, msg="商品未开售")
                return _ok()
            if url.endswith("/pay/orderConfirm"):
                return _ok({"payment": "0"})
            if url.endswith("/pay/createOrder"):
                return _ok({"order_code": "ORD-3"})
            if url.endswith("/pay/payOrder"):
                return _ok()
            raise AssertionError(f"Unexpected URL: {url}")

        task = GrabTask(FakeAccount(client), self._make_params())
        with mock.patch.object(client.session, "post", side_effect=fake_post):
            task._prepare_before_sale(client)
            self.assertFalse(task._buyer_synced)
            result = task._try_order(client, 1)

        self.assertTrue(result["ok"])
        self.assertTrue(task._buyer_synced)
        self.assertEqual(buyer_attempts, 2)

    def test_presale_without_buyers_warms_connection_via_fetch_config(self):
        client = QiGuMiClient(device=random_device(), auth_token="tok")
        task = GrabTask(FakeAccount(client), self._make_params(buyer_ids=""))

        with mock.patch.object(client, "fetch_config", return_value=True) as mock_fetch:
            task._prepare_before_sale(client)

        mock_fetch.assert_called_once()
        kwargs = mock_fetch.call_args.kwargs
        self.assertEqual(kwargs.get("retry"), 0)
        self.assertIsNotNone(kwargs.get("timeout"))

    def test_jittered_zero_is_zero_and_sleep_is_interruptible(self):
        self.assertEqual(GrabTask._jittered(0.0), 0.0)
        for _ in range(20):
            val = GrabTask._jittered(0.5)
            self.assertGreaterEqual(val, 0.4)
            self.assertLessEqual(val, 0.6)

        task = GrabTask(SimpleNamespace(get_client=lambda: None), self._make_params())
        task.stop()
        start = time.monotonic()
        self.assertTrue(task._sleep(5.0))
        self.assertLess(time.monotonic() - start, 0.2)

    def test_wait_until_target_triggers_pre_order_callback_before_deadline(self):
        events = []
        task = GrabTask(SimpleNamespace(get_client=lambda: None), self._make_params())
        with mock.patch("qigumi_grabber.grabber.PRE_ORDER_PREPARE_LEAD_SECONDS", 0.15), \
                mock.patch("qigumi_grabber.grabber.PRE_ORDER_MIN_REMAINING_SECONDS", 0.05):
            target_ts = time.time() + 0.25
            stopped = task._wait_until_target(
                target_ts,
                on_pre_order=lambda: events.append(time.time()),
            )
            finished_at = time.time()

        self.assertFalse(stopped)
        self.assertEqual(len(events), 1)
        self.assertLess(events[0], target_ts)
        self.assertGreaterEqual(finished_at, target_ts - 0.005)


if __name__ == "__main__":
    unittest.main()
