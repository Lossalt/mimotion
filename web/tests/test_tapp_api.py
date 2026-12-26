"""Myriad Tapp RPC API：共享 key、会话、限流、步数流程与密钥文件。"""

from __future__ import annotations

import base64
import hashlib
import logging
import sqlite3
import stat
from datetime import datetime, timedelta, timezone

import pytest

from web import tapp_api
from web.config import (
    ConfigError,
    TAPP_API_KEY_FILENAME,
    load_or_create_tapp_api_key,
    load_settings,
)
from web.security import decrypt_json

ACCOUNT = "13800138000"
ACCOUNT_KEY = "+8613800138000"
PASSWORD = "S3cret-password-!@#"
MYRIAD_USER = "myriad-user-1"
OTHER_USER = "myriad-user-2"
ACCESS_TOKEN = "access-token-SECRET-111"
LOGIN_TOKEN = "login-token-SECRET-222"
APP_TOKEN = "app-token-SECRET-333"
USER_ID = "user-SECRET-444"
BOUND_DEVICE = "bound-device-SECRET-555"

KEY_B64 = base64.b64encode(bytes(range(32))).decode("ascii")
SESSION_SECRET = "test-session-secret-0123456789abcdef"
INVALID_REQUEST = {"ok": False, "code": "invalid_request", "message": "请求不合法"}
INVALID_SESSION = {
    "ok": False,
    "code": "invalid_session",
    "message": "登录已失效，请重新登录",
}
RATE_LIMITED = {"ok": False, "code": "rate_limited", "message": "操作过于频繁，请稍后再试"}
UNAUTHORIZED = {"ok": False, "code": "unauthorized", "message": "Tapp API 凭据未配置或无效"}


def rpc(
    client,
    payload,
    *,
    user=MYRIAD_USER,
    key=None,
    omit_key: bool = False,
    omit_user: bool = False,
    extra_headers: dict[str, str] | None = None,
):
    headers: dict[str, str] = {}
    if not omit_key:
        headers["X-Mimotion-Key"] = client.app.state.tapp_api_key if key is None else key
    if not omit_user:
        headers["X-Myriad-User"] = user
    if extra_headers:
        headers.update(extra_headers)
    return client.post("/api/tapp/rpc", json=payload, headers=headers)


def rpc_raw(client, raw: bytes):
    return client.post(
        "/api/tapp/rpc",
        content=raw,
        headers={
            "X-Mimotion-Key": client.app.state.tapp_api_key,
            "X-Myriad-User": MYRIAD_USER,
        },
    )


def login_session(
    client,
    *,
    user: str = MYRIAD_USER,
    account: str = ACCOUNT,
    password: str = PASSWORD,
) -> str:
    response = rpc(client, {"action": "login", "account": account, "password": password}, user=user)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("ok") is True, body
    token = body["session"]
    assert isinstance(token, str) and token
    return token


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_row(client, token: str):
    return client.app.state.store.get_tapp_session(token_hash(token))


def db_files(client):
    db_path = client.app.state.settings.db_path
    return list(db_path.parent.glob(db_path.name + "*"))


def stored_tokens(client) -> dict:
    encrypted = client.app.state.store.load(ACCOUNT_KEY)
    assert encrypted
    return decrypt_json(
        encrypted, client.app.state.settings.secret_key, aad=ACCOUNT_KEY
    )


def step_calls(helper) -> list:
    return [call for call in helper.calls if call[0] == "post_fake_brand_data"]


# ---------------------------------------------------------------------------
# 共享 key 文件与配置
# ---------------------------------------------------------------------------
def test_tapp_key_file_generated_with_0600_and_reused(tmp_path, caplog) -> None:
    env = {
        "WEB_SECRET_KEY": KEY_B64,
        "WEB_SESSION_SECRET": SESSION_SECRET,
        "WEB_DB_PATH": str(tmp_path / "mimotion.db"),
    }
    with caplog.at_level(logging.DEBUG):
        settings = load_settings(env=env)
    key_path = tmp_path / TAPP_API_KEY_FILENAME
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    stored = key_path.read_text(encoding="utf-8").strip()
    assert stored == settings.tapp_api_key
    assert len(stored) >= 40
    assert stored not in caplog.text
    assert "tapp_api_key=" not in repr(settings)
    assert stored not in repr(settings)

    # 第二次加载读取同一个 key，不重新生成。
    again = load_settings(env=env)
    assert again.tapp_api_key == stored
    assert key_path.read_text(encoding="utf-8").strip() == stored


