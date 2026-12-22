"""安全鉴权与请求验签模块：
1. 密码登录：支持 PBKDF2-HMAC-SHA256 哈希或环境变量明文密码（常量时间比对）+ 登录防爆破限流。
2. 网页会话：HMAC-SHA256 签名 Cookie（HttpOnly + SameSite=Lax），防伪造与过期校验。
3. PC/API 验签：HMAC-SHA256 请求签名（X-Focus-Timestamp + X-Focus-Signature），含 ±300 秒防重放窗口。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Mapping


def hash_password(password: str, salt_hex: str | None = None, iterations: int = 200_000) -> str:
    """生成可直接存入环境变量 FOCUS_CLOUD_PASSWORD_HASH 的安全密码哈希。"""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password_hash(password: str, encoded: str) -> bool:
    try:
        scheme, iters_s, salt_hex, expected_hex = encoded.strip().split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iters_s)
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def compute_request_signature(
    method: str,
    path: str,
    timestamp: str,
    body: bytes,
    secret: str,
) -> str:
    """计算标准 API 请求签名：HMAC-SHA256(secret, METHOD\\nPATH\\nTIMESTAMP\\nSHA256(BODY))。"""
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{method.upper()}\n{path}\n{timestamp}\n{body_hash}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def build_signed_headers(
    method: str,
    path: str,
    body: bytes,
    api_secret: str,
    timestamp: int | None = None,
) -> dict[str, str]:
    """供 PC 客户端构造带时间防重放的验签请求头。"""
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    sig = compute_request_signature(method, path, ts, body, api_secret)
    return {
        "Content-Type": "application/json; charset=utf-8",
        "X-Focus-Timestamp": ts,
        "X-Focus-Signature": sig,
    }


@dataclass
class AuthConfig:
    password: str = ""
    password_hash: str = ""
    api_secret: str = ""
    session_ttl_seconds: int = 14 * 24 * 3600
    signature_skew_seconds: int = 300
    max_login_failures: int = 8
    rate_limit_window_seconds: int = 600

    @classmethod
    def from_env(cls) -> "AuthConfig":
        pwd = os.environ.get("FOCUS_CLOUD_PASSWORD", "").strip()
        pwd_hash = os.environ.get("FOCUS_CLOUD_PASSWORD_HASH", "").strip()
        secret = os.environ.get("FOCUS_CLOUD_API_SECRET", "").strip()
        if not secret:
            # 若未单独指定 API 密钥，则基于密码派生一个稳定签名密钥（生产仍建议显式配置 FOCUS_CLOUD_API_SECRET）
            seed = (pwd_hash or pwd or secrets.token_hex(32)).encode("utf-8")
            secret = hashlib.sha256(b"focus-cloud-secret::" + seed).hexdigest()
        ttl_days = int(os.environ.get("FOCUS_CLOUD_SESSION_DAYS", "14") or "14")
        return cls(
            password=pwd,
            password_hash=pwd_hash,
            api_secret=secret,
            session_ttl_seconds=max(3600, ttl_days * 24 * 3600),
        )

    def is_password_configured(self) -> bool:
        return bool(self.password_hash or self.password)


class AuthManager:
    """管理登录密码校验、签名 Cookie 会话、API 请求验签与登录防爆破限流。"""

    COOKIE_NAME = "focus_session"

    def __init__(self, cfg: AuthConfig) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def verify_password(self, candidate: str) -> bool:
        if not candidate:
            return False
        if self.cfg.password_hash:
            return verify_password_hash(candidate, self.cfg.password_hash)
        if self.cfg.password:
            return hmac.compare_digest(candidate, self.cfg.password)
        return False

    def is_rate_limited(self, client_ip: str, now: float | None = None) -> bool:
        t = time.time() if now is None else now
        cutoff = t - self.cfg.rate_limit_window_seconds
        with self._lock:
            arr = [x for x in self._failures.get(client_ip, []) if x >= cutoff]
            self._failures[client_ip] = arr
            return len(arr) >= self.cfg.max_login_failures

    def record_login_failure(self, client_ip: str, now: float | None = None) -> None:
        t = time.time() if now is None else now
        cutoff = t - self.cfg.rate_limit_window_seconds
        with self._lock:
            arr = [x for x in self._failures.get(client_ip, []) if x >= cutoff]
            arr.append(t)
            self._failures[client_ip] = arr

    def clear_login_failures(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)

    def issue_session_token(self, now: float | None = None) -> str:
        t = int(time.time() if now is None else now)
        payload = {"iat": t, "exp": t + self.cfg.session_ttl_seconds, "nonce": secrets.token_hex(8)}
        raw = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        sig = hmac.new(self.cfg.api_secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{raw}.{sig}"

    def verify_session_token(self, token: str, now: float | None = None) -> bool:
        if not token or "." not in token:
            return False
        raw, sig = token.rsplit(".", 1)
        expected = hmac.new(
            self.cfg.api_secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        try:
            padded = raw + "=" * (-len(raw) % 4)
            data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            t = int(time.time() if now is None else now)
            return int(data.get("exp", 0)) > t
        except Exception:
            return False

    def extract_session_cookie(self, cookie_header: str) -> str:
        for part in (cookie_header or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k.strip() == self.COOKIE_NAME:
                return v.strip()
        return ""

    def verify_signed_request(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        body: bytes,
        now: float | None = None,
    ) -> bool:
        ts_str = str(headers.get("X-Focus-Timestamp") or headers.get("x-focus-timestamp") or "").strip()
        sig = str(headers.get("X-Focus-Signature") or headers.get("x-focus-signature") or "").strip()
        if not ts_str or not sig:
            return False
        try:
            ts_int = int(ts_str)
        except ValueError:
            return False
        t = int(time.time() if now is None else now)
        if abs(t - ts_int) > self.cfg.signature_skew_seconds:
            return False
        expected = compute_request_signature(method, path, ts_str, body, self.cfg.api_secret)
        return hmac.compare_digest(sig.lower(), expected.lower())

    def is_authorized(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        body: bytes,
        now: float | None = None,
    ) -> bool:
        if self.verify_signed_request(method, path, headers, body, now=now):
            return True
        cookie_hdr = str(headers.get("Cookie") or headers.get("cookie") or "")
        tok = self.extract_session_cookie(cookie_hdr)
        return self.verify_session_token(tok, now=now)
