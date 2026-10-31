# -*- coding: utf-8 -*-
"""WebUI 密码哈希与内存会话。"""
import base64
import hashlib
import hmac
import secrets
import threading
import time

PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 260_000
SESSION_SECONDS = 12 * 60 * 60


def hash_password(password: str, iterations: int = PASSWORD_ITERATIONS) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("访问密码至少需要 8 个字符")
    if len(password) > 1024:
        raise ValueError("访问密码过长")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    return f"{PASSWORD_SCHEME}${int(iterations)}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, iterations, salt_text, expected_text = (encoded or "").split("$", 3)
        if scheme != PASSWORD_SCHEME:
            return False
        iterations = int(iterations)
        if not 10_000 <= iterations <= 5_000_000:
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        salt = decode(salt_text)
        expected = decode(expected_text)
        actual = hashlib.pbkdf2_hmac(
            "sha256", str(password or "").encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError):
        return False


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


class SessionStore:
    """进程内会话；重启 Web 服务后需要重新登录。"""

    def __init__(self, ttl: int = SESSION_SECONDS):
        self.ttl = int(ttl)
        self._lock = threading.Lock()
        self._sessions = {}

    def create(self) -> dict:
        token = secrets.token_urlsafe(32)
        session = {"csrf": new_csrf_token(), "expires": time.time() + self.ttl}
        with self._lock:
            self._prune_locked()
            # 防止长期运行的服务被大量登录请求撑满内存。
            if len(self._sessions) >= 128:
                oldest = min(self._sessions, key=lambda key: self._sessions[key]["expires"])
                self._sessions.pop(oldest, None)
            self._sessions[token] = session
        return {"token": token, **session}

    def get(self, token: str):
        if not token:
            return None
        now = time.time()
        with self._lock:
            session = self._sessions.get(token)
            if not session:
                return None
            if session["expires"] <= now:
                self._sessions.pop(token, None)
                return None
            # 活跃会话滑动续期，但不超过令牌本身被猜解后的使用窗口也无意义，
            # 因此每次只延长固定 ttl，并始终要求同源 CSRF。
            session["expires"] = now + self.ttl
            return dict(session)

    def remove(self, token: str):
        with self._lock:
            self._sessions.pop(token, None)

    def clear(self):
        with self._lock:
            self._sessions.clear()

    def _prune_locked(self):
        now = time.time()
        expired = [token for token, session in self._sessions.items()
                   if session["expires"] <= now]
        for token in expired:
            self._sessions.pop(token, None)


class LoginLimiter:
    """按客户端 IP 限制密码暴力尝试。"""

    def __init__(self, max_failures: int = 5, lock_seconds: int = 30):
        self.max_failures = int(max_failures)
        self.lock_seconds = int(lock_seconds)
        self._lock = threading.Lock()
        self._failures = {}

    def retry_after(self, client: str) -> int:
        with self._lock:
            count, locked_until = self._failures.get(client, (0, 0))
            remaining = max(0, int(locked_until - time.time()))
            if locked_until and remaining <= 0:
                self._failures.pop(client, None)
                return 0
            return remaining

    def failed(self, client: str):
        with self._lock:
            count, _ = self._failures.get(client, (0, 0))
            count += 1
            locked_until = time.time() + self.lock_seconds if count >= self.max_failures else 0
            self._failures[client] = (0 if locked_until else count, locked_until)
            # 只保留近期少量来源，避免不可信 IP 导致无限增长。
            if len(self._failures) > 256:
                self._failures.clear()

    def succeeded(self, client: str):
        with self._lock:
            self._failures.pop(client, None)
