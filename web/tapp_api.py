"""Myriad Tapp 调用的 RPC API（``POST /api/tapp/rpc``）。

所有响应一律 **HTTP 200 + JSON**（包括凭据错误、参数错误、限流与业务失败），
方便 Myriad Tapp 的 ``Tapp.api`` 直接读取 ``message`` 显示给用户。

鉴权分两层：

* 共享 key：Nginx 注入 ``X-Mimotion-Key``，与 ``Settings`` 里的 Tapp key 做
  常量时间比较；key 来自 ``WEB_TAPP_API_KEY`` 或数据库目录下的
  ``tapp_api.key``（见 :mod:`web.config`）。
* 会话：登录成功后返回随机不透明 token，数据库只保存其 SHA-256 哈希；
  每个会话绑定 ``X-Myriad-User``，``me`` / ``step`` / ``logout`` 都校验归属。

本模块只复用现有 Zepp 流程与加密存储，不直接读写 Zepp 令牌明文、不记录密码。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .security import (
    InvalidAccountError,
    TokenCipherError,
    decrypt_json,
    encrypt_json,
    mask_account,
    normalize_account,
)
from .storage import TokenStore
from .zepp_service import (
    ZeppLoginError,
    ZeppService,
    ZeppSessionExpiredError,
    ZeppStepError,
    ZeppUpstreamError,
)

if TYPE_CHECKING:  # 仅类型检查时引用，避免运行时与 web.app 循环导入。
    from .app import AccountLocks, RateLimiter

logger = logging.getLogger("mimotion.web.tapp")

RPC_PATH = "/api/tapp/rpc"
TAPP_KEY_HEADER = "x-mimotion-key"
MYRIAD_USER_HEADER = "x-myriad-user"

UNAUTHORIZED_MESSAGE = "Tapp API 凭据未配置或无效"
INVALID_REQUEST_MESSAGE = "请求不合法"
INVALID_SESSION_MESSAGE = "登录已失效，请重新登录"
RATE_LIMITED_MESSAGE = "操作过于频繁，请稍后再试"

# 请求体上限：登录/改步数请求都很小，避免异常大请求占用内存。
MAX_BODY_BYTES = 16 * 1024
MAX_SESSION_TOKEN_LENGTH = 512

_ACTION_FIELDS: dict[str, frozenset[str]] = {
    "login": frozenset({"action", "account", "password"}),
    "me": frozenset({"action", "session"}),
    "step": frozenset({"action", "session", "step"}),
    "logout": frozenset({"action", "session"}),
}

# 允许的步数范围与现有网页 /api/step 一致。
MIN_STEP = 1
MAX_STEP = 98000


def hash_session_token(token: str) -> str:
    """返回会话 token 的 SHA-256 十六进制摘要（数据库只存这个值）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _keys_match(provided: str | None, expected: str) -> bool:
    """常量时间比较共享 key；缺失或空值一律不匹配。"""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _utcnow() -> datetime:
    """当前 UTC 时间（单独成函数便于测试 TTL/过期行为）。"""
    return datetime.now(timezone.utc)


def _is_expired(expires_at: str) -> bool:
    """``expires_at`` 为 ISO 8601 UTC 字符串；无法解析或已过期都视为过期。"""
    try:
        expires = datetime.fromisoformat(expires_at)
    except (TypeError, ValueError):
        return True
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return _utcnow() >= expires


