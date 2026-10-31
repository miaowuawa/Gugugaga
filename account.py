# -*- coding: utf-8 -*-
"""账号管理：每个账号独立一个环境文件（JSON），含设备指纹/请求头标识/auth_token。"""
import json
import os
import sys
import threading
import time

from . import crypto
from .client import QiGuMiClient, parse_resp
from .headers import gen_session_id, gen_uxid, gen_visitor_id

# 真实常见手机机型档案（与 qigumi-node internal/device 一致）
DEVICE_PHONE = "phone"
DEVICE_TABLET = "tablet"

_ACCOUNT_LOCKS = {}
_ACCOUNT_LOCKS_GUARD = threading.Lock()


def _account_lock(path: str):
    """同一进程内所有 Account 实例共享文件锁。"""
    key = os.path.abspath(path)
    with _ACCOUNT_LOCKS_GUARD:
        if key not in _ACCOUNT_LOCKS:
            _ACCOUNT_LOCKS[key] = threading.RLock()
        return _ACCOUNT_LOCKS[key]

_PHONE_DEVICE_PROFILES = [
    ("M2012K11AC", "13", "1080", "2400"), ("M2102J20SG", "13", "1080", "2400"),
    ("2201123G", "13", "1080", "2400"), ("22101316C", "14", "1080", "2460"),
    ("2304FPN6DC", "14", "1220", "2712"), ("23090RA98C", "14", "1220", "2670"),
    ("23116PN5BC", "14", "1440", "3200"), ("M2007J22C", "12", "1080", "2400"),
    ("2201117TL", "12", "1080", "2340"), ("22011211C", "13", "1080", "2400"),
    ("23013RK75C", "14", "1220", "2712"), ("23127PN0CC", "14", "1440", "3200"),
    ("24031PN0DG", "14", "1440", "3200"), ("PGFM10", "14", "1080", "2412"),
    ("PHB11000", "14", "1220", "2712"), ("PJF11000", "14", "1220", "2712"),
    ("CPH2581", "14", "1080", "2412"), ("CPH2609", "14", "1080", "2412"),
    ("RMX3710", "14", "1080", "2412"), ("RMX3835", "13", "1080", "2400"),
    ("RMX3900", "14", "1080", "2412"), ("V2304A", "14", "1080", "2340"),
    ("V2309A", "14", "1220", "2712"), ("V2324A", "14", "1440", "3200"),
    ("V2302A", "14", "1080", "2400"), ("V2328A", "14", "2800", "1260"),
    ("V2306A", "14", "1080", "2340"), ("NOH-AN00", "12", "1176", "2400"),
    ("CET-AL00", "12", "1228", "2700"), ("DCO-AL00", "12", "1260", "2844"),
    ("FMR-AN00", "14", "1224", "2700"), ("PGT-AN10", "13", "1212", "2664"),
    ("CMA-AN00", "13", "1080", "2388"), ("REP-AN00", "12", "1080", "2400"),
    ("SM-S9210", "14", "1080", "2340"), ("SM-S9280", "14", "1440", "3120"),
    ("SM-A5460", "13", "1080", "2400"), ("SM-F731B", "13", "1080", "2340"),
    ("M351", "13", "1080", "2400"), ("L100", "13", "1080", "2400"),
    ("ZTE7531", "13", "1080", "2400"), ("NX729J", "13", "1080", "2400"),
    ("XT2241-2", "13", "1080", "2400"),
]

