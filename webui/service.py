# -*- coding: utf-8 -*-
"""WebUI 业务接口。

这里只组合现有的账号、商品、任务配置和后台任务能力，不复制抢票逻辑。
TUI 与 WebUI 因而共享同一份本地数据和同一个 ``TaskManager``。
"""
import os
import re
import threading
import time
from urllib.parse import urlsplit

from qigumi_grabber import app_mode
from qigumi_grabber.account import DEVICE_PHONE, DEVICE_TABLET, random_device
from qigumi_grabber.client import QiGuMiClient, parse_resp
from qigumi_grabber.config import Config
from qigumi_grabber.goods import (
    GOODS_TYPE_COMMON,
    GOODS_TYPE_TICKET,
    GOODS_TYPE_VOUCHER,
    GOODS_TYPE_WRITE_OFF,
    classify_goods,
    extract_goods_info,
    extract_reservation_options,
)
from qigumi_grabber.grabber import normalize_questions
from qigumi_grabber.notify import MODE_AUDIO, MODE_BEEP, MODE_NAMES, MODE_NONE, MODE_TTS
from qigumi_grabber.task_config import TaskConfigManager, _safe_name
from qigumi_grabber.tasks import TASKS

PHONE_RE = re.compile(r"^1\d{10}$")


class APIError(Exception):
    """可安全返回给浏览器的中文业务错误。"""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = str(message)
        self.status = int(status)
        self.code = code


def _string(value, label: str, *, required: bool = True, limit: int = 500) -> str:
    value = str(value or "").strip()
    if required and not value:
        raise APIError(f"{label}不能为空")
    if len(value) > limit:
        raise APIError(f"{label}过长（最多 {limit} 个字符）")
    return value


def _integer(value, label: str, *, minimum=None, maximum=None) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        result = int(value)
    except (TypeError, ValueError):
        raise APIError(f"{label}必须是整数")
    if minimum is not None and result < minimum:
        raise APIError(f"{label}不能小于 {minimum}")
    if maximum is not None and result > maximum:
        raise APIError(f"{label}不能大于 {maximum}")
    return result


def _number(value, label: str, *, minimum=None, maximum=None) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value)
    except (TypeError, ValueError):
        raise APIError(f"{label}必须是数字")
    if minimum is not None and result < minimum:
        raise APIError(f"{label}不能小于 {minimum}")
    if maximum is not None and result > maximum:
        raise APIError(f"{label}不能大于 {maximum}")
    return result


def _phone(value) -> str:
    phone = _string(value, "手机号", limit=20)
    if not PHONE_RE.fullmatch(phone):
        raise APIError("手机号格式不正确（11 位，1 开头）")
    return phone


def _goods_id(value) -> int:
    raw = _string(value, "商品链接或 goods_id", limit=1000)
    if raw.isdigit():
        return _integer(raw, "goods_id", minimum=1)
    match = re.search(r"[?&]goods_id=(\d+)", raw)
    if not match:
        raise APIError("无法识别 goods_id，请粘贴分享链接或直接输入数字 ID")
    return _integer(match.group(1), "goods_id", minimum=1)


def _device_type(value) -> str:
    if value in (None, "", DEVICE_PHONE):
        return DEVICE_PHONE
    if value == DEVICE_TABLET:
        return DEVICE_TABLET
    raise APIError("模拟设备只能是 phone 或 tablet")


def _parsed(resp, action: str) -> dict:
    try:
        result = parse_resp(resp)
    except Exception as exc:
        raise APIError(f"{action}失败: {exc}", status=502, code="upstream_error")
    if not result.get("ok"):
        raise APIError(
            f"{action}失败: code={result.get('code')} msg={result.get('msg')}",
            status=400,
            code="token_invalid" if result.get("code") == 10 else "upstream_rejected",
        )
    return result


def _preview(value: str) -> str:
    value = value or ""
    if len(value) <= 8:
        return "已配置" if value else ""
    return f"{value[:4]}…{value[-4:]}"


SENSITIVE_PARAM_KEYS = {
    "deepseek_api_key", "materials", "serverchan_sendkey", "proxy_extract_url",
    "auth_token", "webui_password_hash",
}