def test_tapp_key_env_takes_precedence_over_file(tmp_path) -> None:
    env = {
        "WEB_SECRET_KEY": KEY_B64,
        "WEB_SESSION_SECRET": SESSION_SECRET,
        "WEB_DB_PATH": str(tmp_path / "mimotion.db"),
        "WEB_TAPP_API_KEY": "  env-key-123  ",
    }
    settings = load_settings(env=env)
    assert settings.tapp_api_key == "env-key-123"
    assert not (tmp_path / TAPP_API_KEY_FILENAME).exists()


def test_existing_tapp_key_file_is_read_and_trimmed(tmp_path) -> None:
    key_path = tmp_path / TAPP_API_KEY_FILENAME
    key_path.write_text("  existing-key-abc  \n", encoding="utf-8")
    key_path.chmod(0o640)
    settings = load_settings(
        env={
            "WEB_SECRET_KEY": KEY_B64,
            "WEB_SESSION_SECRET": SESSION_SECRET,
            "WEB_DB_PATH": str(tmp_path / "mimotion.db"),
        }
    )
    assert settings.tapp_api_key == "existing-key-abc"
    assert settings.tapp_api_key_path == key_path
    # 已存在的文件只读取，不覆盖。
    assert key_path.read_text(encoding="utf-8") == "  existing-key-abc  \n"


def test_empty_tapp_key_file_is_rejected(tmp_path) -> None:
    key_path = tmp_path / TAPP_API_KEY_FILENAME
    key_path.write_text("\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_settings(
            env={
                "WEB_SECRET_KEY": KEY_B64,
                "WEB_SESSION_SECRET": SESSION_SECRET,
                "WEB_DB_PATH": str(tmp_path / "mimotion.db"),
            }
        )
    assert "tapp_api.key" in str(excinfo.value)


def test_load_or_create_key_returns_existing(tmp_path) -> None:
    key_path = tmp_path / "nested" / TAPP_API_KEY_FILENAME
    first = load_or_create_tapp_api_key(key_path)
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert load_or_create_tapp_api_key(key_path) == first