# 平板档案。device_name 对应 APK 中 Base64(Build.BRAND + " " + Build.MODEL)。
_TABLET_DEVICE_PROFILES = [
    ("23043RP34C", "Xiaomi 23043RP34C", "14", "1800", "2880"),
    ("24018RPACC", "Xiaomi 24018RPACC", "14", "1800", "2880"),
    ("SM-X810", "samsung SM-X810", "14", "1752", "2800"),
    ("SM-X910", "samsung SM-X910", "14", "1848", "2960"),
    ("DBY-W09", "HUAWEI DBY-W09", "12", "1600", "2560"),
    ("HEY-W09", "HONOR HEY-W09", "13", "1600", "2560"),
    ("SM-T819", "samsung SM-T819", "7", "1600", "2560"),
    ("SM-T320", "samsung SM-T320", "14", "1600", "2560"),
    ("SM-T870", "samsung SM-T870", "13", "1600", "2560"),
    ("SM-T970", "samsung SM-T970", "13", "1752", "2800"),
    ("SM-X700", "samsung SM-X700", "14", "1600", "2560"),
    ("SM-X900", "samsung SM-X900", "14", "1848", "2960"),
    ("SM-X110", "samsung SM-X110", "14", "1200", "1920"),
    ("SM-X210", "samsung SM-X210", "14", "1200", "1920"),
    ("SM-X510", "samsung SM-X510", "15", "1600", "2560"),
    ("SM-X610", "samsung SM-X610", "15", "1600", "2560"),
    ("SM-P610", "samsung SM-P610", "12", "1200", "2000"),
    ("SM-P615", "samsung SM-P615", "12", "1200", "2000"),
    ("23073RPBFG", "Xiaomi 23073RPBFG", "15", "1920", "1200"),
    ("23043RP34G", "Xiaomi 23043RP34G", "14", "1800", "2880"),
    ("24018RPACG", "Xiaomi 24018RPACG", "14", "1800", "2880"),
    ("2405CPX3DG", "Xiaomi 2405CPX3DG", "15", "1920", "1200"),
    ("Pad 5", "Xiaomi Pad 5", "13", "1600", "2560"),
    ("Redmi Pad", "Xiaomi Redmi Pad", "14", "1200", "2000"),
    ("Pad SE", "Xiaomi Pad SE", "13", "1600", "2560"),
    ("Pad 6", "Xiaomi Pad 6", "14", "1800", "2880"),
    ("Pad 6 Pro", "Xiaomi Pad 6 Pro", "14", "1800", "2880"),
    ("Pad 6S Pro", "Xiaomi Pad 6S Pro", "15", "2032", "3048"),
    ("AGS-W09", "HUAWEI AGS-W09", "12", "1200", "1920"),
    ("BAH-W09", "HUAWEI BAH-W09", "12", "1200", "1920"),
    ("KOB-W09", "HUAWEI KOB-W09", "12", "1200", "1920"),
    ("AGS3-W09", "HUAWEI AGS3-W09", "12", "1200", "1920"),
    ("AGS3K-W09", "HUAWEI AGS3K-W09", "12", "1200", "1920"),
    ("BAH3-W09", "HUAWEI BAH3-W09", "12", "1200", "1920"),
    ("DBY2-W09", "HUAWEI DBY2-W09", "13", "1600", "2560"),
    ("GOT-W09", "HUAWEI GOT-W09", "13", "1600", "2560"),
    ("BKY-W09", "HUAWEI BKY-W09", "14", "1840", "2800"),
    ("ELN-W09", "HUAWEI ELN-W09", "14", "1600", "2560"),
    ("HEY2-W09", "HONOR HEY2-W09", "14", "1600", "2560"),
    ("AGM3-W09HN", "HONOR AGM3-W09HN", "13", "1200", "1920"),
    ("AGM3-W09", "HONOR AGM3-W09", "13", "1200", "1920"),
    ("Pad 20", "HONOR Pad 20", "16", "1872", "3000"),
    ("Pad V9", "HONOR Pad V9", "15", "1840", "2800"),
    ("Pad 9", "HONOR Pad 9", "14", "1600", "2560"),
    ("Pad X9", "HONOR Pad X9", "14", "1200", "2000"),
    ("Pad X8", "HONOR Pad X8", "13", "1200", "1920"),
    ("TB-J606F", "Lenovo TB-J606F", "11", "1200", "2000"),
    ("TB-J616F", "Lenovo TB-J616F", "11", "1200", "2000"),
    ("TB-J706F", "Lenovo TB-J706F", "12", "1200", "2000"),
    ("TB-J716F", "Lenovo TB-J716F", "13", "1200", "2000"),
    ("TB128FU", "Lenovo TB128FU", "13", "1200", "2000"),
    ("TB125FU", "Lenovo TB125FU", "13", "1200", "2000"),
    ("TB350FU", "Lenovo TB350FU", "14", "1200", "1920"),
    ("TB370FU", "Lenovo TB370FU", "14", "1200", "1920"),
    ("Tab M10 Plus", "Lenovo Tab M10 Plus", "9", "1200", "1920"),
    ("Tab P11", "Lenovo Tab P11", "11", "1200", "2000"),
    ("Tab P11 Gen2", "Lenovo Tab P11 Gen2", "13", "1200", "2000"),
    ("Tab P12", "Lenovo Tab P12", "14", "1840", "2800"),
    ("T21", "Nokia T21", "12", "1200", "2000"),
    ("T20", "Nokia T20", "11", "1200", "2000"),
    ("Pad2", "vivo Pad2", "13", "1968", "2800"),
    ("Pad3", "vivo Pad3", "14", "2064", "3096"),
    ("PA2170", "OPPO Pad", "12", "1600", "2560"),
    ("OPD2101", "OPPO Pad Air", "13", "1200", "2000"),
    ("OPD2202", "OPPO Pad 2", "14", "2000", "2800"),
    ("OPD2301", "OPPO Pad 3", "15", "2000", "2800"),
    ("Acer One 10", "Acer One 10", "11", "1200", "1920"),
    ("Nexus 9", "HTC Nexus 9", "7", "1536", "2048"),
    ("Pixel Tablet", "Google Pixel Tablet", "14", "1600", "2560"),
    ("Pixel C", "Google Pixel C", "8", "1800", "2560"),
]

