import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, Request, Response, status

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "ilp_session"
MIN_TOKEN_LENGTH = 32
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128

# scrypt parameters tuned for Raspberry Pi Zero W (512 MB RAM, ARMv6):
# N=16384, r=8, p=1 => 16 MiB RAM, ~0.2-0.4s on Pi Zero W, memory-hard.
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_SALT_BYTES = 16


def hash_password(password: str) -> str:
    """Hash a password using Python stdlib hashlib.scrypt."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string")
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    try:
        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        if n <= 0 or r <= 0 or p <= 0 or len(expected) < 16:
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=max(64 * 1024 * 1024, 128 * n * r * 2),
        )
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


def validate_new_password(password: str) -> Optional[str]:
    """Return an error string if the password does not meet policy, else None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters long"
    return None


@dataclass(frozen=True)
class AuthContext:
    method: str  # "bearer" | "cookie"
    session_id: Optional[str] = None
    password_version: Optional[int] = None


class AuthRateLimiter:
    """Simple in-memory per-IP sliding window rate limiter for auth failures."""

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: int = 600,
        max_tracked_ips: int = 1024,
    ):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.max_tracked_ips = max_tracked_ips
        self._failures: Dict[str, List[float]] = {}

    def _prune(self, ip: str, now: float) -> List[float]:
        cutoff = now - self.window_seconds
        entries = [ts for ts in self._failures.get(ip, []) if ts > cutoff]
        if entries:
            self._failures[ip] = entries
        else:
            self._failures.pop(ip, None)
        return entries

    def check_allowed(self, ip: str) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        entries = self._prune(ip, now)
        if len(entries) >= self.max_failures:
            retry_after = max(1, int(self.window_seconds - (now - entries[0])))
            return False, retry_after
        return True, 0

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        if len(self._failures) >= self.max_tracked_ips and ip not in self._failures:
            # Evict stale entries before tracking a new IP
            for tracked_ip in list(self._failures.keys()):
                self._prune(tracked_ip, now)
            if len(self._failures) >= self.max_tracked_ips:
                oldest_ip = next(iter(self._failures))
                self._failures.pop(oldest_ip, None)
        entries = self._prune(ip, now)
        entries.append(now)
        self._failures[ip] = entries

    def reset(self, ip: str) -> None:
        self._failures.pop(ip, None)


