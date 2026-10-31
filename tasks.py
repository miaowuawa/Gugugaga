# -*- coding: utf-8 -*-
"""无图形界面模式下的多任务管理。

每个任务在独立的后台线程里运行 ``GrabTask``，共用当前这一个终端输出进度
和结果；不启动 ``x-terminal-emulator`` / ``osascript`` / 新控制台窗口，
因此只通过 SSH 登录的 Linux 服务器也能同时跑任意多个账号。

任务面板（``ui.menu_tasks``）只读取 ``TaskManager`` 的快照，任务的进度、
支付链接和 Server酱³ 通知都在后台完成。
"""
import threading
import time

from . import app_mode, report
from .grabber import GrabTask

TERMINAL_STATUSES = {"success", "failed", "stopped", "error"}
ALARM_SECONDS = 15


class DuplicateTaskError(Exception):
    """在同一检查/启动锁内发现重复任务。"""

    def __init__(self, task_id: int):
        super().__init__(f"已有相同任务 #{task_id} 正在运行")
        self.task_id = task_id


class TaskRecord:
    def __init__(self, task_id: int, account, params: dict, label: str = ""):
        self.id = task_id
        self.account = account
        self.params = dict(params or {})
        self.label = label or self._default_label()
        self.task = GrabTask(account, self.params)
        self.started_at = time.time()
        self.finished_at = None
        self.finished = False
        self.finalizing = False
        self.result = None
        self.last_status = "pending"
        self.last_snapshot = self.task.snapshot()

    def _default_label(self) -> str:
        goods = self.params.get("goods_name") or self.params.get("goods_id") or "商品"
        sku = self.params.get("sku_name") or self.params.get("sku_id") or ""
        return f"{goods}/{sku}" if sku else str(goods)

    @property
    def phone(self) -> str:
        return getattr(self.account, "phone", "") or ""

    def info(self) -> dict:
        snap = self.last_snapshot or {}
        msg = snap.get("msg") or ""
        return {
            "id": self.id,
            "label": self.label,
            "phone": self.phone,
            "goods": str(self.params.get("goods_name") or self.params.get("goods_id") or ""),
            "sku": str(self.params.get("sku_name") or self.params.get("sku_id") or ""),
            "num": self.params.get("num") or 1,
            "status": snap.get("status") or "pending",
            "msg": msg,
            "msg_line": (msg.splitlines() or [""])[0],
            "attempts": snap.get("attempts") or 0,
            "started_at": time.strftime("%H:%M:%S", time.localtime(self.started_at)),
            "finished": self.finished,
            "finished_at": (time.strftime("%H:%M:%S", time.localtime(self.finished_at))
                            if self.finished_at else ""),
            "order_code": snap.get("order_code") or "",
            "pay_url": (self.result or {}).get("pay_url", ""),
            "success": snap.get("status") == "success",
            "target_ts": self.params.get("target_ts") or 0,
        }


