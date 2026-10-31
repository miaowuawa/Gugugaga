# -*- coding: utf-8 -*-
"""奇谷米抢票器 WebUI。"""
import threading

_runtime = None
_runtime_lock = threading.Lock()


def get_runtime(accounts, config=None):
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            from .server import WebUIManager
            _runtime = WebUIManager(accounts, config=config)
        return _runtime


def stop_runtime():
    global _runtime
    with _runtime_lock:
        runtime = _runtime
        _runtime = None
    if runtime is not None:
        runtime.service.stop_notify()
        runtime.stop()