def _safe_params(values) -> dict:
    params = dict(values or {})
    for key in SENSITIVE_PARAM_KEYS:
        params.pop(key, None)
    return params


class WebService:
    def __init__(self, accounts, config: Config = None, task_configs=None,
                 tasks=None, runtime=None):
        self.accounts = accounts
        self.config = config or Config()
        self.task_configs = task_configs or TaskConfigManager()
        self.tasks = tasks or TASKS
        self.runtime = runtime
        self._notify_lock = threading.Lock()
        self._notifier = None
        self._notify_timer = None

    # ---------- 概览与账号 ----------

    def overview(self) -> dict:
        records = self.tasks.list_records()
        return {
            "accounts": len(self.accounts.list_accounts()),
            "configs": len(self.task_configs.list_configs()),
            "active_tasks": self.tasks.active_count(),
            "total_tasks": len(records),
            "recent_tasks": list(reversed(records))[:5],
            "webui": self.webui_status(),
        }

    def list_accounts(self) -> dict:
        result = []
        for account in self.accounts.list_accounts():
            data = account.data
            result.append({
                "phone": account.phone,
                "region": data.get("region") or account.region or "86",
                "status": data.get("status") or "logged_out",
                "nickname": data.get("nickname") or "",
                "uid": data.get("uid") or "",
                "device_type": account.device_type(),
                "logged_in": bool(data.get("auth_token")),
                "last_check": data.get("last_check") or "",
                "created_at": data.get("created_at") or "",
            })
        return {"accounts": result}

    def _account(self, phone, require_login: bool = False):
        account = self.accounts.get(_phone(phone))
        if require_login and not account.data.get("auth_token"):
            raise APIError("该账号未登录，请先登录", code="not_logged_in")
        return account

    def send_sms(self, body: dict) -> dict:
        phone = _phone(body.get("phone"))
        region = _string(body.get("region") or "86", "区号", limit=8)
        account = self._account(phone)
        account.region = region
        account.data["region"] = region
        account.set_device_type(_device_type(body.get("device_type")))
        try:
            message = account.send_code()
        except Exception as exc:
            raise APIError(f"发送失败: {exc}", status=502, code="upstream_error")
        if not message.startswith("验证码已发送"):
            raise APIError(message)
        return {"message": message}

    def sms_login(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=False)
        code = _string(body.get("code"), "短信验证码", limit=20)
        try:
            message = account.login_sms(code)
        except Exception as exc:
            raise APIError(f"登录失败: {exc}", status=502, code="upstream_error")
        if "登录成功" not in message:
            raise APIError(message)
        return {"message": message, "account": self._account_summary(account)}

    def password_login(self, body: dict) -> dict:
        phone = _phone(body.get("phone"))
        region = _string(body.get("region") or "86", "区号", limit=8)
        password = _string(body.get("password"), "密码", limit=500)
        account = self._account(phone)
        account.region = region
        account.data["region"] = region
        account.set_device_type(_device_type(body.get("device_type")))
        try:
            message = account.login_password(password)
        except Exception as exc:
            raise APIError(f"登录失败: {exc}", status=502, code="upstream_error")
        if "登录成功" not in message:
            raise APIError(message)
        return {"message": message, "account": self._account_summary(account)}

    @staticmethod
    def _account_summary(account) -> dict:
        return {
            "phone": account.phone,
            "status": account.data.get("status") or "logged_out",
            "nickname": account.data.get("nickname") or "",
            "uid": account.data.get("uid") or "",
            "device_type": account.device_type(),
            "logged_in": bool(account.data.get("auth_token")),
        }

    def check_accounts(self, body: dict) -> dict:
        phone = body.get("phone")
        accounts = [self._account(phone)] if phone else self.accounts.list_accounts()
        if not accounts:
            return {"results": [], "message": "暂无账号"}
        results = []
        for account in accounts:
            try:
                message = account.check_status()
            except Exception as exc:
                message = f"检查异常: {exc}"
            results.append({"phone": account.phone, "message": message,
                            "ok": message.startswith("已登录")})
        return {"results": results}

    def delete_account(self, body: dict) -> dict:
        phone = _phone(body.get("phone"))
        if not self.accounts.remove(phone):
            raise APIError("账号不存在", status=404, code="not_found")
        return {"message": f"已删除账号 {phone} 的本地环境"}

    def clear_accounts(self, body: dict) -> dict:
        expected = time.strftime("%Y-%m-%d %H:%M")
        if _string(body.get("confirmation"), "确认时间", limit=30) != expected:
            raise APIError(f"时间不匹配，请输入当前时间 {expected}")
        try:
            removed = self.accounts.clear_all()
        except OSError as exc:
            raise APIError(f"清空账号失败: {exc}", status=500, code="storage_error")
        return {"message": f"已清空 {removed} 个账号环境", "removed": removed}

    # ---------- 购买人与地址 ----------

    def list_buyers(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        goods_id = body.get("goods_id")
        goods_id = _goods_id(goods_id) if goods_id not in (None, "") else None
        result = _parsed(account.get_client().get_buyer_list(goods_id), "获取购买人列表")
        payload = result.get("body") or {}
        return {"buyers": payload.get("buyer_list") or [],
                "buyer_limit": payload.get("buyer_limit") or 0}

    def save_buyer(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        name = _string(body.get("name"), "真实姓名", limit=100)
        reg_id = _string(body.get("reg_id"), "证件号码", limit=100)
        reg_type = _integer(body.get("reg_type") or 1, "证件类型", minimum=1, maximum=7)
        result = _parsed(account.get_client().add_buyer(name, reg_id, reg_type), "保存购买人")
        return {"message": "购买人已保存", "body": result.get("body") or {}}

    def delete_buyer(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        buyer_id = _string(body.get("buyer_id"), "buyer_id", limit=100)
        _parsed(account.get_client().del_buyer(buyer_id), "删除购买人")
        return {"message": "购买人已删除"}

    def list_addresses(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        result = _parsed(account.get_client().get_address_list(), "获取地址列表")
        payload = result.get("body") or {}
        addresses = payload.get("userAddressListRes") or payload.get("address_list") or []
        if not isinstance(addresses, list):
            addresses = []
        return {"addresses": addresses}

    def save_address(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        address_id = body.get("address_id")
        values = {
            "user_name": _string(body.get("user_name"), "收货人", limit=100),
            "phone": _string(body.get("address_phone"), "收货手机号", limit=30),
            "province": _string(body.get("province"), "省", limit=100),
            "city": _string(body.get("city"), "市", limit=100),
            "region": _string(body.get("region"), "区/县", limit=100),
            "detail": _string(body.get("detail"), "详细地址", limit=500),
            "is_default": 1 if body.get("is_default") in (True, 1, "1", "true") else 0,
            "action": 1 if address_id not in (None, "") else 0,
            "address_id": address_id,
        }
        result = _parsed(account.get_client().add_user_address(**values), "保存地址")
        return {"message": "地址已保存", "body": result.get("body") or {}}

    def delete_address(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        address_id = _string(body.get("address_id"), "地址 ID", limit=100)
        _parsed(account.get_client().del_user_address(address_id), "删除地址")
        return {"message": "地址已删除"}

    # ---------- 商品与任务配置 ----------

    @staticmethod
    def _public_client():
        return QiGuMiClient(device=random_device())

    def goods_detail(self, body: dict) -> dict:
        goods_id = _goods_id(body.get("goods_id"))
        result = _parsed(self._public_client().get_goods_detail(goods_id), "获取商品详情")
        payload = result.get("body") or {}
        info = extract_goods_info(payload)
        goods_type = classify_goods(payload)
        skus = info.get("sku_list") or []
        if goods_type == GOODS_TYPE_TICKET:
            skus = []
            for venue in info.get("venue_list") or []:
                for sku in venue.get("ticket_sku_list") or []:
                    skus.append({
                        "sku_id": sku.get("sku_id"),
                        "name": sku.get("name") or "",
                        "price": sku.get("price"),
                        "store": sku.get("ticket_surplus_store"),
                        "venue_id": venue.get("venue_id"),
                        "venue_show_time": venue.get("venue_show_time") or "",
                        "status": sku.get("ticket_sku_status_name") or "",
                    })
        return {"info": info, "skus": skus,
                "reservation_options": extract_reservation_options(payload)}

    def goods_reservations(self, body: dict) -> dict:
        goods_id = _goods_id(body.get("goods_id"))
        store_choice_id = _integer(body.get("store_choice_id"), "门店选项 ID", minimum=1)
        result = _parsed(
            self._public_client().choose_reservation_goods_store(goods_id, store_choice_id),
            "获取预约场次",
        )
        return {"reservation_options": extract_reservation_options(result.get("body") or {})}

    def list_configs(self) -> dict:
        return {"configs": [self._config_output(item) for item in self.task_configs.list_configs()]}

    @staticmethod
    def _config_output(item: dict) -> dict:
        # 旧版/手工配置可能含有本不应固化的敏感字段，接口一律脱敏。
        return {
            "id": os.path.basename(item["path"]),
            "name": item.get("name") or "未命名任务",
            "created_at": item.get("created_at") or "",
            "updated_at": item.get("updated_at") or "",
            "params": _safe_params(item.get("params")),
        }

    def _config_path(self, config_id: str) -> str:
        config_id = _string(config_id, "配置 ID", limit=150)
        if config_id != os.path.basename(config_id) or not config_id.lower().endswith(".json"):
            raise APIError("配置 ID 无效")
        path = os.path.abspath(os.path.join(self.task_configs.directory, config_id))
        root = os.path.abspath(self.task_configs.directory) + os.sep
        if not path.startswith(root):
            raise APIError("配置 ID 无效")
        return path

    def get_config(self, config_id: str) -> dict:
        path = self._config_path(config_id)
        try:
            item = self.task_configs.load(path)
        except FileNotFoundError:
            raise APIError("任务配置不存在", status=404, code="not_found")
        except (OSError, ValueError) as exc:
            raise APIError(f"读取任务配置失败: {exc}")
        item["path"] = path
        return item

    _CONFIG_PARAM_KEYS = {
        "goods_id", "sku_id", "num", "store_id", "venue_id",
        "reservation_date", "reservation_quantum_id", "goods_name", "sku_name",
        "goods_type", "_ticket_reg_type", "answer_mode", "materials_path",
        "answer_retries", "refresh_delay_ms", "order_delay_ms", "max_retries",
        "target_ts", "pay_type", "no_proxy", "open_pay_page", "notify_mode",
        "notify_audio", "notify_tts", "store_choice_id",
    }

    def save_config(self, body: dict) -> dict:
        name = _string(body.get("name"), "配置名称", limit=80)
        raw_params = body.get("params")
        if not isinstance(raw_params, dict):
            raise APIError("params 必须是对象")
        params = {key: value for key, value in raw_params.items() if key in self._CONFIG_PARAM_KEYS}
        params["goods_id"] = _goods_id(params.get("goods_id"))
        params["sku_id"] = _integer(params.get("sku_id"), "sku_id", minimum=1)
        params["num"] = _integer(params.get("num") or 1, "购买数量", minimum=1, maximum=99)
        for key in ("store_id", "venue_id", "reservation_quantum_id"):
            params[key] = _integer(params.get(key) or 0, key, minimum=0)
        for key in ("refresh_delay_ms", "order_delay_ms"):
            params[key] = _integer(params.get(key) if params.get(key) is not None else 500,
                                   key, minimum=0, maximum=600000)
        for key in ("max_retries", "answer_retries"):
            default = 0 if key == "max_retries" else 3
            params[key] = _integer(params.get(key) if params.get(key) is not None else default,
                                   key, minimum=0, maximum=1000000)
        params["target_ts"] = _number(params.get("target_ts") or 0, "开抢时间", minimum=0)
        params["goods_name"] = _string(params.get("goods_name"), "商品名称", required=False, limit=300)
        params["sku_name"] = _string(params.get("sku_name"), "票档名称", required=False, limit=300)
        params["reservation_date"] = _string(params.get("reservation_date"), "预约日期",
                                               required=False, limit=30)
        goods_type = params.get("goods_type") or GOODS_TYPE_COMMON
        if goods_type not in (GOODS_TYPE_COMMON, GOODS_TYPE_TICKET, GOODS_TYPE_VOUCHER,
                              GOODS_TYPE_WRITE_OFF):
            raise APIError("商品类型无效")
        params["goods_type"] = goods_type
        answer_mode = params.get("answer_mode") or MODE_NONE
        if answer_mode not in (MODE_NONE, "pre_sale", "post_auto"):
            raise APIError("答题方式无效")
        params["answer_mode"] = answer_mode
        if answer_mode != MODE_NONE:
            materials_path = _string(params.get("materials_path"), "答题材料路径", limit=2000)
            if not os.path.isfile(materials_path):
                raise APIError("答题材料文件不存在")
            params["materials_path"] = os.path.abspath(materials_path)
        else:
            params.pop("materials_path", None)
            params.pop("answer_retries", None)
        pay_type = str(params.get("pay_type") or "2")
        if pay_type not in ("1", "2"):
            raise APIError("支付方式无效")
        params["pay_type"] = pay_type
        notify_mode = params.get("notify_mode") or MODE_BEEP
        if notify_mode not in MODE_NAMES:
            raise APIError("提醒方式无效")
        params["notify_mode"] = notify_mode
        if notify_mode == MODE_AUDIO:
            audio = _string(params.get("notify_audio"), "音频文件路径", limit=2000)
            if not os.path.isfile(audio):
                raise APIError("音频文件不存在")
            params["notify_audio"] = os.path.abspath(audio)
        elif notify_mode == MODE_TTS:
            params["notify_tts"] = _string(params.get("notify_tts") or "抢到了，请尽快支付",
                                            "TTS 文本", limit=500)
        params["no_proxy"] = bool(params.get("no_proxy", True))
        params["open_pay_page"] = bool(params.get("open_pay_page", True))
        if "_ticket_reg_type" in params:
            params["_ticket_reg_type"] = _integer(params["_ticket_reg_type"], "实名类型",
                                                    minimum=1, maximum=2)

        config_id = body.get("id")
        if config_id:
            path = self._config_path(config_id)
            if not os.path.exists(path):
                raise APIError("原任务配置不存在", status=404, code="not_found")
        else:
            path = os.path.join(self.task_configs.directory, _safe_name(name) + ".json")
            if os.path.exists(path) and not body.get("overwrite"):
                raise APIError("同名配置已存在，请确认覆盖", status=409, code="already_exists")
        try:
            saved = self.task_configs.save(name, params, path=path)
        except OSError as exc:
            raise APIError(f"保存任务配置失败: {exc}", status=500, code="storage_error")
        item = self.task_configs.load(saved)
        item["path"] = saved
        return {"message": "任务配置已保存", "config": self._config_output(item)}

    def delete_config(self, body: dict) -> dict:
        path = self._config_path(body.get("id"))
        if not self.task_configs.remove(path):
            raise APIError("配置不存在或不在任务配置目录内", status=404, code="not_found")
        return {"message": "任务配置已删除"}

    # ---------- 启动与监控任务 ----------

    def prepare_task(self, body: dict) -> dict:
        item = self.get_config(body.get("config_id"))
        account = self._account(body.get("phone"), require_login=True)
        return self._prepare_account(item, account)

    def _prepare_account(self, item: dict, account) -> dict:
        params = item["params"]
        goods_id = _integer(params.get("goods_id"), "goods_id", minimum=1)
        result = _parsed(account.get_client().get_goods_detail(goods_id), "获取账号商品信息")
        payload = result.get("body") or {}
        info = extract_goods_info(payload)
        goods_type = classify_goods(payload)
        client = account.get_client()
        needs_address = goods_type == GOODS_TYPE_COMMON
        addresses = []
        if needs_address:
            address_result = _parsed(client.get_address_list(), "获取收货地址")
            address_body = address_result.get("body") or {}
            addresses = address_body.get("userAddressListRes") or address_body.get("address_list") or []
            if not isinstance(addresses, list):
                addresses = []
        reg_type = info.get("ticket_reg_type")
        needs_buyers = reg_type in (1, 2)
        buyers = []
        buyer_limit = 0
        buyer_required_count = 0
        if needs_buyers:
            buyer_result = _parsed(client.get_buyer_list(goods_id), "获取实名购买人")
            buyer_body = buyer_result.get("body") or {}
            buyers = buyer_body.get("buyer_list") or []
            buyer_limit = _integer(buyer_body.get("buyer_limit") or 0, "限购数", minimum=0)
            buyer_required_count = 1 if reg_type == 1 else int(params.get("num") or 1)
        return {
            "phone": account.phone,
            "goods_type": goods_type,
            "info": info,
            "needs_address": needs_address,
            "addresses": addresses,
            "needs_write_off": not needs_address,
            "default_write_off_phone": account.phone,
            "needs_buyers": needs_buyers,
            "ticket_reg_type": reg_type,
            "buyers": buyers,
            "buyer_limit": buyer_limit,
            "buyer_required_count": buyer_required_count,
        }

    def start_tasks(self, body: dict) -> dict:
        if self.runtime is not None:
            self.runtime.ensure_accepting()
        item = self.get_config(body.get("config_id"))
        entries = body.get("accounts")
        if not isinstance(entries, list) or not entries:
            raise APIError("请至少选择一个账号")
        if len(entries) > 50:
            raise APIError("单次最多启动 50 个账号")
        allow_duplicates = bool(body.get("allow_duplicates"))
        results = []
        for entry in entries:
            if not isinstance(entry, dict):
                results.append({"phone": "", "ok": False, "message": "账号参数无效"})
                continue
            phone = str(entry.get("phone") or "")
            try:
                account = self._account(phone, require_login=True)
                duplicate = self.tasks.find_active(
                    account.phone, item["params"].get("goods_id"), item["params"].get("sku_id"))
                if duplicate and not allow_duplicates:
                    raise APIError(f"已有相同任务 #{duplicate} 正在运行", code="duplicate_task")
                prepared = self._prepare_account(item, account)
                params = self._runtime_params(item, prepared, entry)
                label = item["name"] if len(entries) == 1 else f"{item['name']} / {account.phone}"
                if self.runtime is not None:
                    self.runtime.ensure_accepting()
                record = self.tasks.add(account, params, label=label,
                                        allow_duplicates=allow_duplicates)
                results.append({"phone": account.phone, "ok": True, "task_id": record.id,
                                "message": f"任务 #{record.id} 已启动"})
            except APIError as exc:
                results.append({"phone": phone, "ok": False, "message": exc.message})
            except Exception as exc:
                results.append({"phone": phone, "ok": False, "message": f"启动失败: {exc}"})
        return {"results": results,
                "started": sum(1 for result in results if result.get("ok"))}

    @staticmethod
    def _runtime_params(item: dict, prepared: dict, entry: dict) -> dict:
        params = dict(item["params"])
        for key in ({"serverchan_enabled", "address_id", "buyer_ids", "write_off_phone",
                     "store_choice_id"} | SENSITIVE_PARAM_KEYS):
            params.pop(key, None)
        if prepared["needs_address"]:
            address_id = entry.get("address_id")
            if address_id in (None, ""):
                raise APIError("请选择收货地址")
            known = {str(address.get("id")) for address in prepared["addresses"]}
            if str(address_id) not in known:
                raise APIError("收货地址已变化，请重新准备")
            params["address_id"] = _integer(address_id, "地址 ID", minimum=1)
        else:
            params["write_off_phone"] = _string(
                entry.get("write_off_phone") or prepared["default_write_off_phone"],
                "核销手机号", limit=30)
        if prepared["needs_buyers"]:
            buyer_ids = entry.get("buyer_ids")
            if not isinstance(buyer_ids, list):
                raise APIError("请选择实名购买人")
            buyer_ids = [str(value) for value in buyer_ids]
            required = prepared["buyer_required_count"]
            if len(buyer_ids) != required or len(set(buyer_ids)) != required:
                raise APIError(f"需选择 {required} 个不同的实名购买人")
            known = {str(buyer.get("buyer_id")) for buyer in prepared["buyers"]}
            if any(value not in known for value in buyer_ids):
                raise APIError("实名购买人已变化，请重新准备")
            if prepared["buyer_limit"] and len(buyer_ids) > prepared["buyer_limit"]:
                raise APIError(f"超过限购 {prepared['buyer_limit']} 个购买人")
            params["buyer_ids"] = ",".join(buyer_ids)
            params["_ticket_reg_type"] = prepared["ticket_reg_type"]
        else:
            params.pop("_ticket_reg_type", None)
        return params

    def list_tasks(self) -> dict:
        return {"tasks": self.tasks.list_records(), "active": self.tasks.active_count()}

    def task_detail(self, task_id) -> dict:
        task_id = _integer(task_id, "任务 ID", minimum=1)
        detail = self.tasks.detail(task_id)
        if detail is None:
            raise APIError("任务不存在", status=404, code="not_found")
        detail["params"] = _safe_params(detail.get("params"))
        return {"task": detail}

    def stop_task(self, body: dict) -> dict:
        task_id = _integer(body.get("task_id"), "任务 ID", minimum=1)
        if not self.tasks.stop(task_id):
            raise APIError("任务不存在或已结束", status=404, code="not_found")
        return {"message": f"任务 #{task_id} 已发送停止信号"}

    def stop_all_tasks(self) -> dict:
        count = self.tasks.stop_all()
        return {"message": f"已向 {count} 个运行中的任务发送停止信号", "stopped": count}

    def clear_finished_tasks(self) -> dict:
        removed = self.tasks.clear_finished()
        return {"message": f"已清除 {removed} 个已结束任务", "removed": removed}

    # ---------- 工具与设置 ----------

    def fetch_questions(self, body: dict) -> dict:
        account = self._account(body.get("phone"), require_login=True)
        goods_id = _goods_id(body.get("goods_id"))
        result = _parsed(account.get_client().get_answer_list(goods_id), "拉取题目")
        questions = normalize_questions((result.get("body") or {}).get("question_list") or [])
        return {"questions": questions,
                "message": f"已拉取 {len(questions)} 道题目" if questions else "接口成功，但未返回题目"}

    _SETTING_KEYS = {
        "deepseek_api_key", "deepseek_base_url", "deepseek_model", "proxy_extract_url",
        "serverchan_sendkey", "default_refresh_delay_ms", "default_order_delay_ms",
        "default_max_retries", "default_answer_time_seconds", "default_answer_retries",
        "default_pay_type", "default_notify_mode", "ui_mode",
    }
    _SECRET_KEYS = {"deepseek_api_key", "proxy_extract_url", "serverchan_sendkey"}

    def get_settings(self) -> dict:
        self.config._load()
        values = {key: self.config.get(key) for key in self._SETTING_KEYS}
        for key in self._SECRET_KEYS:
            secret = str(values.get(key) or "")
            values[key] = ""
            values[key + "_configured"] = bool(secret)
            values[key + "_preview"] = _preview(secret)
        values["webui"] = self.webui_status()
        return {"settings": values}

    def update_settings(self, body: dict) -> dict:
        values = body.get("values") or {}
        clear = body.get("clear") or []
        if not isinstance(values, dict) or not isinstance(clear, list):
            raise APIError("设置格式无效")
        unknown = set(values) - self._SETTING_KEYS
        if unknown or any(key not in self._SECRET_KEYS for key in clear):
            raise APIError("包含不允许修改的设置项")
        self.config._load()
        updates = {}
        for key in clear:
            updates[key] = ""
        for key, value in values.items():
            if key in self._SECRET_KEYS:
                secret = _string(value, key, required=False, limit=4000)
                if not secret:
                    continue  # 留空表示保留原密钥；清除需显式加入 clear。
                if key == "serverchan_sendkey":
                    from qigumi_grabber.serverchan import parse_uid
                    if not parse_uid(secret):
                        raise APIError("Server酱³ SendKey 格式不正确")
                if key == "proxy_extract_url":
                    self._validate_http_url(secret, "代理提取链接")
                updates[key] = secret
            elif key == "deepseek_base_url":
                updates[key] = self._validate_http_url(value, "DeepSeek Base URL").rstrip("/")
            elif key == "deepseek_model":
                updates[key] = _string(value, "DeepSeek Model", limit=200)
            elif key in ("default_refresh_delay_ms", "default_order_delay_ms"):
                updates[key] = _integer(value, key, minimum=0, maximum=600000)
            elif key in ("default_max_retries", "default_answer_retries"):
                updates[key] = _integer(value, key, minimum=0, maximum=1000000)
            elif key == "default_answer_time_seconds":
                updates[key] = _number(value, key, minimum=0.001, maximum=3600)
            elif key == "default_pay_type":
                if str(value) not in ("1", "2"):
                    raise APIError("默认支付方式无效")
                updates[key] = str(value)
            elif key == "default_notify_mode":
                if str(value) not in ("0", "1", "2", "3", *MODE_NAMES):
                    raise APIError("默认提醒方式无效")
                updates[key] = str(value)
            elif key == "ui_mode":
                if value not in ("auto", "gui", "headless"):
                    raise APIError("启动界面模式无效")
                updates[key] = value
        if updates:
            self.config.update(updates)
        if "ui_mode" in updates:
            mode, reason = app_mode.resolve_mode(None, updates["ui_mode"])
            if mode == app_mode.MODE_GUI and not app_mode.can_launch_terminal():
                mode = app_mode.MODE_HEADLESS
                reason += "（无图形终端，自动降级）"
            app_mode.set_mode(mode, reason)
        result = self.get_settings()
        result["message"] = "设置已保存"
        return result

    @staticmethod
    def _validate_http_url(value, label: str) -> str:
        value = _string(value, label, limit=4000)
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise APIError(f"{label}必须是有效的 http(s) URL")
        return value

    def test_proxy(self) -> dict:
        from qigumi_grabber.proxy import ProxyManager
        self.config._load()
        manager = ProxyManager(self.config)
        if not manager.is_configured():
            raise APIError("未配置代理提取链接")
        extracted = manager.extract()
        if not extracted.get("ok"):
            raise APIError(extracted.get("msg") or "代理提取失败", status=502)
        proxy = extracted["proxy"]
        tested = manager.test_many(proxy, attempts=10)
        safe_proxy = {key: proxy.get(key) for key in ("ip", "port", "city", "remain")}
        return {**tested, "proxy": safe_proxy}

    def test_serverchan(self) -> dict:
        from qigumi_grabber.serverchan import send
        self.config._load()
        sendkey = str(self.config.get("serverchan_sendkey", "") or "").strip()
        if not sendkey:
            raise APIError("未配置全局 Server酱³ SendKey")
        return send(sendkey, "奇谷米抢票器测试", "这是一条来自奇谷米抢票器 WebUI 的测试通知。")

    def test_notify(self, body: dict) -> dict:
        from qigumi_grabber.notify import Notifier
        mode = body.get("mode") or MODE_BEEP
        if mode not in (MODE_BEEP, MODE_AUDIO, MODE_TTS):
            raise APIError("测试通知仅支持 beep、audio 或 tts")
        audio_file = ""
        text = ""
        if mode == MODE_AUDIO:
            audio_file = _string(body.get("audio_file"), "音频文件路径", limit=2000)
            if not os.path.isfile(audio_file):
                raise APIError("音频文件不存在")
        elif mode == MODE_TTS:
            text = _string(body.get("text") or "抢到了，请尽快支付", "TTS 文本", limit=500)
        duration = _number(body.get("duration") or 10, "播放时长", minimum=1, maximum=60)
        self.stop_notify()
        notifier = Notifier(mode=mode, audio_file=audio_file, text=text)
        with self._notify_lock:
            self._notifier = notifier
            notifier.start()
            timer = threading.Timer(duration, self.stop_notify)
            timer.daemon = True
            self._notify_timer = timer
            timer.start()
        return {"message": f"通知测试已开始，将在 {duration:g} 秒后自动停止"}

    def stop_notify(self) -> dict:
        with self._notify_lock:
            notifier, timer = self._notifier, self._notify_timer
            self._notifier = self._notify_timer = None
        if timer is not None:
            timer.cancel()
        if notifier is not None:
            notifier.stop()
        return {"message": "通知测试已停止"}

    def webui_status(self) -> dict:
        if self.runtime is not None:
            return self.runtime.status()
        return {"enabled": False, "running": False, "host": "", "port": 0,
                "url": "", "password_configured": False, "last_error": ""}