_APP_VERSIONS = [("45", "1.1.50")]

def _default_env_dir() -> str:
    """默认账号环境目录：PyInstaller 冻结模式放在 exe 同级 accounts/。"""
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "accounts")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "accounts")


DEFAULT_DIR = _default_env_dir()


def normalize_device_type(device_type: str) -> str:
    """将设备类型规范为 phone/tablet，拒绝悄悄生成错误指纹。"""
    value = str(device_type or DEVICE_PHONE).strip().lower()
    aliases = {"0": DEVICE_PHONE, "1": DEVICE_TABLET, "pad": DEVICE_TABLET}
    value = aliases.get(value, value)
    if value not in (DEVICE_PHONE, DEVICE_TABLET):
        raise ValueError(f"不支持的设备类型: {device_type}")
    return value


def random_device(device_type: str = DEVICE_PHONE) -> dict:
    import random
    device_type = normalize_device_type(device_type)
    if device_type == DEVICE_TABLET:
        model, device_name, osv, w, h = random.choice(_TABLET_DEVICE_PROFILES)
    else:
        model, osv, w, h = random.choice(_PHONE_DEVICE_PROFILES)
        device_name = model  # 兼容原有手机账号的指纹格式
    vc, vn = random.choice(_APP_VERSIONS)
    return {
        "device_type": device_type,
        "device_type_code": 1 if device_type == DEVICE_TABLET else 0,
        "android_version": osv,
        "device_model": model,
        "device_name": device_name,
        "screen_wid": w,
        "screen_hig": h,
        "version_code": vc,
        "version_num": vn,
    }


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Account:
    def __init__(self, env_dir: str, phone: str, region: str = "86"):
        self.env_dir = env_dir
        self.phone = phone
        self.region = region
        self.path = os.path.join(env_dir, f"{phone}.json")
        # 多任务/Web/TUI 共享按路径加锁；即使误建两个实例也不会争用 tmp。
        self._lock = _account_lock(self.path)
        self.data = self._load()
        self.client = None

    # ---------- 环境文件 ----------

    def _load(self) -> dict:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"phone": self.phone, "region": self.region, "created_at": _now()}

    def save(self):
        with self._lock:
            os.makedirs(self.env_dir, exist_ok=True)
            tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)

    def ensure_env(self):
        """首次使用时生成独立设备指纹与请求头标识。"""
        changed = False
        if not self.data.get("device"):
            self.data["device"] = random_device()
            changed = True
        else:
            device = self.data["device"]
            # 兼容旧环境文件：旧版全部是手机且没有显式设备类型。
            device_type = normalize_device_type(device.get("device_type", DEVICE_PHONE))
            if device.get("device_type") != device_type:
                device["device_type"] = device_type
                changed = True
            device_type_code = 1 if device_type == DEVICE_TABLET else 0
            if device.get("device_type_code") != device_type_code:
                device["device_type_code"] = device_type_code
                changed = True
            if not device.get("device_name"):
                device["device_name"] = device.get("device_model", "")
                changed = True
        if not self.data.get("uxid"):
            self.data["uxid"] = gen_uxid()
            changed = True
        if not self.data.get("visitor_id"):
            self.data["visitor_id"] = gen_visitor_id()
            changed = True
        if not self.data.get("session_id"):
            self.data["session_id"] = gen_session_id()
            changed = True
        if changed:
            self.save()

    def set_device_type(self, device_type: str):
        """切换账号模拟设备；类型变化时生成一套自洽的新设备档案。"""
        device_type = normalize_device_type(device_type)
        current = self.data.get("device") or {}
        current_type = normalize_device_type(current.get("device_type", DEVICE_PHONE))
        if not current or current_type != device_type:
            self.data["device"] = random_device(device_type)
            self.data["updated_at"] = _now()
            self.client = None
            self.save()
        else:
            self.ensure_env()

    def device_type(self) -> str:
        device = self.data.get("device") or {}
        return normalize_device_type(device.get("device_type", DEVICE_PHONE))

    # ---------- 客户端 ----------

    def new_client(self) -> QiGuMiClient:
        """创建一个独立的客户端，供单个抢票任务独占使用。

        多任务模式下每个任务有自己的代理设置、动态密钥和请求计数器，
        避免同一账号并发跑多个任务时互相覆盖 ``set_proxies``。
        """
        with self._lock:
            self.ensure_env()
            client = QiGuMiClient(
                device=dict(self.data["device"]),
                uxid=self.data.get("uxid"),
                visitor_id=self.data.get("visitor_id"),
                session_id=self.data.get("session_id"),
                auth_token=self.data.get("auth_token", ""),
            )
            # 复用登录/账号检查时从 configuration/query 拉到的动态 AES
            # key/iv，避免任务使用过期兜底密钥导致加密字段（核销手机号等）
            # 被服务端拒绝；没有缓存时仍使用内置兜底值。
            source = self.client
            if source is not None:
                client.signer.set_key_iv(source.signer.aes_key, source.signer.aes_iv)
            return client

    def get_client(self) -> QiGuMiClient:
        with self._lock:
            self.ensure_env()
            if self.client is None:
                self.client = QiGuMiClient(
                    device=self.data["device"],
                    uxid=self.data.get("uxid"),
                    visitor_id=self.data.get("visitor_id"),
                    session_id=self.data.get("session_id"),
                    auth_token=self.data.get("auth_token", ""),
                )
            return self.client

    def refresh_config(self):
        """拉取 configuration/query 更新动态 AES key（登录前先调用）。"""
        return self.get_client().fetch_config()

    # ---------- 登录 ----------

    def send_code(self) -> str:
        self.refresh_config()
        resp = self.get_client().send_validate_code(self.phone, self.region)
        r = parse_resp(resp)
        if not r["ok"]:
            return f"发送失败: code={r['code']} msg={r['msg']}"
        return "验证码已发送"

    def login_sms(self, code: str) -> str:
        resp = self.get_client().sms_login(self.phone, self.region, code)
        r = parse_resp(resp)
        if not r["ok"]:
            return f"登录失败: code={r['code']} msg={r['msg']}"
        token = self.get_client().auth_token
        if not token:
            return "登录失败: 响应未包含 auth_token"
        self.data["auth_token"] = token
        self.data["status"] = "active"
        self.data["updated_at"] = _now()
        self.save()
        self._refresh_user_info()
        return "登录成功"

    def login_password(self, password: str) -> str:
        self.refresh_config()
        resp = self.get_client().password_login(self.phone, self.region, password)
        r = parse_resp(resp)
        if not r["ok"]:
            return f"登录失败: code={r['code']} msg={r['msg']}"
        token = self.get_client().auth_token
        if not token:
            return "登录失败: 响应未包含 auth_token"
        self.data["auth_token"] = token
        self.data["status"] = "active"
        self.data["updated_at"] = _now()
        self.save()
        self._refresh_user_info()
        return "登录成功"

    def _refresh_user_info(self):
        try:
            resp = self.get_client().get_user_info()
            r = parse_resp(resp)
            if r["ok"] and isinstance(r["body"], dict):
                b = r["body"]
                self.data["uid"] = str(b.get("id") or "")
                self.data["nickname"] = b.get("nickname") or ""
                self.data["status"] = "active"
            else:
                self.data["status"] = "token_invalid"
        except Exception:
            self.data["status"] = "error"
        self.data["last_check"] = _now()
        self.save()

    def check_status(self) -> str:
        """检查登录态，返回状态描述。"""
        if not self.data.get("auth_token"):
            return "未登录"
        try:
            resp = self.get_client().get_user_info()
            r = parse_resp(resp)
            if r["ok"] and isinstance(r["body"], dict):
                b = r["body"]
                self.data["uid"] = str(b.get("id") or "")
                self.data["nickname"] = b.get("nickname") or ""
                self.data["status"] = "active"
                self.data["last_check"] = _now()
                self.save()
                return f"已登录 (UID={self.data['uid']}, 昵称={self.data['nickname']})"
            self.data["status"] = "token_invalid"
            self.data["last_check"] = _now()
            self.save()
            return f"登录已失效: code={r['code']} msg={r['msg']}"
        except Exception as e:
            return f"检查异常: {e}"

    def is_token_invalid(self, r: dict) -> bool:
        """判断接口响应是否为登录失效（code=10 请重新登录）。"""
        return r is not None and not r.get("ok") and r.get("code") == 10

    def logout(self):
        self.data["auth_token"] = ""
        self.data["status"] = "logged_out"
        self.data["updated_at"] = _now()
        self.save()

    # ---------- 展示 ----------

    def summary(self) -> str:
        status = self.data.get("status", "logged_out")
        nick = self.data.get("nickname") or "-"
        if self.data.get("auth_token"):
            return f"{self.phone} [{status}] 昵称={nick}"
        return f"{self.phone} [未登录]"