def test_create_app_generates_key_file_beside_db(settings, make_client) -> None:
    client = make_client()
    key_path = settings.db_path.parent / TAPP_API_KEY_FILENAME
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert client.app.state.tapp_api_key == key_path.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# 凭据校验与基础安全头
# ---------------------------------------------------------------------------
def test_missing_or_wrong_key_and_missing_user_are_unauthorized(client, helper) -> None:
    cases = [
        {"action": "login", "account": ACCOUNT, "password": PASSWORD},
    ]
    for payload in cases:
        responses = [
            rpc(client, payload, omit_key=True),
            rpc(client, payload, key="wrong-key"),
            rpc(client, payload, key=""),
            rpc(client, payload, omit_user=True),
            rpc(client, payload, user="   "),
        ]
        for response in responses:
            assert response.status_code == 200
            assert response.json() == UNAUTHORIZED
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["Pragma"] == "no-cache"
            assert response.headers["X-Frame-Options"] == "DENY"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["Content-Security-Policy"].startswith("default-src 'self'")
            assert "access-control-allow-origin" not in response.headers
    # 未执行任何 action：没有调用 Zepp，没有写入令牌或会话。
    assert helper.calls == []
    assert client.app.state.store.exists(ACCOUNT_KEY) is False
    with sqlite3.connect(client.app.state.settings.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tapp_sessions").fetchone()[0] == 0


def test_origin_guard_still_applies_and_no_cors_added(client) -> None:
    response = rpc(
        client,
        {"action": "me", "session": "not-a-session"},
        extra_headers={"Origin": "https://evil.example"},
    )
    # 与现有 security_guard 行为一致：带不同源 Origin 的 POST 被拒绝。
    assert response.status_code == 403
    assert response.json() == {"detail": "跨站请求被拒绝"}

    # 不带 Origin（Myriad 宿主）可通过，且不添加任何 CORS 响应头。
    response = rpc(client, {"action": "me", "session": "not-a-session"})
    assert response.status_code == 200
    assert response.json() == INVALID_SESSION
    assert "access-control-allow-origin" not in response.headers
    assert response.headers["Cache-Control"] == "no-store"


# ---------------------------------------------------------------------------
# 登录 / me / step / logout 全流程
# ---------------------------------------------------------------------------
def test_login_me_step_logout_flow(client, helper) -> None:
    login = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
    assert login.status_code == 200
    body = login.json()
    assert body["ok"] is True
    assert body["account"] == "138****8000"
    session = body["session"]
    assert isinstance(session, str) and len(session) >= 32
    assert PASSWORD not in login.text
    for token in (ACCESS_TOKEN, LOGIN_TOKEN, APP_TOKEN, USER_ID):
        assert token not in login.text
    assert login.headers["Cache-Control"] == "no-store"

    # 上游调用沿用现有登录参数（归一化账号、原始密码）。
    assert helper.calls[0] == ("login_access_token", ACCOUNT_KEY, PASSWORD)
    assert helper.calls[1][0] == "grant_login_tokens"
    assert helper.calls[1][1] == ACCESS_TOKEN
    assert helper.calls[1][3] is True

    # 数据库只存会话 token 的 SHA-256 哈希与 7 天 TTL。
    row = session_row(client, session)
    assert row is not None
    assert row["account_key"] == ACCOUNT_KEY
    assert row["myriad_user"] == MYRIAD_USER
    created = datetime.fromisoformat(row["created_at"])
    expires = datetime.fromisoformat(row["expires_at"])
    assert expires - created == timedelta(days=7)
    with sqlite3.connect(client.app.state.settings.db_path) as conn:
        columns = [r[1] for r in conn.execute("PRAGMA table_info(tapp_sessions)")]
    assert columns == ["token_hash", "account_key", "myriad_user", "created_at", "expires_at"]

    # 数据库文件不含密码、会话 token 原文或明文 Zepp 令牌。
    for db_file in db_files(client):
        raw = db_file.read_bytes()
        for secret in (
            PASSWORD,
            session,
            ACCESS_TOKEN,
            LOGIN_TOKEN,
            APP_TOKEN,
            USER_ID,
        ):
            assert secret.encode() not in raw

    me = rpc(client, {"action": "me", "session": session})
    assert me.status_code == 200
    assert me.json() == {"ok": True, "account": "138****8000"}

    helper.calls.clear()
    step = rpc(client, {"action": "step", "session": session, "step": 20000})
    assert step.status_code == 200
    assert step.json() == {"ok": True, "step": 20000, "message": "修改成功"}
    assert helper.calls == [
        ("check_app_token", APP_TOKEN),
        ("get_user_device_id", APP_TOKEN, USER_ID),
        ("post_fake_brand_data", "20000", APP_TOKEN, USER_ID, BOUND_DEVICE),
    ]
    assert stored_tokens(client)["bound_device_id"] == BOUND_DEVICE

    logout = rpc(client, {"action": "logout", "session": session})
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}
    assert client.app.state.store.exists(ACCOUNT_KEY) is False
    assert session_row(client, session) is None

    # 退出后会话失效，并且可以重新登录拿到新会话。
    after = rpc(client, {"action": "me", "session": session})
    assert after.json() == INVALID_SESSION
    again = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
    assert again.json()["ok"] is True
    assert again.json()["session"] != session


def test_login_bad_credentials_message_and_no_leak(client, helper, caplog) -> None:
    helper.login_responses = [(None, "invalid password")]
    with caplog.at_level(logging.INFO, logger="mimotion.web"):
        response = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == "login_failed"
    assert "账号或密码错误" in body["message"]
    assert "invalid password" not in response.text
    assert PASSWORD not in response.text
    assert PASSWORD not in caplog.text
    assert ACCESS_TOKEN not in caplog.text
    assert client.app.state.store.exists(ACCOUNT_KEY) is False
    assert helper.calls == [("login_access_token", ACCOUNT_KEY, PASSWORD)]


