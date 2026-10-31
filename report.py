# -*- coding: utf-8 -*-
"""抢票结果整理与投递：成功文案、支付链接、失败诊断、Server酱³ 通知。

``grab_window``（图形界面模式的独立终端窗口）和 ``tasks``（无图形界面
模式的后台多任务）共用这里的逻辑，保证两种启动方式输出一致。
"""
from . import app_mode


def format_pay_info(pay_info) -> str:
    if not pay_info:
        return "支付状态未知，请在订单页确认"
    payment = pay_info.get("payment")
    if pay_info.get("payment_required") is False:
        return f"金额 {payment if payment is not None else '0'}，无需支付"
    if pay_info.get("app_only"):
        return "支付宝本次只支持 App 内支付，请到奇谷米 App 待付款中支付"
    if pay_info.get("pay_url"):
        return "支付链接已生成"
    if pay_info.get("alipay"):
        return "支付宝支付参数已生成"
    if pay_info.get("wechat"):
        return "微信支付参数已生成"
    if pay_info.get("pay_error"):
        return f"需要支付，但支付信息生成失败: {pay_info['pay_error']}"
    return "需要支付，请在奇谷米订单页继续支付"


def _resolve_pay_url(pay_info: dict):
    """返回 ``(pay_url, error, app_only)``；必要时把 alipay_sdk 转成 H5 链接。

    ``app_only`` 表示支付宝明确只给回了 App 内支付指令，浏览器无法付款；
    这种情况不应该再把它当成转换失败，也不能给出误导性的“备用链接”。
    """
    pay_url = pay_info.get("pay_url") or ""
    if pay_url:
        return pay_url, "", False
    if pay_info.get("alipay"):
        try:
            from .alipay import AlipayAppOnlyError, convert_alipay_to_h5
            return convert_alipay_to_h5(pay_info["alipay"]), "", False
        except AlipayAppOnlyError:
            return "", "", True
        except Exception as e:
            return "", str(e), False
    return "", "", False


def _diagnostics(snap: dict) -> list:
    out = []
    for log in snap.get("logs", []) or []:
        if log.get("stage") == "answerDiagnosis" and log.get("body"):
            out.append(log["body"])
    return out


