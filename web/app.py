"""FastAPI 应用：个人版步数助手。

启动（仓库根目录）::

    uvicorn web.app:app --host 0.0.0.0 --port 8788

模块导入时不会读取环境变量；首次访问 ``web.app:app`` 属性（uvicorn 导入字符串）
时才通过 :func:`create_app` 加载并校验配置，测试可直接构造 :class:`Settings`。
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response

from .config import (
    SESSION_COOKIE_NAME,
    Settings,
    load_settings,
    resolve_tapp_api_key,
)
from .security import (
    InvalidAccountError,
    TokenCipherError,
    decrypt_json,
    encrypt_json,
    mask_account,
    normalize_account,
)
from .storage import TokenStore
from .tapp_api import TappRpcHandler
from .zepp_service import (
    ZeppLoginError,
    ZeppService,
    ZeppSessionExpiredError,
    ZeppStepError,
    ZeppUpstreamError,
)

logger = logging.getLogger("mimotion.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

SESSION_INVALID_MESSAGE = "登录状态已失效，请重新登录"


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------
class RateLimiter:
    """按 key 的滑动窗口限流器（进程内、线程安全）。"""

    def __init__(self, window_seconds: int = 60):
        self.window_seconds = max(1, int(window_seconds))
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> int:
        """记录一次请求；允许时返回 0，超限时返回建议的 Retry-After 秒数。"""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                retry_after = math.ceil(events[0] + self.window_seconds - now)
                return max(1, int(retry_after))
            events.append(now)
            return 0


class AccountLocks:
    """为每个归一化账号提供一个互斥锁，避免并发登录/提交互相覆盖令牌。"""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def get(self, account_key: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(account_key)
            if lock is None:
                lock = threading.Lock()
                self._locks[account_key] = lock
            return lock


class LoginPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class StepPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # strict=True：拒绝字符串、浮点数和布尔值，只接受 JSON 整数。
    step: int = Field(strict=True, ge=1, le=98000)


def _origin_matches_host(origin: str, host_header: str | None) -> bool:
    """判断 Origin 是否与请求的 Host 同源（忽略默认端口差异）。"""
    if not host_header:
        return False
    try:
        origin_parts = urlsplit(origin)
        if origin_parts.scheme not in ("http", "https") or not origin_parts.hostname:
            return False
        default_port = 443 if origin_parts.scheme == "https" else 80
        origin_port = origin_parts.port or default_port
        host_parts = urlsplit("//" + host_header.strip())
        host_name = (host_parts.hostname or "").lower()
        if not host_name:
            return False
        host_port = host_parts.port or default_port
    except ValueError:
        return False
    return host_name == origin_parts.hostname.lower() and host_port == origin_port


def _apply_security_headers(response: Response, *, no_store: bool = False) -> Response:
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if no_store:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


def _session_account(request: Request) -> str | None:
    value = request.session.get("account")
    if isinstance(value, str) and value:
        return value
    return None


# ---------------------------------------------------------------------------
# 应用工厂
# ---------------------------------------------------------------------------
def create_app(settings: Settings | None = None, service: ZeppService | None = None) -> FastAPI:
    """构造应用。``settings`` 为空时读取并校验环境变量（缺配置即失败）。"""
    if settings is None:
        settings = load_settings()
    zepp_service = service if service is not None else ZeppService()

    store = TokenStore(settings.db_path)
    rate_limiter = RateLimiter(settings.rate_window_seconds)
    tapp_rate_limiter = RateLimiter(settings.rate_window_seconds)
    account_locks = AccountLocks()
    # Tapp 共享 key：load_settings 已解析；测试/注入式 Settings 缺省时在此读取/生成。
    tapp_api_key = resolve_tapp_api_key(settings)
    tapp_rpc_handler = TappRpcHandler(
        settings=settings,
        store=store,
        zepp_service=zepp_service,
        account_locks=account_locks,
        rate_limiter=tapp_rate_limiter,
        api_key=tapp_api_key,
    )

    app = FastAPI(
        title="步数助手（个人版）",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.zepp_service = zepp_service
    app.state.rate_limiter = rate_limiter
    app.state.tapp_rate_limiter = tapp_rate_limiter
    app.state.tapp_api_key = tapp_api_key
    app.state.tapp_rpc = tapp_rpc_handler
    app.state.account_locks = account_locks

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=SESSION_COOKIE_NAME,
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=settings.cookie_secure,
        path="/",
    )

    async def security_guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        method = request.method.upper()
        is_api = path == "/api" or path.startswith("/api/")
        no_store = is_api or path == "/healthz"

        # CSRF 第二道防线：对非只读 /api 请求，若带 Origin 必须与 Host 同源。
        if is_api and method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin is not None and not _origin_matches_host(
                origin, request.headers.get("host")
            ):
                response = JSONResponse(status_code=403, content={"detail": "跨站请求被拒绝"})
                return _apply_security_headers(response, no_store=True)

        # 简单内存限流：登录 5 次/分钟，改步数 10 次/分钟（按客户端 IP）。
        if method == "POST" and path in ("/api/login", "/api/step"):
            client_ip = request.client.host if request.client else "unknown"
            limit = (
                settings.login_rate_limit
                if path == "/api/login"
                else settings.step_rate_limit
            )
            retry_after = rate_limiter.hit(f"{path}:{client_ip}", limit)
            if retry_after:
                response = JSONResponse(
                    status_code=429,
                    content={"detail": f"操作过于频繁，请 {retry_after} 秒后重试"},
                    headers={"Retry-After": str(retry_after)},
                )
                return _apply_security_headers(response, no_store=True)

        response = await call_next(request)
        return _apply_security_headers(response, no_store=no_store)

    app.middleware("http")(security_guard)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # 绝不回显请求体，避免把 password 写进错误响应。
        return JSONResponse(status_code=400, content={"detail": "请求参数不合法"})

    # -- 静态与健康检查 -----------------------------------------------------
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # -- 会话辅助 -----------------------------------------------------------
    def _persist_tokens(account_key: str, tokens: dict[str, Any]) -> bool:
        try:
            encrypted = encrypt_json(tokens, settings.secret_key, aad=account_key)
            store.save(account_key, encrypted)
        except Exception:
            logger.error("persist tokens failed for %s", mask_account(account_key))
            return False
        return True

    # -- API ----------------------------------------------------------------
    @app.post("/api/tapp/rpc", include_in_schema=False)
    async def tapp_rpc(request: Request) -> JSONResponse:
        """Myriad Tapp RPC：所有结果（含鉴权/限流失败）都是 HTTP 200 + JSON。"""
        return await tapp_rpc_handler.handle(request)

    @app.get("/api/me")
    def me(request: Request) -> Any:
        account_key = _session_account(request)
        if not account_key:
            return JSONResponse(status_code=401, content={"detail": "未登录"})
        try:
            still_stored = store.exists(account_key)
        except Exception:
            logger.error("check token record failed for %s", mask_account(account_key))
            return JSONResponse(status_code=500, content={"detail": "服务器内部错误"})
        if not still_stored:
            request.session.clear()
            return JSONResponse(status_code=401, content={"detail": "未登录"})
        return {"authenticated": True, "account": mask_account(account_key)}

    @app.post("/api/login")
    def login(payload: LoginPayload, request: Request) -> Any:
        try:
            account_key, _ = normalize_account(payload.account)
        except InvalidAccountError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

        lock = account_locks.get(account_key)
        with lock:
            try:
                tokens = zepp_service.login(account_key, payload.password)
            except ZeppLoginError as exc:
                logger.info("login rejected for %s", mask_account(account_key))
                return JSONResponse(status_code=401, content={"detail": exc.user_message})
            except ZeppUpstreamError as exc:
                logger.warning("login upstream error for %s", mask_account(account_key))
                return JSONResponse(status_code=502, content={"detail": exc.user_message})
            if not _persist_tokens(account_key, tokens):
                return JSONResponse(status_code=500, content={"detail": "服务器内部错误"})

        # Cookie 里只保存归一化账号键与登录时间，绝不保存令牌。
        request.session.clear()
        request.session["account"] = account_key
        request.session["login_at"] = int(time.time())
        return {"authenticated": True, "account": mask_account(account_key)}

    @app.post("/api/step")
    def apply_step(payload: StepPayload, request: Request) -> Any:
        account_key = _session_account(request)
        if not account_key:
            return JSONResponse(status_code=401, content={"detail": "请先登录"})

        lock = account_locks.get(account_key)
        with lock:
            try:
                encrypted = store.load(account_key)
            except Exception:
                logger.error("load tokens failed for %s", mask_account(account_key))
                return JSONResponse(status_code=500, content={"detail": "服务器内部错误"})
            if not encrypted:
                request.session.clear()
                return JSONResponse(status_code=401, content={"detail": SESSION_INVALID_MESSAGE})

            try:
                tokens = decrypt_json(encrypted, settings.secret_key, aad=account_key)
            except TokenCipherError:
                logger.warning("token payload unreadable for %s; removing record", mask_account(account_key))
                try:
                    store.delete(account_key)
                except Exception:
                    logger.error("delete unreadable record failed for %s", mask_account(account_key))
                request.session.clear()
                return JSONResponse(status_code=401, content={"detail": SESSION_INVALID_MESSAGE})

            # 1) 检查并按链刷新 app_token（任一步成功立即持久化）。
            try:
                tokens, app_token, changed = zepp_service.ensure_app_token(tokens)
            except ZeppSessionExpiredError:
                request.session.clear()
                return JSONResponse(status_code=401, content={"detail": SESSION_INVALID_MESSAGE})
            except ZeppUpstreamError as exc:
                return JSONResponse(status_code=502, content={"detail": exc.user_message})
            except Exception:
                logger.warning("unexpected token refresh error for %s", mask_account(account_key))
                return JSONResponse(
                    status_code=502, content={"detail": "修改步数失败，请稍后重试"}
                )
            if changed and not _persist_tokens(account_key, tokens):
                return JSONResponse(status_code=500, content={"detail": "服务器内部错误"})

            user_id = tokens.get("user_id")
            if not user_id:
                request.session.clear()
                return JSONResponse(status_code=401, content={"detail": SESSION_INVALID_MESSAGE})

            # 2) 查询并缓存已绑定设备 ID。
            try:
                tokens, bound_device_id, bound_changed = zepp_service.ensure_bound_device_id(
                    tokens, app_token
                )
            except Exception:
                logger.warning("unexpected device lookup error for %s", mask_account(account_key))
                bound_device_id, bound_changed = None, False
            if bound_changed and not _persist_tokens(account_key, tokens):
                return JSONResponse(status_code=500, content={"detail": "服务器内部错误"})

            # 3) 提交步数。
            try:
                zepp_service.post_step(payload.step, app_token, user_id, bound_device_id)
            except ZeppStepError as exc:
                return JSONResponse(status_code=502, content={"detail": exc.user_message})
            except ZeppUpstreamError as exc:
                return JSONResponse(status_code=502, content={"detail": exc.user_message})

        return {"ok": True, "step": payload.step, "message": "修改成功"}

    @app.post("/api/logout")
    def logout(request: Request) -> Any:
        account_key = _session_account(request)
        if account_key:
            lock = account_locks.get(account_key)
            with lock:
                try:
                    store.delete(account_key)
                except Exception:
                    logger.error("delete tokens failed for %s", mask_account(account_key))
                    return JSONResponse(
                        status_code=500, content={"detail": "退出登录失败，请稍后重试"}
                    )
        request.session.clear()
        return {"ok": True}

    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """延迟创建 ASGI 实例，供 ``uvicorn web.app:app`` 使用。"""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    """``python -m web.app`` 启动入口；读取 WEB_HOST / WEB_PORT。"""
    import uvicorn

    application = create_app()
    settings: Settings = application.state.settings
    uvicorn.run(application, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