def test_login_upstream_error_does_not_leak_details(client, helper) -> None:
    helper.login_responses = [RuntimeError("boom with secret " + PASSWORD)]
    response = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == "upstream_error"
    assert body["message"] == "Zepp 服务暂时不可用，请稍后重试"
    assert "boom" not in response.text
    assert PASSWORD not in response.text
    assert client.app.state.store.exists(ACCOUNT_KEY) is False


def test_login_invalid_account_format(client, helper) -> None:
    response = rpc(client, {"action": "login", "account": "12345", "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == "invalid_account"
    assert "手机号" in body["message"]
    assert helper.calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "login", "account": ACCOUNT, "password": ""},
        {"action": "login", "account": ACCOUNT},
        {"action": "login", "account": "", "password": "Do-Not-Echo-This-Password-123"},
        {"action": "login", "account": ACCOUNT, "password": "x" * 257},
        {"action": "login", "account": ACCOUNT, "password": PASSWORD, "unexpected": True},
        {"action": "login", "account": 13800138000, "password": PASSWORD},
        {"action": "login", "account": ACCOUNT, "password": PASSWORD, "step": 1},
    ],
)
def test_login_validation_errors_do_not_echo_password(client, helper, payload) -> None:
    secret = "Do-Not-Echo-This-Password-123"
    response = rpc(client, payload)
    assert response.status_code == 200
    assert response.json() == INVALID_REQUEST
    assert secret not in response.text
    assert PASSWORD not in response.text
    assert "password" not in response.json()
    assert helper.calls == []


# ---------------------------------------------------------------------------
# 参数校验 / 未知 action / 非法步数
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "login",
        123,
        {},
        {"action": ""},
        {"action": "nope"},
        {"action": 1},
        {"action": "me"},
        {"action": "me", "session": "x", "extra": 1},
        {"action": "logout"},
        {"action": "step"},
        {"action": "step", "session": "x"},
        {"action": "step", "session": "x", "step": 1, "extra": 1},
        {"action": "login", "account": ACCOUNT, "password": PASSWORD, "extra": 1},
    ],
)
def test_unknown_action_and_extra_fields_are_invalid_request(client, helper, payload) -> None:
    response = rpc(client, payload)
    assert response.status_code == 200
    assert response.json() == INVALID_REQUEST
    assert helper.calls == []


def test_malformed_or_oversized_json_is_invalid_request(client, helper) -> None:
    for raw in (
        b"",
        b"not json",
        b"[1, 2]",
        b'{"action":',
        b"null",
        b'"login"',
        b" " * (tapp_api.MAX_BODY_BYTES + 1),
    ):
        response = rpc_raw(client, raw)
        assert response.status_code == 200, raw[:20]
        assert response.json() == INVALID_REQUEST
        assert response.headers["Cache-Control"] == "no-store"
    assert helper.calls == []


@pytest.mark.parametrize(
    "step",
    [0, 98001, -1, 1.5, "20000", True, False, None, [], {}, 20000.0],
)
def test_step_rejects_invalid_values(client, helper, step) -> None:
    session = login_session(client)
    response = rpc(client, {"action": "step", "session": session, "step": step})
    assert response.status_code == 200, (step, response.text)
    assert response.json() == INVALID_REQUEST
    assert step_calls(helper) == []
    assert client.app.state.store.exists(ACCOUNT_KEY) is True


@pytest.mark.parametrize("step", [1, 1000, 98000])
def test_step_accepts_bounds(client, helper, step) -> None:
    session = login_session(client)
    response = rpc(client, {"action": "step", "session": session, "step": step})
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "step": step, "message": "修改成功"}
    assert step_calls(helper)[-1][1] == str(step)


