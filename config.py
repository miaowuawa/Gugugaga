# -*- coding: utf-8 -*-
"""工具配置文件：保存 DeepSeek API Key、默认参数等。

配置文件路径: <项目根>/config.json（可通过环境变量 QIGUMI_GRABBER_CONFIG 覆盖）。
"""
import json
import os
import sys
import threading

DEFAULT_CONFIG = {
    "deepseek_api_key": "",
    "deepseek_base_url": "https://api.deepseek.com",
    "deepseek_model": "deepseek-v4-flash",
    "proxy_extract_url": "",  # 代理提取链接（兼容巨量、闪臣；全局复用）
    "serverchan_sendkey": "",  # Server酱³ SendKey（全局，每个任务复用）
    "default_refresh_delay_ms": 500,
    "default_order_delay_ms": 500,
    "default_max_retries": 0,
    "default_answer_time_seconds": 6,
    "default_answer_retries": 3,  # 最大答题次数（0=无限）
    "default_pay_type": "2",
    # 启动界面模式：auto=自动检测，gui=每个任务新开终端，headless=当前终端多任务。
    "ui_mode": "auto",
    # WebUI 默认仅监听本机且关闭；密码只保存 PBKDF2 哈希，不保存明文。
    "webui_enabled": False,
    "webui_host": "127.0.0.1",
    "webui_port": 8765,
    "webui_password_hash": "",
}


_CONFIG_LOCKS = {}
_CONFIG_LOCKS_GUARD = threading.Lock()


def _config_lock(path: str):
    key = os.path.abspath(path)
    with _CONFIG_LOCKS_GUARD:
        if key not in _CONFIG_LOCKS:
            _CONFIG_LOCKS[key] = threading.RLock()
        return _CONFIG_LOCKS[key]


def config_path() -> str:
    override = os.environ.get("QIGUMI_GRABBER_CONFIG")
    if override:
        return override
    # PyInstaller 冻结模式：config.json 放在 exe 同级目录（__file__ 指向临时解压目录）
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "config.json")


class Config:
    def __init__(self, path: str = None):
        self.path = path or config_path()
        self.data = dict(DEFAULT_CONFIG)
        # TUI、Web 请求和后台任务可能同时读取/更新同一个文件。
        self._lock = _config_lock(self.path)
        self._load()

    def _load(self):
        with self._lock:
            if os.path.exists(self.path):
                try:
                    with open(self.path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        self.data.update(loaded)
                except Exception:
                    pass

    def save(self):
        with self._lock:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)

    def get(self, key: str, default=None):
        # 允许 WebUI 修改后无需重启 TUI/后台任务即可看到最新设置。
        self._load()
        return self.data.get(key, default)

    def set(self, key: str, value):
        self.update({key: value})

    def update(self, values: dict):
        with self._lock:
            self._load()
            self.data.update(values)
            self.save()