def build_result(account, params: dict, snap: dict) -> dict:
    """整理任务最终结果。

    返回字段：
      status/success/phone/nickname/order_code/pay_url/pay_link_error/app_only/
      payment_required/pay_info/lines/serverchan

    ``lines`` 是可直接打印给用户的完整结果；``serverchan`` 是推送内容
    （仅抢票成功时存在）。
    """
    params = params or {}
    snap = snap or {}
    status = snap.get("status") or ""
    success = status == "success"
    phone = getattr(account, "phone", "") or params.get("phone") or ""
    nickname = (getattr(account, "data", {}) or {}).get("nickname") or phone
    date = params.get("reservation_date") or ""
    sku_name = params.get("sku_name") or ""
    num = params.get("num") or 1
    order_code = snap.get("order_code") or ""
    pay_info = snap.get("pay_info") or {}
    # 无法判断金额时按“需要支付”处理，避免把付费订单误报为免费。
    payment_required = pay_info.get("payment_required") is not False

    lines = []
    pay_url, pay_link_error, app_only = ("", "", False)
    if pay_info:
        pay_url, pay_link_error, app_only = _resolve_pay_url(pay_info)
        if app_only:
            # 供 format_pay_info / 界面展示使用，避免再写成“支付参数已生成”。
            pay_info = dict(pay_info, app_only=True)

    if success:
        date_part = f"{date}的" if date else ""
        if not payment_required:
            lines.append(f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张，"
                         "金额为 0，无需支付。")
        elif pay_url:
            lines.append(f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张，"
                         f"请及时支付：{pay_url}")
        elif app_only:
            lines.append(f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张，"
                         "需要支付；支付宝本次只支持 App 内支付，网页端无法生成支付链接。"
                         "请立即打开奇谷米 App → 我的订单 → 待付款 完成支付"
                         "（支付宝 App 的“账单/待付款”里也能找到该笔订单）。")
        else:
            detail = pay_link_error or pay_info.get("pay_error") or "未返回支付链接"
            lines.append(f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张，"
                         f"需要支付；请到奇谷米订单页继续支付（{detail}）。")
    else:
        lines.append(f"最终状态: {status}")
        lines.append(f"消息: {snap.get('msg') or ''}")
        diagnoses = _diagnostics(snap)
        if diagnoses:
            # 即使重试结束得很快，也保留最后一次答题失败诊断。
            lines.append(diagnoses[-1])
        if pay_info:
            if pay_url:
                lines.append(f"支付宝 H5 支付链接: {pay_url}")
            elif app_only:
                lines.append("支付宝只支持 App 内支付，网页端无法生成支付链接；"
                             "请在奇谷米 App → 我的订单 → 待付款 中支付")
            elif pay_link_error:
                lines.append(f"[alipay_sdk 转换失败: {pay_link_error}]")
            elif pay_info.get("wechat"):
                lines.append("微信支付参数: " + str(pay_info.get("wechat"))[:300])

    if order_code:
        lines.append(f"订单号: {order_code}")
    if pay_info:
        lines.append(f"支付: {format_pay_info(pay_info)}")

    serverchan = None
    if success:
        date_part = f"{date}的" if date else ""
        title = f"抢到啦！{sku_name or '商品'}*{num}张"
        if not payment_required:
            desp = (f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张\n\n"
                    f"订单号: {order_code}\n\n"
                    "（金额为0，无需支付）")
        elif pay_url:
            desp = (f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张\n\n"
                    f"订单号: {order_code}\n\n"
                    f"### [点击支付]({pay_url})\n\n"
                    f"支付链接: {pay_url}")
        elif app_only:
            desp = (f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张\n\n"
                    f"订单号: {order_code}\n\n"
                    "需要支付；支付宝只支持 App 内支付，请打开奇谷米 App → 我的订单 → "
                    "待付款 完成支付。")
        else:
            desp = (f"手机号{phone}用户{nickname}已抢到{date_part}{sku_name}*{num}张\n\n"
                    f"订单号: {order_code}\n\n"
                    "需要支付，但暂未生成支付链接；请到奇谷米订单页继续支付。")
        serverchan = {
            "title": title,
            "desp": desp,
            "short": f"订单号 {order_code}",
        }

    return {
        "status": status,
        "success": success,
        "phone": phone,
        "nickname": nickname,
        "order_code": order_code,
        "pay_url": pay_url,
        "pay_link_error": pay_link_error,
        "app_only": app_only,
        "payment_required": payment_required,
        "pay_info": pay_info,
        "lines": lines,
        "serverchan": serverchan,
    }


def deliver_result(result: dict, params: dict = None, open_browser: bool = True) -> list:
    """执行结果投递：打开支付页（仅图形环境）并发送 Server酱³。

    返回需要追加打印的行。无图形界面时不会尝试打开浏览器，只在返回文本
    中提示用户手动复制支付链接。
    """
    params = params or {}
    out = []
    if not result.get("success"):
        return out

    pay_url = result.get("pay_url") or ""
    if pay_url and open_browser and params.get("open_pay_page", True):
        if app_mode.is_headless() or not app_mode.can_open_browser():
            out.append("[无图形界面环境] 请手动复制上方支付链接到浏览器或手机完成支付")
        else:
            opened, message = app_mode.open_url(pay_url)
            out.append(f"[{message}]" if opened else f"[打开浏览器失败: {message}]")

    if result.get("serverchan"):
        try:
            from .config import Config
            sendkey = Config().get("serverchan_sendkey", "").strip()
            if sendkey:
                from .serverchan import send
                payload = result["serverchan"]
                r = send(sendkey, payload["title"], desp=payload["desp"],
                         short=payload.get("short", ""))
                if r.get("ok"):
                    out.append("[Server酱³] 手机通知已发送"
                               + ("（含支付链接）" if pay_url else ""))
                else:
                    out.append(f"[Server酱³] 发送失败: {r.get('msg', '')}")
        except Exception as e:
            out.append(f"[Server酱³] 发送异常: {e}")
    return out