def test_step_rejects_missing_and_extra_fields(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    assert rpc(client, {"action": "step", "session": session}).json() == INVALID_REQUEST
    assert (
        rpc(client, {"action": "step", "session": session, "step": 1000, "extra": 1}).json()
        == INVALID_REQUEST
    )
    assert step_calls(helper) == []


# ---------------------------------------------------------------------------
# 会话：不存在 / 过期 / 归属 / 网页退出
# ---------------------------------------------------------------------------
def test_unknown_session_is_invalid_session(client, helper) -> None:
    response = rpc(client, {"action": "me", "session": "no-such-session"})
    assert response.status_code == 200
    assert response.json() == INVALID_SESSION
    assert rpc(client, {"action": "step", "session": "no-such-session", "step": 1000}).json() == INVALID_SESSION
    assert helper.calls == []


def test_step_requires_session_argument(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    assert rpc(client, {"action": "step", "step": 1000}).json() == INVALID_REQUEST
    assert rpc(client, {"action": "me"}).json() == INVALID_REQUEST
    assert rpc(client, {"action": "step", "session": session, "step": 1000}).json()["ok"] is True
    # 未提供 session 的请求不能绕过校验访问账号令牌。
    assert len(step_calls(helper)) == 1


def test_session_ttl_and_expiry(client, helper, monkeypatch) -> None:
    clock = {"value": datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(tapp_api, "_utcnow", lambda: clock["value"])
    session = login_session(client)
    row = session_row(client, session)
    assert row is not None
    assert row["created_at"] == "2026-01-01T12:00:00+00:00"
    assert row["expires_at"] == "2026-01-08T12:00:00+00:00"

    # 尚未到期：仍然有效。
    clock["value"] = clock["value"] + timedelta(days=6, hours=23)
    assert rpc(client, {"action": "me", "session": session}).json()["ok"] is True

    # 恰好到期：失效并清理会话记录。
    clock["value"] = clock["value"] + timedelta(hours=1)
    assert rpc(client, {"action": "me", "session": session}).json() == INVALID_SESSION
    assert session_row(client, session) is None
    assert step_calls(helper) == []


def test_step_rejects_expired_session_and_cleans_it(client, helper, monkeypatch) -> None:
    clock = {"value": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    monkeypatch.setattr(tapp_api, "_utcnow", lambda: clock["value"])
    session = login_session(client)
    clock["value"] = clock["value"] + timedelta(days=8)
    response = rpc(client, {"action": "step", "session": session, "step": 1000})
    assert response.json() == INVALID_SESSION
    assert session_row(client, session) is None
    assert step_calls(helper) == []


def test_session_is_bound_to_myriad_user(client, helper) -> None:
    session = login_session(client, user=MYRIAD_USER)
    helper.calls.clear()

    assert rpc(client, {"action": "me", "session": session}, user=OTHER_USER).json() == INVALID_SESSION
    assert (
        rpc(client, {"action": "step", "session": session, "step": 1000}, user=OTHER_USER).json()
        == INVALID_SESSION
    )
    assert rpc(client, {"action": "logout", "session": session}, user=OTHER_USER).json() == INVALID_SESSION
    # 跨用户请求不删除会话和令牌，也不触发上游调用。
    assert session_row(client, session) is not None
    assert client.app.state.store.exists(ACCOUNT_KEY) is True
    assert helper.calls == []

    # 会话原主人仍然可用。
    assert rpc(client, {"action": "me", "session": session}).json() == {
        "ok": True,
        "account": "138****8000",
    }
    assert rpc(client, {"action": "step", "session": session, "step": 12345}).json()["ok"] is True


def test_me_invalidates_tapp_session_after_web_logout(client, helper) -> None:
    session = login_session(client)
    # 网页端登录再退出：删除该账号的 Zepp 令牌记录。
    web_login = client.post("/api/login", json={"account": ACCOUNT, "password": PASSWORD})
    assert web_login.status_code == 200, web_login.text
    assert client.post("/api/logout").json() == {"ok": True}
    assert client.app.state.store.exists(ACCOUNT_KEY) is False

    response = rpc(client, {"action": "me", "session": session})
    assert response.json() == INVALID_SESSION
    assert session_row(client, session) is None


def test_step_missing_token_record_clears_session(client, helper) -> None:
    session = login_session(client)
    client.app.state.store.delete(ACCOUNT_KEY)
    helper.calls.clear()
    response = rpc(client, {"action": "step", "session": session, "step": 1000})
    assert response.json() == INVALID_SESSION
    assert session_row(client, session) is None
    assert step_calls(helper) == []


def test_step_tampered_token_record_is_removed(client) -> None:
    session = login_session(client)
    client.app.state.store.save(ACCOUNT_KEY, "v1:AAAA")
    response = rpc(client, {"action": "step", "session": session, "step": 1000})
    assert response.json() == INVALID_SESSION
    assert client.app.state.store.load(ACCOUNT_KEY) is None
    assert session_row(client, session) is None


# ---------------------------------------------------------------------------
# step 令牌刷新链 / 设备缓存 / 上游错误
# ---------------------------------------------------------------------------
def test_step_caches_bound_device_id(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    assert rpc(client, {"action": "step", "session": session, "step": 20000}).json()["ok"] is True
    assert stored_tokens(client)["bound_device_id"] == BOUND_DEVICE

    helper.calls.clear()
    assert rpc(client, {"action": "step", "session": session, "step": 12345}).json()["ok"] is True
    assert helper.calls == [
        ("check_app_token", APP_TOKEN),
        ("post_fake_brand_data", "12345", APP_TOKEN, USER_ID, BOUND_DEVICE),
    ]


def test_step_refreshes_app_token_and_persists(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [("app-token-REFRESHED", "ok")]

    response = rpc(client, {"action": "step", "session": session, "step": 30000})
    assert response.json()["ok"] is True
    assert ("grant_app_token", LOGIN_TOKEN) in helper.calls
    assert step_calls(helper) == [
        ("post_fake_brand_data", "30000", "app-token-REFRESHED", USER_ID, BOUND_DEVICE)
    ]
    assert stored_tokens(client)["app_token"] == "app-token-REFRESHED"


def test_step_all_refresh_paths_fail_returns_invalid_session(client, helper, caplog) -> None:
    session = login_session(client)
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [(None, "failed"), (None, "failed")]
    helper.renew_responses = [(None, "failed")]
    helper.grant_login_responses = [(None, None, None, "failed")]

    with caplog.at_level(logging.INFO, logger="mimotion.web"):
        response = rpc(client, {"action": "step", "session": session, "step": 20000})
    assert response.status_code == 200
    assert response.json() == INVALID_SESSION
    assert session_row(client, session) is None
    assert step_calls(helper) == []
    for secret in (ACCESS_TOKEN, LOGIN_TOKEN, APP_TOKEN, USER_ID, PASSWORD):
        assert secret not in response.text
        assert secret not in caplog.text
    # 与网页端一致：清掉 Tapp 会话，但保留已保存的账号令牌记录等待重新登录覆盖。
    assert client.app.state.store.exists(ACCOUNT_KEY) is True


def test_step_post_failure_is_upstream_error_without_secrets(client, helper) -> None:
    session = login_session(client)
    helper.post_responses = [
        (False, f"today already set for {APP_TOKEN} / {USER_ID} / {BOUND_DEVICE}")
    ]
    response = rpc(client, {"action": "step", "session": session, "step": 20000})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == "upstream_error"
    assert body["message"].startswith("修改步数失败：")
    for secret in (APP_TOKEN, USER_ID, BOUND_DEVICE, ACCESS_TOKEN, LOGIN_TOKEN):
        assert secret not in response.text
    assert "***" in body["message"]
    assert rpc(client, {"action": "me", "session": session}).json()["ok"] is True


def test_step_transport_error_is_upstream_error_and_keeps_session(client, helper) -> None:
    session = login_session(client)
    helper.check_responses = [RuntimeError("connection reset")]
    response = rpc(client, {"action": "step", "session": session, "step": 20000})
    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "code": "upstream_error",
        "message": "Zepp 服务暂时不可用，请稍后重试",
    }
    assert "connection reset" not in response.text
    assert step_calls(helper) == []
    assert rpc(client, {"action": "me", "session": session}).json()["ok"] is True


# ---------------------------------------------------------------------------
# logout
# ---------------------------------------------------------------------------
def test_logout_is_idempotent_and_keeps_other_account_tokens(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    first = rpc(client, {"action": "logout", "session": session})
    assert first.status_code == 200
    assert first.json() == {"ok": True}
    assert client.app.state.store.exists(ACCOUNT_KEY) is False
    assert session_row(client, session) is None

    # 重复退出 / 未知会话：幂等成功，不抛错也不触碰任何令牌。
    assert rpc(client, {"action": "logout", "session": session}).json() == {"ok": True}
    assert rpc(client, {"action": "logout", "session": "unknown-session"}).json() == {"ok": True}
    assert helper.calls == []


def test_logout_unknown_session_does_not_delete_tokens(client, helper) -> None:
    session = login_session(client)
    helper.calls.clear()
    assert rpc(client, {"action": "logout", "session": "unknown-session"}).json() == {"ok": True}
    assert client.app.state.store.exists(ACCOUNT_KEY) is True
    assert session_row(client, session) is not None
    assert helper.calls == []


def test_logout_removes_session_when_token_already_deleted(client, helper) -> None:
    session = login_session(client)
    client.app.state.store.delete(ACCOUNT_KEY)
    response = rpc(client, {"action": "logout", "session": session})
    assert response.json() == {"ok": True}
    assert session_row(client, session) is None
    assert helper.calls[-1][0] != "post_fake_brand_data"


def test_logout_rejects_foreign_session(client, helper) -> None:
    session = login_session(client, user=MYRIAD_USER)
    response = rpc(client, {"action": "logout", "session": session}, user=OTHER_USER)
    assert response.json() == INVALID_SESSION
    assert client.app.state.store.exists(ACCOUNT_KEY) is True
    assert session_row(client, session) is not None


# ---------------------------------------------------------------------------
# 限流（按 Myriad 用户、按 action）
# ---------------------------------------------------------------------------
def test_login_rate_limit_is_per_myriad_user(make_client, helper) -> None:
    client = make_client(tapp_login_rate_limit=2)
    helper.login_responses = [(None, "invalid password")] * 5

    for _ in range(2):
        response = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
        assert response.status_code == 200
        assert response.json()["ok"] is False
        assert response.json()["code"] == "login_failed"

    third = rpc(client, {"action": "login", "account": ACCOUNT, "password": PASSWORD})
    assert third.status_code == 200
    assert third.json() == RATE_LIMITED
    assert third.headers["Cache-Control"] == "no-store"
    assert third.headers["X-Frame-Options"] == "DENY"
    # 第三次在到达 Zepp 之前就被拦截。
    assert len([c for c in helper.calls if c[0] == "login_access_token"]) == 2

    # 另一个 Myriad 用户不受影响。
    other = rpc(
        client,
        {"action": "login", "account": ACCOUNT, "password": PASSWORD},
        user=OTHER_USER,
    )
    assert other.json()["code"] == "login_failed"
    assert len([c for c in helper.calls if c[0] == "login_access_token"]) == 3

    # 不破坏现有网页 /api/login 的独立按 IP 限流（这里仍是凭据错误 401，不是 429）。
    web = client.post("/api/login", json={"account": ACCOUNT, "password": PASSWORD})
    assert web.status_code == 401


def test_step_rate_limit_is_per_myriad_user(make_client, helper) -> None:
    client = make_client(tapp_step_rate_limit=2, tapp_login_rate_limit=100)
    session_a = login_session(client, user=MYRIAD_USER)
    session_b = login_session(client, user=OTHER_USER)

    assert rpc(client, {"action": "step", "session": session_a, "step": 1000}).json()["ok"] is True
    assert rpc(client, {"action": "step", "session": session_a, "step": 2000}).json()["ok"] is True
    third = rpc(client, {"action": "step", "session": session_a, "step": 3000})
    assert third.status_code == 200
    assert third.json() == RATE_LIMITED
    assert len(step_calls(helper)) == 2

    # 另一个 Myriad 用户仍有独立配额。
    other = rpc(client, {"action": "step", "session": session_b, "step": 4000}, user=OTHER_USER)
    assert other.json()["ok"] is True
    assert len(step_calls(helper)) == 3