class TaskManager:
    """进程内多任务注册表 + 后台收尾线程。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._print_lock = threading.Lock()
        self._records = []
        self._next_id = 1
        self._supervisor = None
        self._alarm_threads = []

    # ---------- 任务生命周期 ----------

    def add(self, account, params: dict, label: str = "",
            allow_duplicates: bool = True) -> TaskRecord:
        with self._lock:
            # 查重和启动必须在同一把锁内，避免两个 Web 请求同时绕过查重。
            if not allow_duplicates:
                duplicate = self._find_active_locked(
                    account.phone, params.get("goods_id"), params.get("sku_id"))
                if duplicate:
                    raise DuplicateTaskError(duplicate)
            record = TaskRecord(self._next_id, account, params, label)
            self._next_id += 1
            self._records.append(record)
            record.task.start()
            self._ensure_supervisor()
        self._print(f"[任务 #{record.id}] 已在后台启动：{record.phone} "
                    f"{record.label}（可继续启动其他任务）")
        return record

    def stop(self, task_id: int) -> bool:
        record = self.get(task_id)
        if record is None or record.finished:
            return False
        record.task.stop()
        self._print(f"[任务 #{task_id}] 已发送停止信号")
        return True

    def stop_all(self) -> int:
        count = 0
        with self._lock:
            records = list(self._records)
        for record in records:
            if not record.finished:
                record.task.stop()
                count += 1
        if count:
            self._print(f"已向 {count} 个运行中的任务发送停止信号")
        return count

    def shutdown(self, timeout: float = 10.0) -> bool:
        """停止全部任务并等待收尾（支付链接转换/Server酱³）完成。"""
        self.stop_all()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.active_count() == 0:
                return True
            time.sleep(0.1)
        return False

    def clear_finished(self) -> int:
        with self._lock:
            before = len(self._records)
            # 终态任务可能仍在生成支付链接/发送通知，收尾完成前不能清除。
            self._records = [r for r in self._records if not r.finished or r.finalizing]
            return before - len(self._records)

    # ---------- 查询 ----------

    def get(self, task_id: int):
        with self._lock:
            for record in self._records:
                if record.id == task_id:
                    return record
        return None

    def list_records(self) -> list:
        with self._lock:
            records = list(self._records)
        for record in records:
            if not record.finished:
                record.last_snapshot = record.task.snapshot()
        return [record.info() for record in records]

    def detail(self, task_id: int):
        record = self.get(task_id)
        if record is None:
            return None
        record.last_snapshot = record.task.snapshot()
        info = record.info()
        info["logs"] = list((record.last_snapshot or {}).get("logs") or [])[-12:]
        info["result_lines"] = (record.result or {}).get("lines", [])
        info["params"] = dict(record.params)
        return info

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for record in self._records
                       if not record.finished or record.finalizing)

    def has_active(self) -> bool:
        return self.active_count() > 0

    def find_active(self, phone: str, goods_id, sku_id):
        with self._lock:
            return self._find_active_locked(phone, goods_id, sku_id)

    def _find_active_locked(self, phone: str, goods_id, sku_id):
        # 调用方需持有 self._lock。
        for record in self._records:
            if record.finished:
                continue
            if (record.phone == str(phone)
                    and str(record.params.get("goods_id")) == str(goods_id)
                    and str(record.params.get("sku_id")) == str(sku_id)):
                return record.id
        return None

    def wait_all(self, timeout: float = None) -> bool:
        """测试/脚本用：等待全部任务结束。返回是否全部结束。"""
        deadline = time.time() + timeout if timeout is not None else None
        while True:
            if not self.has_active():
                return True
            if deadline is not None and time.time() >= deadline:
                return False
            time.sleep(0.2)

    # ---------- 后台收尾 ----------

    def _ensure_supervisor(self):
        # 调用方需持有 self._lock。
        if self._supervisor is not None and self._supervisor.is_alive():
            return
        self._supervisor = threading.Thread(
            target=self._supervise, name="qigumi-task-supervisor", daemon=True)
        self._supervisor.start()

    def _supervise(self):
        while True:
            with self._lock:
                records = list(self._records)
                active = False
                to_finalize = []
                for record in records:
                    if record.finished:
                        continue
                    record.last_snapshot = record.task.snapshot()
                    status = record.last_snapshot.get("status")
                    # 仅打印阶段变化（等待 -> 答题 -> 抢票），不刷屏输出
                    # “距开抢 N 秒”这类高频消息；最终结果由收尾线程打印。
                    if status != record.last_status:
                        record.last_status = status
                        if status not in TERMINAL_STATUSES and status != "pending":
                            msg = (record.last_snapshot.get("msg") or "").splitlines()
                            label = msg[0] if msg else ""
                            self._print(f"[任务 #{record.id}] {status}: {label}")
                    if status in TERMINAL_STATUSES:
                        # 在释放锁之前就标记收尾中，避免 clear_finished 抢走
                        # 尚未生成支付链接/通知结果的记录。
                        record.finalizing = True
                        record.finished = True
                        record.finished_at = time.time()
                        to_finalize.append(record)
                    else:
                        active = True
                if not active and not to_finalize:
                    self._supervisor = None
                    return
            # 收尾可能包含网络请求（支付宝链接转换、Server酱³），放到独立
            # 线程里，避免阻塞其他任务的完成检测。
            for record in to_finalize:
                threading.Thread(target=self._finalize_record,
                                 args=(record,), daemon=True).start()
            time.sleep(0.5)

    def _finalize_record(self, record: TaskRecord):
        try:
            snap = record.last_snapshot or record.task.snapshot()
            try:
                result = report.build_result(record.account, record.params, snap)
            except Exception as e:  # 结果整理失败也不能吞掉任务本身的结果
                result = {
                    "status": snap.get("status"),
                    "success": snap.get("status") == "success",
                    "pay_url": "",
                    "lines": [f"最终状态: {snap.get('status')}",
                              f"消息: {snap.get('msg') or ''}",
                              f"[结果整理异常: {e}]"],
                }
            record.result = result

            header = (f"\n{'=' * 60}\n[任务 #{record.id} 完成] {record.phone} "
                      f"{record.label}\n{'=' * 60}")
            lines = [header, *result.get("lines", [])]
            try:
                extra = report.deliver_result(result, record.params)
            except Exception as e:
                extra = [f"[结果投递异常: {e}]"]
            lines.extend(extra)

            if result.get("success"):
                self._start_alarm(record)
            else:
                # 失败任务也响铃/提示一次，SSH 下至少能通过终端 bell 感知。
                app_mode.terminal_bell(count=2)
            self._print_lines(lines)
        finally:
            with self._lock:
                record.finalizing = False

    def _start_alarm(self, record: TaskRecord):
        mode = record.params.get("notify_mode", "none")
        if mode in (None, "", "none"):
            return
        # SSH/无图形界面下至少让终端响铃；有音频设备时 Notifier 会继续播放。
        app_mode.terminal_bell(count=3)
        try:
            from .notify import Notifier
            notifier = Notifier(
                mode=mode,
                audio_file=record.params.get("notify_audio", ""),
                text=record.params.get("notify_tts", "抢到了，请尽快支付"),
            )
            notifier.start()
            timer = threading.Timer(ALARM_SECONDS, notifier.stop)
            timer.daemon = True
            timer.start()
            with self._lock:
                self._alarm_threads = [t for t in self._alarm_threads if t.is_alive()]
                self._alarm_threads.append(timer)
        except Exception:
            pass

    # ---------- 输出 ----------

    def _print(self, message: str):
        with self._print_lock:
            try:
                print(message, flush=True)
            except Exception:
                pass

    def _print_lines(self, lines):
        with self._print_lock:
            try:
                for line in lines:
                    print(line, flush=True)
            except Exception:
                pass


# 全进程唯一的多任务管理器。
TASKS = TaskManager()
