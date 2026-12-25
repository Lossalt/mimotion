"""封装复用上游 ``util/zepp_helper.py`` 的登录与改步数流程。

本模块只负责调用上游函数并维护令牌字段，不读写数据库、不接触密码存储。
所有对外的错误消息都是固定文案，不透传上游响应或异常文本，避免泄漏令牌。
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from util import zepp_helper  # noqa: E402


def _now_ms() -> int:
    return int(time.time() * 1000)


def _brief(text: Any, limit: int = 120, secrets: tuple[Any, ...] = ()) -> str:
    """清理上游返回的短文本：去掉控制字符、抹掉敏感值并截断。"""
    if not isinstance(text, str):
        return ""
    cleaned = "".join(ch for ch in text if ch.isprintable()).strip()
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(str(secret), "***")
    return cleaned[:limit]


class ZeppError(Exception):
    """Zepp 流程错误的基类，``user_message`` 可直接展示给用户。"""

    user_message = "操作失败，请稍后重试"

    def __init__(self, message: str | None = None):
        self.user_message = message or type(self).user_message
        super().__init__(self.user_message)


class ZeppLoginError(ZeppError):
    user_message = "账号或密码错误，或登录被风控限制，请稍后重试"


class ZeppSessionExpiredError(ZeppError):
    user_message = "登录状态已失效，请重新登录"


class ZeppUpstreamError(ZeppError):
    user_message = "Zepp 服务暂时不可用，请稍后重试"


class ZeppStepError(ZeppError):
    user_message = "修改步数失败，请稍后重试"


class ZeppService:
    """对 ``util.zepp_helper`` 的薄封装，便于在测试中注入/替换 helper。"""

    def __init__(self, helper: Any = None):
        self.helper = helper if helper is not None else zepp_helper

    def login(self, account: str, password: str) -> dict[str, Any]:
        """账号密码登录，返回待加密保存的令牌负载（不包含密码）。"""
        try:
            access_token, _msg = self.helper.login_access_token(account, password)
        except Exception:
            # 不记录、不透传异常文本（可能包含 traceback / URL）。
            raise ZeppUpstreamError() from None
        if not access_token:
            raise ZeppLoginError()

        device_id = str(uuid.uuid4())
        is_phone = account.startswith("+86")
        try:
            login_token, app_token, user_id, _msg = self.helper.grant_login_tokens(
                access_token, device_id, is_phone
            )
        except Exception:
            raise ZeppUpstreamError() from None
        if not (login_token and app_token and user_id):
            raise ZeppLoginError("登录失败，请检查账号密码或稍后重试")

        now = _now_ms()
        return {
            "account": account,
            "access_token": access_token,
            "login_token": login_token,
            "app_token": app_token,
            "user_id": user_id,
            "device_id": device_id,
            "is_phone": is_phone,
            "bound_device_id": None,
            "access_token_time": now,
            "login_token_time": now,
            "app_token_time": now,
        }

    def ensure_app_token(self, tokens: dict[str, Any]) -> tuple[dict[str, Any], str, bool]:
        """确保 app_token 可用。

        返回 ``(updated_tokens, app_token, changed)``。刷新顺序：
        ``grant_app_token(login_token)`` → ``renew_login_token`` 后再取 →
        用保存的 access_token 重新 ``grant_login_tokens``。
        全部失败时区分网络类错误（502）与登录失效（401）。
        """
        updated = dict(tokens)
        app_token = updated.get("app_token") or None
        if app_token:
            try:
                ok, _msg = self.helper.check_app_token(app_token)
            except Exception:
                raise ZeppUpstreamError() from None
            if ok:
                return updated, app_token, False

        login_token = updated.get("login_token") or None
        access_token = updated.get("access_token") or None
        transport_error = False

        def _grant_app(token: str) -> str | None:
            nonlocal transport_error
            try:
                new_app, _msg = self.helper.grant_app_token(token)
            except Exception:
                transport_error = True
                return None
            return new_app or None

        # 1) 用现有 login_token 直接换 app_token。
        if login_token:
            new_app = _grant_app(login_token)
            if new_app:
                updated["app_token"] = new_app
                updated["app_token_time"] = _now_ms()
                return updated, new_app, True

        # 2) 续期 login_token 后再换 app_token。
        if login_token:
            try:
                renewed_login, _msg = self.helper.renew_login_token(login_token)
            except Exception:
                transport_error = True
                renewed_login = None
            if renewed_login:
                updated["login_token"] = renewed_login
                updated["login_token_time"] = _now_ms()
                new_app = _grant_app(renewed_login)
                if new_app:
                    updated["app_token"] = new_app
                    updated["app_token_time"] = _now_ms()
                    return updated, new_app, True

        # 3) 用保存的 access_token 重新走客户端登录。
        if access_token:
            try:
                new_login, new_app, user_id, _msg = self.helper.grant_login_tokens(
                    access_token,
                    updated.get("device_id"),
                    bool(updated.get("is_phone")),
                )
            except Exception:
                transport_error = True
                new_login = new_app = user_id = None
            if new_login and new_app:
                now = _now_ms()
                updated["login_token"] = new_login
                updated["app_token"] = new_app
                if user_id:
                    updated["user_id"] = user_id
                updated["login_token_time"] = now
                updated["app_token_time"] = now
                return updated, new_app, True

        if transport_error:
            raise ZeppUpstreamError("无法连接 Zepp 服务，请稍后重试")
        raise ZeppSessionExpiredError()

    def ensure_bound_device_id(
        self, tokens: dict[str, Any], app_token: str
    ) -> tuple[dict[str, Any], str | None, bool]:
        """首次使用时查询并缓存账号已绑定设备 ID；查不到时回退到上游默认设备。"""
        updated = dict(tokens)
        bound = updated.get("bound_device_id") or None
        if bound:
            return updated, bound, False
        user_id = updated.get("user_id")
        if not user_id or not app_token:
            return updated, None, False
        try:
            device_id = self.helper.get_user_device_id(app_token, user_id)
        except Exception:
            device_id = None
        if device_id:
            updated["bound_device_id"] = device_id
            return updated, device_id, True
        return updated, None, False

    def post_step(
        self, step: int, app_token: str, user_id: str, bound_device_id: str | None
    ) -> str:
        """提交步数；上游返回失败时抛出 :class:`ZeppStepError`。"""
        try:
            ok, message = self.helper.post_fake_brand_data(
                str(step), app_token, user_id, device_id=bound_device_id
            )
        except Exception:
            raise ZeppUpstreamError("无法连接 Zepp 服务，请稍后重试") from None
        if not ok:
            reason = _brief(message, secrets=(app_token, user_id, bound_device_id))
            if reason and reason != "success":
                raise ZeppStepError(f"修改步数失败：{reason}")
            raise ZeppStepError()
        return _brief(message, secrets=(app_token, user_id, bound_device_id)) or "success"