class SecurityManager:
    """Manages API Bearer token auth, UI scrypt password auth, cookies, and rate limiting."""

    def __init__(
        self,
        api_token: str,
        session_secret: str,
        ui_auth_file: str,
        session_ttl_seconds: int = 86400,
        cookie_secure: bool = True,
        rate_limit_max_failures: int = 5,
        rate_limit_window_seconds: int = 600,
    ):
        if not api_token or len(api_token) < MIN_TOKEN_LENGTH:
            raise RuntimeError(
                f"API_TOKEN environment variable must be set and at least {MIN_TOKEN_LENGTH} characters"
            )
        if not session_secret or len(session_secret) < MIN_TOKEN_LENGTH:
            raise RuntimeError(
                f"SESSION_SECRET environment variable must be set and at least {MIN_TOKEN_LENGTH} characters"
            )

        self._api_token = api_token
        self._session_secret = session_secret.encode("utf-8")
        self.ui_auth_file = ui_auth_file
        self.session_ttl_seconds = session_ttl_seconds
        self.cookie_secure = cookie_secure
        self.rate_limiter = AuthRateLimiter(
            max_failures=rate_limit_max_failures,
            window_seconds=rate_limit_window_seconds,
        )

        self._password_lock = asyncio.Lock()
        self._revoked_sessions: Dict[str, int] = {}
        self._ui_auth_cache: Optional[Dict[str, object]] = None
        self._ui_auth_mtime: Optional[float] = None

        # Fail closed on startup if ui_auth_file is missing or malformed
        self._load_ui_auth()

    @classmethod
    def from_config(cls, config: Dict) -> "SecurityManager":
        auth_cfg = config.get("auth", {}) or {}
        api_token = os.environ.get("API_TOKEN", "").strip()
        session_secret = os.environ.get("SESSION_SECRET", "").strip()
        ui_auth_file = os.environ.get(
            "UI_AUTH_FILE",
            auth_cfg.get("ui_auth_file", "/var/lib/mitsubishi-ilp/ui_auth.json"),
        )
        session_ttl = int(auth_cfg.get("session_ttl_seconds", 86400))
        cookie_secure = bool(auth_cfg.get("cookie_secure", True))
        if "COOKIE_SECURE" in os.environ:
            cookie_secure = os.environ["COOKIE_SECURE"].strip().lower() not in (
                "0",
                "false",
                "no",
            )
        max_failures = int(auth_cfg.get("rate_limit_max_failures", 5))
        window_seconds = int(auth_cfg.get("rate_limit_window_seconds", 600))
        return cls(
            api_token=api_token,
            session_secret=session_secret,
            ui_auth_file=ui_auth_file,
            session_ttl_seconds=session_ttl,
            cookie_secure=cookie_secure,
            rate_limit_max_failures=max_failures,
            rate_limit_window_seconds=window_seconds,
        )

    def _load_ui_auth(self) -> Dict[str, object]:
        try:
            st = os.stat(self.ui_auth_file)
        except OSError as exc:
            raise RuntimeError(
                f"UI auth state file not accessible at {self.ui_auth_file}. "
                "Run scripts/setup_auth.py to initialize credentials."
            ) from exc

        if self._ui_auth_cache is not None and self._ui_auth_mtime == st.st_mtime:
            return self._ui_auth_cache

        try:
            with open(self.ui_auth_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Failed to read UI auth file {self.ui_auth_file}") from exc

        pw_hash = data.get("password_hash")
        pw_version = data.get("password_version")
        if not isinstance(pw_hash, str) or not pw_hash.startswith("scrypt$"):
            raise RuntimeError("Invalid password_hash in UI auth file")
        if not isinstance(pw_version, int) or pw_version < 1:
            raise RuntimeError("Invalid password_version in UI auth file")

        self._ui_auth_cache = data
        self._ui_auth_mtime = st.st_mtime
        return data

    def _get_password_state(self) -> Tuple[str, int]:
        data = self._load_ui_auth()
        return str(data["password_hash"]), int(data["password_version"])

    def _sign_payload(self, payload: str) -> str:
        return hmac.new(
            self._session_secret, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def _prune_revoked(self, now: int) -> None:
        expired = [sid for sid, exp in self._revoked_sessions.items() if exp <= now]
        for sid in expired:
            self._revoked_sessions.pop(sid, None)

    def create_session_token(self, password_version: Optional[int] = None) -> str:
        if password_version is None:
            _, password_version = self._get_password_state()
        sid = secrets.token_urlsafe(16)
        exp = int(time.time()) + self.session_ttl_seconds
        payload = f"{password_version}.{sid}.{exp}"
        sig = self._sign_payload(payload)
        return f"{payload}.{sig}"

    def set_session_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=self.session_ttl_seconds,
            httponly=True,
            secure=self.cookie_secure,
            samesite="strict",
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            httponly=True,
            secure=self.cookie_secure,
            samesite="strict",
            path="/",
        )

    def verify_session_token(self, token: str) -> Optional[AuthContext]:
        try:
            parts = token.split(".")
            if len(parts) != 4:
                return None
            pv_str, sid, exp_str, sig = parts
            pv = int(pv_str)
            exp = int(exp_str)
        except (ValueError, AttributeError):
            return None

        now = int(time.time())
        if exp <= now:
            return None

        expected_sig = self._sign_payload(f"{pv}.{sid}.{exp}")
        if not hmac.compare_digest(sig, expected_sig):
            return None

        self._prune_revoked(now)
        if sid in self._revoked_sessions:
            return None

        _, current_pv = self._get_password_state()
        if pv != current_pv:
            return None

        return AuthContext(method="cookie", session_id=sid, password_version=pv)

    def revoke_session_token(self, token: Optional[str]) -> None:
        if not token:
            return
        parts = token.split(".")
        if len(parts) != 4:
            return
        try:
            sid = parts[1]
            exp = int(parts[2])
        except ValueError:
            return
        now = int(time.time())
        self._prune_revoked(now)
        if exp > now:
            self._revoked_sessions[sid] = exp

    @staticmethod
    def get_client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _enforce_rate_limit(self, request: Request) -> str:
        ip = self.get_client_ip(request)
        allowed, retry_after = self.rate_limiter.check_allowed(ip)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        return ip

    @staticmethod
    def _enforce_csrf_header(request: Request) -> None:
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("X-Requested-With") != "fetch":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Missing required X-Requested-With header",
                )

    def authenticate_login(self, request: Request, password: str) -> str:
        """Verify UI password with rate limiting and return a signed session token."""
        ip = self._enforce_rate_limit(request)
        stored_hash, pv = self._get_password_state()
        if not verify_password(password, stored_hash):
            self.rate_limiter.record_failure(ip)
            logger.warning("Failed UI login attempt from %s", ip)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid password",
            )
        self.rate_limiter.reset(ip)
        logger.info("Successful UI login from %s", ip)
        return self.create_session_token(password_version=pv)

    async def change_password(
        self, request: Request, current_password: str, new_password: str
    ) -> str:
        """Verify current password, enforce policy, atomically update hash, and bump version."""
        ip = self._enforce_rate_limit(request)

        policy_error = validate_new_password(new_password)
        if policy_error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=policy_error,
            )

        async with self._password_lock:
            stored_hash, current_pv = self._get_password_state()
            if not verify_password(current_password, stored_hash):
                self.rate_limiter.record_failure(ip)
                logger.warning("Failed password change attempt from %s", ip)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Current password is incorrect",
                )

            if current_password == new_password:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="New password must differ from current password",
                )

            new_hash = await asyncio.to_thread(hash_password, new_password)
            new_pv = current_pv + 1
            payload = {
                "password_hash": new_hash,
                "password_version": new_pv,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write_ui_auth_atomic(payload)
            self._revoked_sessions.clear()
            self.rate_limiter.reset(ip)
            logger.info("UI password changed from %s (version %d)", ip, new_pv)
            return self.create_session_token(password_version=new_pv)

    def _write_ui_auth_atomic(self, payload: Dict[str, object]) -> None:
        auth_dir = os.path.dirname(os.path.abspath(self.ui_auth_file))
        os.makedirs(auth_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".ui_auth_", dir=auth_dir)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.ui_auth_file)
            self._ui_auth_cache = payload
            self._ui_auth_mtime = os.stat(self.ui_auth_file).st_mtime
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise

    def get_session_context(self, request: Request) -> Optional[AuthContext]:
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if not cookie:
            return None
        return self.verify_session_token(cookie)

    def require_auth(self, request: Request) -> AuthContext:
        """Accept either Authorization: Bearer <API_TOKEN> or valid UI session cookie."""
        ip = self._enforce_rate_limit(request)

        auth_header = request.headers.get("Authorization")
        if auth_header is not None:
            scheme, _, token = auth_header.partition(" ")
            if scheme.lower() == "bearer" and token and hmac.compare_digest(
                token.strip(), self._api_token
            ):
                self.rate_limiter.reset(ip)
                return AuthContext(method="bearer")
            self.rate_limiter.record_failure(ip)
            logger.warning("Invalid Bearer token attempt from %s", ip)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )

        ctx = self.get_session_context(request)
        if ctx is not None:
            self._enforce_csrf_header(request)
            return ctx

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def require_ui_session(self, request: Request) -> AuthContext:
        """Require an active browser session cookie (disallows Bearer-only HA tokens)."""
        self._enforce_rate_limit(request)
        if request.headers.get("Authorization") is not None and not request.cookies.get(
            SESSION_COOKIE_NAME
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This endpoint requires a browser UI session",
            )
        ctx = self.get_session_context(request)
        if ctx is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        self._enforce_csrf_header(request)
        return ctx