class TappRpcHandler:
    """处理 ``POST /api/tapp/rpc``；依赖由 :func:`web.app.create_app` 注入。"""

    def __init__(
        self,
        *,
        settings: Settings,
        store: TokenStore,
        zepp_service: ZeppService,
        account_locks: "AccountLocks",
        rate_limiter: "RateLimiter",
        api_key: str,
    ) -> None:
        self.settings = settings
        self.store = store
        self.zepp_service = zepp_service
        self.account_locks = account_locks
        self.rate_limiter = rate_limiter
        self.api_key = api_key

    # -- 响应构造 -----------------------------------------------------------
    @staticmethod
    def _json(payload: dict[str, Any]) -> JSONResponse:
        # 业务错误也必须 HTTP 200，方便 Tapp.api 读取 JSON。
        return JSONResponse(status_code=200, content=payload)

    def _ok(self, **fields: Any) -> JSONResponse:
        return self._json({"ok": True, **fields})

    def _error(self, code: str, message: str) -> JSONResponse:
        return self._json({"ok": False, "code": code, "message": message})

    def _invalid_request(self) -> JSONResponse:
        return self._error("invalid_request", INVALID_REQUEST_MESSAGE)

    def _invalid_session(self) -> JSONResponse:
        return self._error("invalid_session", INVALID_SESSION_MESSAGE)

    def _server_error(self) -> JSONResponse:
        # 仅在本地存储等非预期故障时使用；不暴露异常细节。
        return self._error("server_error", "服务器内部错误")

    # -- 请求入口 -----------------------------------------------------------
    async def handle(self, request: Request) -> JSONResponse:
        try:
            provided_key = request.headers.get(TAPP_KEY_HEADER)
            myriad_user = (request.headers.get(MYRIAD_USER_HEADER) or "").strip()
            if not _keys_match(provided_key, self.api_key) or not myriad_user:
                # 未通过凭据校验时绝不解析/执行 action，也不读取请求体。
                return self._error("unauthorized", UNAUTHORIZED_MESSAGE)

            try:
                raw = await request.body()
            except Exception:
                return self._invalid_request()
            if len(raw) > MAX_BODY_BYTES:
                return self._invalid_request()
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                # ValueError 覆盖 JSONDecodeError 与超长整数等解析错误。
                return self._invalid_request()

            # 业务逻辑包含 SQLite 与 Zepp 阻塞调用，放到线程池，不阻塞事件循环。
            return await run_in_threadpool(self._dispatch, payload, myriad_user)
        except Exception:
            # 绝不把异常文本（可能含敏感信息）返回给调用方。
            logger.error("unexpected tapp rpc failure")
            return self._server_error()

    def _dispatch(self, payload: Any, myriad_user: str) -> JSONResponse:
        if not isinstance(payload, dict):
            return self._invalid_request()

        action = payload.get("action")
        if not isinstance(action, str) or action not in _ACTION_FIELDS:
            return self._invalid_request()

        # 按 action + Myriad 用户限流；先于字段校验，与网页端行为一致。
        if action in ("login", "step"):
            limit = (
                self.settings.tapp_login_rate_limit
                if action == "login"
                else self.settings.tapp_step_rate_limit
            )
            retry_after = self.rate_limiter.hit(f"tapp:{action}:{myriad_user}", limit)
            if retry_after:
                return self._error("rate_limited", RATE_LIMITED_MESSAGE)

        # 严格字段白名单：多余字段一律拒绝。
        if set(payload) != _ACTION_FIELDS[action]:
            return self._invalid_request()

        if action == "login":
            return self._login(payload, myriad_user)
        if action == "me":
            try:
                return self._me(payload, myriad_user)
            except Exception:
                # me 的契约失败码只有 invalid_session（及通用 unauthorized/invalid_request）。
                logger.error("unexpected tapp me failure")
                return self._invalid_session()
        if action == "step":
            try:
                return self._step(payload, myriad_user)
            except Exception:
                # step 的契约失败码限定为 invalid_session/rate_limited/upstream_error/invalid_request。
                logger.error("unexpected tapp step failure")
                return self._error("upstream_error", "修改步数失败，请稍后重试")
        return self._logout(payload, myriad_user)

    # -- 存储辅助 -----------------------------------------------------------
    def _persist_tokens(self, account_key: str, tokens: dict[str, Any]) -> bool:
        try:
            encrypted = encrypt_json(tokens, self.settings.secret_key, aad=account_key)
            self.store.save(account_key, encrypted)
        except Exception:
            logger.error("tapp persist tokens failed for %s", mask_account(account_key))
            return False
        return True

    def _delete_session_quietly(self, token_hash: str) -> None:
        try:
            self.store.delete_tapp_session(token_hash)
        except Exception:
            logger.warning("delete tapp session failed")

    def _create_session(self, account_key: str, myriad_user: str) -> str:
        """生成随机不透明会话 token，只把哈希写入数据库。"""
        token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(token)
        now = _utcnow()
        created_at = now.isoformat(timespec="seconds")
        expires_at = (
            now + timedelta(seconds=self.settings.tapp_session_ttl_seconds)
        ).isoformat(timespec="seconds")
        try:
            self.store.purge_expired_tapp_sessions(created_at)
        except Exception:
            # 清理失败不影响新会话创建。
            logger.warning("purge expired tapp sessions failed")
        self.store.create_tapp_session(
            token_hash, account_key, myriad_user, created_at, expires_at
        )
        return token

    def _authenticate_session(
        self, raw_session: Any, myriad_user: str
    ) -> tuple[dict[str, Any] | None, str, JSONResponse | None]:
        """校验会话字段、过期时间与 Myriad 用户归属；返回 (会话, token 哈希, 错误)。"""
        if (
            not isinstance(raw_session, str)
            or not raw_session.strip()
            or len(raw_session) > MAX_SESSION_TOKEN_LENGTH
        ):
            return None, "", self._invalid_request()

        token_hash = hash_session_token(raw_session)
        try:
            session = self.store.get_tapp_session(token_hash)
        except Exception:
            logger.error("load tapp session failed")
            return None, token_hash, self._invalid_session()
        if session is None:
            return None, token_hash, self._invalid_session()
        if session.get("myriad_user") != myriad_user:
            # 先验证归属再看是否过期：跨用户请求绝不删改对方的会话记录。
            logger.warning("tapp session owner mismatch")
            return None, token_hash, self._invalid_session()
        if _is_expired(session.get("expires_at", "")):
            self._delete_session_quietly(token_hash)
            return None, token_hash, self._invalid_session()
        account_key = session.get("account_key")
        if not isinstance(account_key, str) or not account_key:
            self._delete_session_quietly(token_hash)
            return None, token_hash, self._invalid_session()
        return session, token_hash, None

    # -- 动作实现 -----------------------------------------------------------
    def _login(self, payload: dict[str, Any], myriad_user: str) -> JSONResponse:
        account_raw = payload.get("account")
        password = payload.get("password")
        if (
            not isinstance(account_raw, str)
            or not isinstance(password, str)
            or not 1 <= len(account_raw) <= 254
            or not 1 <= len(password) <= 256
        ):
            return self._invalid_request()

        try:
            account_key, _ = normalize_account(account_raw)
        except InvalidAccountError as exc:
            return self._error("invalid_account", str(exc))

        lock = self.account_locks.get(account_key)
        with lock:
            try:
                tokens = self.zepp_service.login(account_key, password)
            except ZeppLoginError as exc:
                logger.info("tapp login rejected for %s", mask_account(account_key))
                return self._error("login_failed", exc.user_message)
            except ZeppUpstreamError as exc:
                logger.warning("tapp login upstream error for %s", mask_account(account_key))
                return self._error("upstream_error", exc.user_message)
            except Exception:
                logger.warning("tapp login unexpected error for %s", mask_account(account_key))
                return self._error("upstream_error", ZeppUpstreamError.user_message)

            if not self._persist_tokens(account_key, tokens):
                return self._server_error()
            try:
                session_token = self._create_session(account_key, myriad_user)
            except Exception:
                logger.error("create tapp session failed for %s", mask_account(account_key))
                return self._server_error()

        return self._ok(session=session_token, account=mask_account(account_key))

    def _me(self, payload: dict[str, Any], myriad_user: str) -> JSONResponse:
        session, token_hash, error = self._authenticate_session(
            payload.get("session"), myriad_user
        )
        if error is not None:
            return error
        if session is None:  # 防御性检查
            return self._invalid_session()
        account_key = session["account_key"]

        # 网页端已退出（令牌记录被删除）时，Tapp 会话同步失效并清理。
        try:
            still_stored = self.store.exists(account_key)
        except Exception:
            logger.error("check tapp token record failed for %s", mask_account(account_key))
            return self._invalid_session()
        if not still_stored:
            self._delete_session_quietly(token_hash)
            return self._invalid_session()
        return self._ok(account=mask_account(account_key))

    def _step(self, payload: dict[str, Any], myriad_user: str) -> JSONResponse:
        step = payload.get("step")
        # strict：只接受 JSON 整数（bool 是 int 子类，必须排除）。
        if type(step) is not int or not MIN_STEP <= step <= MAX_STEP:
            return self._invalid_request()

        session, token_hash, error = self._authenticate_session(
            payload.get("session"), myriad_user
        )
        if error is not None:
            return error
        if session is None:  # 防御性检查
            return self._invalid_session()
        account_key = session["account_key"]

        lock = self.account_locks.get(account_key)
        with lock:
            try:
                encrypted = self.store.load(account_key)
            except Exception:
                logger.error("tapp load tokens failed for %s", mask_account(account_key))
                return self._invalid_session()
            if not encrypted:
                self._delete_session_quietly(token_hash)
                return self._invalid_session()

            try:
                tokens = decrypt_json(encrypted, self.settings.secret_key, aad=account_key)
            except TokenCipherError:
                logger.warning(
                    "tapp token payload unreadable for %s; removing record",
                    mask_account(account_key),
                )
                try:
                    self.store.delete(account_key)
                except Exception:
                    logger.error(
                        "delete unreadable record failed for %s", mask_account(account_key)
                    )
                self._delete_session_quietly(token_hash)
                return self._invalid_session()

            # 1) 检查并按链刷新 app_token（任一步成功立即持久化）。
            try:
                tokens, app_token, changed = self.zepp_service.ensure_app_token(tokens)
            except ZeppSessionExpiredError:
                self._delete_session_quietly(token_hash)
                return self._invalid_session()
            except ZeppUpstreamError as exc:
                return self._error("upstream_error", exc.user_message)
            except Exception:
                logger.warning(
                    "unexpected token refresh error for %s", mask_account(account_key)
                )
                return self._error("upstream_error", "修改步数失败，请稍后重试")
            if changed and not self._persist_tokens(account_key, tokens):
                return self._error("upstream_error", "修改步数失败，请稍后重试")

            user_id = tokens.get("user_id")
            if not user_id:
                self._delete_session_quietly(token_hash)
                return self._invalid_session()

            # 2) 查询并缓存已绑定设备 ID。
            try:
                tokens, bound_device_id, bound_changed = (
                    self.zepp_service.ensure_bound_device_id(tokens, app_token)
                )
            except Exception:
                logger.warning(
                    "unexpected device lookup error for %s", mask_account(account_key)
                )
                bound_device_id, bound_changed = None, False
            if bound_changed and not self._persist_tokens(account_key, tokens):
                return self._error("upstream_error", "修改步数失败，请稍后重试")

            # 3) 提交步数。
            try:
                self.zepp_service.post_step(step, app_token, user_id, bound_device_id)
            except ZeppStepError as exc:
                return self._error("upstream_error", exc.user_message)
            except ZeppUpstreamError as exc:
                return self._error("upstream_error", exc.user_message)
            except Exception:
                logger.warning(
                    "unexpected post step error for %s", mask_account(account_key)
                )
                return self._error("upstream_error", "修改步数失败，请稍后重试")

        return self._ok(step=step, message="修改成功")

    def _logout(self, payload: dict[str, Any], myriad_user: str) -> JSONResponse:
        raw_session = payload.get("session")
        if (
            not isinstance(raw_session, str)
            or not raw_session.strip()
            or len(raw_session) > MAX_SESSION_TOKEN_LENGTH
        ):
            return self._invalid_request()

        token_hash = hash_session_token(raw_session)
        try:
            session = self.store.get_tapp_session(token_hash)
        except Exception:
            logger.error("load tapp session failed")
            return self._server_error()
        if session is None:
            # 幂等：未知/已删除的会话也返回成功，且不触碰任何账号令牌。
            return self._ok()
        if session.get("myriad_user") != myriad_user:
            # 先验证归属：跨用户请求不删除对方会话/令牌，也不操作过期记录。
            logger.warning("tapp logout owner mismatch")
            return self._invalid_session()
        if _is_expired(session.get("expires_at", "")):
            # 已过期无法确认登出意图：只清理自己的过期会话，不删除共享的 Zepp 令牌。
            self._delete_session_quietly(token_hash)
            return self._ok()
        account_key = session.get("account_key")
        if not isinstance(account_key, str) or not account_key:
            self._delete_session_quietly(token_hash)
            return self._ok()

        # 与网页 /api/logout 一致：删除该账号已保存的 Zepp 令牌，再删除本会话。
        lock = self.account_locks.get(account_key)
        with lock:
            try:
                self.store.delete(account_key)
            except Exception:
                logger.error("tapp delete tokens failed for %s", mask_account(account_key))
                return self._error("server_error", "退出登录失败，请稍后重试")
            self._delete_session_quietly(token_hash)
        return self._ok()
