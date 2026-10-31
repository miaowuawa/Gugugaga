# -*- coding: utf-8 -*-
"""仅依赖 Python 标准库的 WebUI HTTP 服务。"""
import hmac
import ipaddress
import json
import socket
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

from qigumi_grabber import __version__
from qigumi_grabber.config import Config
from qigumi_grabber.task_config import TaskConfigManager
from qigumi_grabber.tasks import TASKS

from .auth import LoginLimiter, SessionStore, hash_password, verify_password
from .service import APIError, WebService, _integer, _string

MAX_BODY_BYTES = 1024 * 1024
SESSION_COOKIE = "qigumi_webui_session"


def validate_listen_host(value) -> str:
    host = _string(value, "监听地址", limit=255)
    if host.lower() == "localhost":
        return "localhost"
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise APIError("监听地址必须是 IP 地址或 localhost（例如 127.0.0.1、0.0.0.0、::）")
    return host


def _display_url(host: str, port: int) -> str:
    display = host
    if host in ("0.0.0.0", "::", ""):
        display = "::1" if ":" in host else "127.0.0.1"
    if ":" in display and not display.startswith("["):
        display = f"[{display}]"
    return f"http://{display}:{port}"


class WebHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    max_connections = 32

    def __init__(self, address, handler, manager):
        if ":" in str(address[0]):
            self.address_family = socket.AF_INET6
        self.manager = manager
        self._connection_slots = threading.BoundedSemaphore(self.max_connections)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._connection_slots.acquire(blocking=False):
            try:
                body = b'{"ok":false,"error":{"code":"busy","message":"WebUI \xe5\xbf\x99\xe7\xa2\x8c\xef\xbc\x8c\xe8\xaf\xb7\xe7\xa8\x8d\xe5\x90\x8e\xe9\x87\x8d\xe8\xaf\x95"}}'
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._connection_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connection_slots.release()


class WebUIManager:
    """Web 服务生命周期；同实例被 HTTP 请求和 TUI 共同使用。"""

    def __init__(self, accounts, config: Config = None, task_configs=None, tasks=None):
        self.accounts = accounts
        self.config = config or Config()
        self.task_configs = task_configs or TaskConfigManager()
        self.tasks = tasks or TASKS
        self.sessions = SessionStore()
        self.limiter = LoginLimiter()
        self.service = WebService(
            accounts, self.config, self.task_configs, self.tasks, runtime=self)
        self._lock = threading.RLock()
        self._request_condition = threading.Condition()
        self._active_requests = 0
        self._stopping = False
        self._server = None
        self._thread = None
        self._last_error = ""

    def status(self) -> dict:
        self.config._load()
        host = str(self.config.get("webui_host", "127.0.0.1") or "127.0.0.1")
        try:
            configured_port = int(self.config.get("webui_port", 8765))
        except (TypeError, ValueError):
            configured_port = 8765
        with self._lock:
            running = self._server is not None and self._thread is not None and self._thread.is_alive()
            port = self._server.server_address[1] if running else configured_port
            bound_host = str(self._server.server_address[0]) if running else host
        return {
            "enabled": bool(self.config.get("webui_enabled", False)),
            "running": running,
            "accepting": running and not self._stopping,
            "stopping": self._stopping,
            "host": host,
            "bound_host": bound_host,
            "port": port,
            "url": _display_url(bound_host, port) if running else _display_url(host, port),
            "password_configured": bool(self.config.get("webui_password_hash", "")),
            "last_error": self._last_error,
        }

    def start(self) -> dict:
        with self._lock:
            if self._server is not None:
                return self.status()
            self.config._load()
            host = validate_listen_host(self.config.get("webui_host", "127.0.0.1"))
            port = _integer(self.config.get("webui_port", 8765), "WebUI 端口",
                            minimum=0, maximum=65535)
            password_hash = str(self.config.get("webui_password_hash", "") or "")
            if not password_hash:
                self._last_error = "请先设置 WebUI 访问密码"
                raise APIError(self._last_error)
            try:
                server = WebHTTPServer((host, port), WebRequestHandler, self)
            except OSError as exc:
                self._last_error = f"WebUI 监听失败: {exc}"
                raise APIError(self._last_error, status=500, code="listen_failed")
            self._server = server
            self._stopping = False
            self._thread = threading.Thread(
                target=server.serve_forever, name="qigumi-webui", daemon=True)
            self._thread.start()
            self.sessions.clear()
            self._last_error = ""
            return self.status()

    def ensure_accepting(self):
        with self._request_condition:
            if self._stopping:
                raise APIError("WebUI 正在停止，请稍后重试", status=503, code="stopping")

    def _enter_request(self):
        with self._request_condition:
            if self._stopping:
                raise APIError("WebUI 正在停止", status=503, code="stopping")
            self._active_requests += 1

    def _exit_request(self):
        with self._request_condition:
            self._active_requests = max(0, self._active_requests - 1)
            self._request_condition.notify_all()

    def stop(self, timeout: float = 8.0, from_handler: bool = False) -> dict:
        with self._lock:
            self._stopping = True
            server, thread = self._server, self._thread
            self._server = self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        # 主程序退出时有界等待请求收尾；Web 设置接口自身不计入等待目标。
        deadline = time.monotonic() + max(0, timeout)
        target = 1 if from_handler else 0
        with self._request_condition:
            while self._active_requests > target:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(f"[WebUI] 仍有 {self._active_requests - target} 个请求未收尾，"
                          "后续任务启动将被拒绝。", flush=True)
                    break
                self._request_condition.wait(remaining)
        self.sessions.clear()
        return self.status()

    def apply_settings(self, body: dict) -> dict:
        self.config._load()
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise APIError("enabled 必须是布尔值")
        host = validate_listen_host(body.get("host") or self.config.get("webui_host", "127.0.0.1"))
        port = _integer(body.get("port", self.config.get("webui_port", 8765)),
                        "WebUI 端口", minimum=1, maximum=65535)
        password = str(body.get("password") or "")
        updates = {"webui_enabled": enabled, "webui_host": host, "webui_port": port}
        password_changed = False
        if password:
            try:
                updates["webui_password_hash"] = hash_password(password)
            except ValueError as exc:
                raise APIError(str(exc))
            password_changed = True
        if enabled and not (password_changed or self.config.get("webui_password_hash")):
            raise APIError("启用 WebUI 前必须设置至少 8 位的访问密码")
        was_running = self.status()["running"]
        self.config.update(updates)
        if password_changed:
            self.sessions.clear()
        if enabled:
            if was_running:
                self.stop(from_handler=True)
            self.start()
        elif was_running:
            # 关闭监听并等待其他请求；当前响应除外。
            self.stop(from_handler=True)
        result = self.status()
        result["message"] = "WebUI 设置已保存"
        result["password_changed"] = password_changed
        return result


class WebRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "QigumiWebUI"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def log_message(self, fmt, *args):
        # Web 轮询不应打断 Rich 的终端菜单。
        return

    @property
    def manager(self) -> WebUIManager:
        return self.server.manager

    def _dispatch(self, method: str):
        tracked = False
        try:
            path = urlsplit(self.path).path
            if path.startswith("/api/"):
                self.manager._enter_request()
                tracked = True
            else:
                if method not in ("GET", "HEAD"):
                    raise APIError("方法不允许", status=405, code="method_not_allowed")
                self._static(path, head=method == "HEAD")
                return
            self._check_same_origin()
            if path == "/api/session" and method == "GET":
                self._session()
                return
            if path == "/api/login" and method == "POST":
                self._login()
                return
            token, session = self._require_session()
            if path == "/api/logout" and method == "POST":
                self.manager.sessions.remove(token)
                self._json({"ok": True, "data": {"message": "已退出登录"}},
                           clear_cookie=True)
                return
            data = self._route(method, path, session)
            self._json({"ok": True, "data": data})
        except APIError as exc:
            headers = {}
            if exc.code == "rate_limited":
                headers["Retry-After"] = str(getattr(exc, "retry_after", 30))
            self._json({"ok": False, "error": {"code": exc.code, "message": exc.message}},
                       status=exc.status, extra_headers=headers)
        except (BrokenPipeError, ConnectionResetError):
            return
        except socket.timeout:
            self._json({"ok": False, "error": {"code": "request_timeout",
                                               "message": "请求读取超时"}},
                       status=408)
        except Exception as exc:
            # 详细信息只留在本机终端，避免路径/凭据随 500 响应外泄。
            print(f"[WebUI] 请求处理异常: {exc}", flush=True)
            self._json({"ok": False, "error": {"code": "internal_error",
                                               "message": "服务器内部错误，请查看本机终端"}},
                       status=500)
        finally:
            if tracked:
                self.manager._exit_request()

    def _route(self, method: str, path: str, session: dict):
        service = self.manager.service
        query = parse_qs(urlsplit(self.path).query)
        if method == "GET":
            if path == "/api/overview":
                return service.overview()
            if path == "/api/accounts":
                return service.list_accounts()
            if path == "/api/configs":
                return service.list_configs()
            if path == "/api/tasks":
                return service.list_tasks()
            if path == "/api/tasks/detail":
                return service.task_detail((query.get("id") or [""])[0])
            if path == "/api/settings":
                return service.get_settings()
            raise APIError("接口不存在", status=404, code="not_found")
        if method != "POST":
            raise APIError("方法不允许", status=405, code="method_not_allowed")
        body = self._read_json()
        routes = {
            "/api/accounts/sms/send": service.send_sms,
            "/api/accounts/sms/login": service.sms_login,
            "/api/accounts/password/login": service.password_login,
            "/api/accounts/check": service.check_accounts,
            "/api/accounts/delete": service.delete_account,
            "/api/accounts/clear": service.clear_accounts,
            "/api/buyers/list": service.list_buyers,
            "/api/buyers/save": service.save_buyer,
            "/api/buyers/delete": service.delete_buyer,
            "/api/addresses/list": service.list_addresses,
            "/api/addresses/save": service.save_address,
            "/api/addresses/delete": service.delete_address,
            "/api/goods/detail": service.goods_detail,
            "/api/goods/reservations": service.goods_reservations,
            "/api/configs/save": service.save_config,
            "/api/configs/delete": service.delete_config,
            "/api/tasks/prepare": service.prepare_task,
            "/api/tasks/start": service.start_tasks,
            "/api/tasks/stop": service.stop_task,
            "/api/tasks/clear-finished": lambda body: service.clear_finished_tasks(),
            "/api/questions/fetch": service.fetch_questions,
            "/api/settings/test-notify": service.test_notify,
            "/api/settings/test-proxy": lambda body: service.test_proxy(),
            "/api/settings/test-serverchan": lambda body: service.test_serverchan(),
            "/api/settings/stop-notify": lambda body: service.stop_notify(),
            "/api/tasks/stop-all": lambda body: service.stop_all_tasks(),
        }
        if path == "/api/settings":
            return service.update_settings(body)
        if path == "/api/webui":
            return self.manager.apply_settings(body)
        handler = routes.get(path)
        if handler is None:
            raise APIError("接口不存在", status=404, code="not_found")
        return handler(body)

    def _session(self):
        token = self._cookie_token()
        session = self.manager.sessions.get(token)
        authenticated = session is not None
        self._json({"ok": True, "data": {
            "authenticated": authenticated,
            "csrf": session["csrf"] if authenticated else "",
            "password_required": True,
            "version": __version__,
            "webui": self.manager.status(),
        }})

    def _login(self):
        client = self.client_address[0]
        retry_after = self.manager.limiter.retry_after(client)
        if retry_after:
            error = APIError(f"登录失败次数过多，请 {retry_after} 秒后重试",
                             status=429, code="rate_limited")
            error.retry_after = retry_after
            raise error
        body = self._read_json()
        password = str(body.get("password") or "")
        self.manager.config._load()
        encoded = str(self.manager.config.get("webui_password_hash", "") or "")
        if not encoded or not verify_password(password, encoded):
            self.manager.limiter.failed(client)
            raise APIError("访问密码错误", status=401, code="unauthorized")
        self.manager.limiter.succeeded(client)
        session = self.manager.sessions.create()
        self._json({"ok": True, "data": {"csrf": session["csrf"],
                                         "message": "登录成功"}},
                   session_token=session["token"])

    def _require_session(self):
        token = self._cookie_token()
        session = self.manager.sessions.get(token)
        supplied = self.headers.get("X-CSRF-Token", "")
        if session is None:
            raise APIError("请先登录", status=401, code="unauthorized")
        if not supplied or not hmac.compare_digest(supplied, session["csrf"]):
            raise APIError("CSRF 校验失败，请刷新页面后重试", status=403, code="csrf_failed")
        return token, session

    def _cookie_token(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def _check_same_origin(self):
        fetch_site = self.headers.get("Sec-Fetch-Site", "")
        if fetch_site.lower() == "cross-site":
            raise APIError("拒绝跨站请求", status=403, code="cross_site")
        origin = self.headers.get("Origin")
        if origin:
            host = self.headers.get("Host", "")
            if origin not in (f"http://{host}", f"https://{host}"):
                raise APIError("请求来源不一致", status=403, code="cross_site")

    def _read_json(self) -> dict:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise APIError("请求必须使用 application/json", status=415, code="unsupported_media")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise APIError("Content-Length 无效")
        if length < 0 or length > MAX_BODY_BYTES:
            raise APIError("请求体过大", status=413, code="too_large")
        if length == 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise APIError("JSON 格式错误")
        if not isinstance(data, dict):
            raise APIError("JSON 根节点必须是对象")
        return data

    def _static(self, path: str, head: bool = False):
        names = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
            "/favicon.svg": ("favicon.svg", "image/svg+xml"),
            "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/static/style.css": ("style.css", "text/css; charset=utf-8"),
            "/static/favicon.svg": ("favicon.svg", "image/svg+xml"),
        }
        selected = names.get(path)
        if selected is None:
            raise APIError("页面不存在", status=404, code="not_found")
        name, content_type = selected
        try:
            content = resources.files("qigumi_grabber.webui").joinpath("static", name).read_bytes()
        except (FileNotFoundError, ModuleNotFoundError):
            raise APIError("WebUI 静态资源缺失，请重新安装或重新打包程序",
                           status=500, code="assets_missing")
        self.send_response(200)
        self._security_headers(api=False)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if not head:
            self.wfile.write(content)

    def _json(self, payload: dict, status: int = 200, session_token: str = None,
              clear_cookie: bool = False, extra_headers: dict = None):
        content = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self._security_headers(api=True)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        secure_cookie = (self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip() == "https"
                         or self.headers.get("Origin", "").startswith("https://"))
        secure_suffix = "; Secure" if secure_cookie else ""
        if session_token:
            self.send_header(
                "Set-Cookie",
                f"{SESSION_COOKIE}={session_token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{secure_suffix}",
            )
        elif clear_cookie:
            self.send_header(
                "Set-Cookie",
                f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{secure_suffix}")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def _security_headers(self, api: bool):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'",
        )