class AccountManager:
    def __init__(self, env_dir: str = None):
        self.env_dir = env_dir or DEFAULT_DIR
        os.makedirs(self.env_dir, exist_ok=True)
        self._cache = {}
        self._lock = threading.RLock()

    def _path(self, phone: str) -> str:
        return os.path.join(self.env_dir, f"{phone}.json")

    def list_accounts(self) -> list:
        out = []
        for name in os.listdir(self.env_dir):
            if not name.endswith(".json"):
                continue
            phone = name[:-5]
            out.append(self.get(phone))
        # 账号文件首次创建时写入 created_at；老文件没有该字段时使用文件创建
        # 时间兜底。不要再按手机号排序，避免新增账号跳到列表中间。
        def added_at(account):
            value = account.data.get("created_at")
            if value:
                return str(value)
            try:
                return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getctime(account.path)))
            except OSError:
                return "9999-12-31 23:59:59"
        return sorted(out, key=lambda account: (added_at(account), account.phone))

    def get(self, phone: str) -> Account:
        with self._lock:
            if phone not in self._cache:
                self._cache[phone] = Account(self.env_dir, phone)
            return self._cache[phone]

    def remove(self, phone: str) -> bool:
        with self._lock:
            path = self._path(phone)
            with _account_lock(path):
                self._cache.pop(phone, None)
                if os.path.exists(path):
                    os.remove(path)
                    return True
                return False

    def clear_all(self) -> int:
        """删除账号目录中的全部账号环境文件，返回实际删除数量。"""
        removed = 0
        with self._lock:
            for name in os.listdir(self.env_dir):
                if not name.endswith(".json"):
                    continue
                phone = name[:-5]
                path = self._path(phone)
                # 与 save 共用文件锁，避免删除和写入相互覆盖。
                with _account_lock(path):
                    if os.path.isfile(path):
                        os.remove(path)
                        self._cache.pop(phone, None)
                        removed += 1
        return removed
