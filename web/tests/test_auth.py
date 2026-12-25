"""登录 / 会话 / 登出与敏感数据不落明文。"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from pathlib import Path

from itsdangerous import BadSignature, TimestampSigner

from web.config import SESSION_COOKIE_NAME
from web.security import decrypt_json

ACCOUNT = "13800138000"
ACCOUNT_KEY = "+8613800138000"
PASSWORD = "S3cret-password-!@#"
ACCESS_TOKEN = "access-token-SECRET-111"
LOGIN_TOKEN = "login-token-SECRET-222"
APP_TOKEN = "app-token-SECRET-333"
USER_ID = "user-SECRET-444"


def decode_session_cookie(cookie: str, secret: str) -> dict:
    """解出 Starlette SessionMiddleware 写入的会话数据（仅测试使用）。"""
    for salt in ("starlette.sessions", None):
        signer = TimestampSigner(secret, salt=salt) if salt else TimestampSigner(secret)
        try:
            payload = signer.unsign(cookie)
        except BadSignature:
            continue
        padded = payload + b"=" * (-len(payload) % 4)
        for decoder in (base64.urlsafe_b64decode, base64.b64decode):
            try:
                decoded = decoder(padded)
                return json.loads(decoded)
            except Exception:
                continue
    raise AssertionError("无法解码会话 Cookie")


def test_me_requires_login(client) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["detail"]
    assert response.headers["Cache-Control"] == "no-store"


def test_login_validation_errors_do_not_echo_password(client, helper) -> None:
    secret = "Do-Not-Echo-This-Password-123"
    for payload in (
        {"account": ACCOUNT, "password": ""},
        {"account": ACCOUNT},
        {"account": "", "password": secret},
        {"account": ACCOUNT, "password": "x" * 257},
        {"account": ACCOUNT, "password": secret, "unexpected": True},
        {"account": 13800138000, "password": secret},
    ):
        response = client.post("/api/login", json=payload)
        assert response.status_code == 400, (payload, response.text)
        assert secret not in response.text
        assert "password" not in response.json()
    assert helper.calls == []


def test_login_success_stores_only_encrypted_tokens(client, helper, do_login) -> None:
    response = do_login(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"authenticated": True, "account": "138****8000"}

    # 上游调用参数：归一化账号、原始密码、5 段式参数。
    calls = helper.calls
    assert calls[0] == ("login_access_token", ACCOUNT_KEY, PASSWORD)
    grant_call = calls[1]
    assert grant_call[0] == "grant_login_tokens"
    assert grant_call[1] == ACCESS_TOKEN
    assert grant_call[3] is True  # 手机号
    assert uuid.UUID(grant_call[2])  # 每次登录新生成 uuid4 device_id

    # Cookie 与会话：会话里只有账号键与登录时间，没有令牌。
    set_cookie = response.headers["set-cookie"]
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "max-age=2592000" in set_cookie.lower()
    assert "secure" not in set_cookie.lower()
    cookie_value = client.cookies.get(SESSION_COOKIE_NAME)
    assert cookie_value
    session = decode_session_cookie(cookie_value, client.app.state.settings.session_secret)
    assert session["account"] == ACCOUNT_KEY
    assert set(session) <= {"account", "login_at"}
    for token in (ACCESS_TOKEN, LOGIN_TOKEN, APP_TOKEN, USER_ID, PASSWORD):
        assert token not in cookie_value
        assert token not in json.dumps(session)

    # 数据库只存 AES-GCM 密文，且不含密码字段/明文。
    store = client.app.state.store
    encrypted = store.load(ACCOUNT_KEY)
    assert encrypted and encrypted.startswith("v1:")
    settings = client.app.state.settings
    tokens = decrypt_json(encrypted, settings.secret_key, aad=ACCOUNT_KEY)
    assert tokens["access_token"] == ACCESS_TOKEN
    assert tokens["login_token"] == LOGIN_TOKEN
    assert tokens["app_token"] == APP_TOKEN
    assert tokens["user_id"] == USER_ID
    assert tokens["is_phone"] is True
    assert tokens["account"] == ACCOUNT_KEY
    assert "password" not in tokens
    assert uuid.UUID(tokens["device_id"])

    for db_file in settings.db_path.parent.glob(settings.db_path.name + "*"):
        raw = db_file.read_bytes()
        for secret in (ACCESS_TOKEN, LOGIN_TOKEN, APP_TOKEN, USER_ID, PASSWORD):
            assert secret.encode() not in raw


def test_login_email_is_normalized_and_masked(client, helper, do_login) -> None:
    response = do_login(client, account="User@Example.COM")
    assert response.status_code == 200, response.text
    assert response.json()["account"] == "us***@example.com"
    assert helper.calls[0] == ("login_access_token", "user@example.com", PASSWORD)
    assert helper.calls[1][3] is False
    store = client.app.state.store
    encrypted = store.load("user@example.com")
    tokens = decrypt_json(encrypted, client.app.state.settings.secret_key, aad="user@example.com")
    assert tokens["is_phone"] is False


def test_login_invalid_account_returns_400(client, helper) -> None:
    response = client.post(
        "/api/login", json={"account": "12345", "password": PASSWORD}
    )
    assert response.status_code == 400
    assert "手机号" in response.json()["detail"]
    assert helper.calls == []


def test_login_bad_credentials_returns_401(client, helper, do_login, caplog) -> None:
    helper.login_responses = [(None, "invalid password")]
    with caplog.at_level(logging.INFO, logger="mimotion.web"):
        response = do_login(client)
    assert response.status_code == 401
    detail = response.json()["detail"]
    assert "账号或密码错误" in detail
    assert "invalid password" not in detail
    assert PASSWORD not in response.text
    assert "mimotion_session" not in response.headers.get("set-cookie", "")
    assert client.app.state.store.load(ACCOUNT_KEY) is None
    assert helper.calls == [("login_access_token", ACCOUNT_KEY, PASSWORD)]
    assert PASSWORD not in caplog.text
    assert ACCESS_TOKEN not in caplog.text


def test_login_upstream_exception_returns_502_without_details(client, helper, do_login) -> None:
    helper.login_responses = [RuntimeError("boom with secret " + PASSWORD)]
    response = do_login(client)
    assert response.status_code == 502
    assert PASSWORD not in response.text
    assert "boom" not in response.text
    assert client.app.state.store.load(ACCOUNT_KEY) is None


def test_each_login_uses_new_device_id(make_client, helper, do_login) -> None:
    client = make_client()
    assert do_login(client).status_code == 200
    first_device = helper.calls[1][2]
    # 第二次登录会覆盖令牌记录，但 device_id 必须是新的。
    assert do_login(client).status_code == 200
    grant_calls = [call for call in helper.calls if call[0] == "grant_login_tokens"]
    assert len(grant_calls) == 2
    assert grant_calls[0][2] != grant_calls[1][2]
    assert uuid.UUID(first_device)


def test_me_returns_masked_account(logged_in_client) -> None:
    response = logged_in_client.get("/api/me")
    assert response.status_code == 200
    assert response.json() == {"authenticated": True, "account": "138****8000"}
    assert response.headers["Cache-Control"] == "no-store"


def test_logout_deletes_token_and_session(logged_in_client, helper) -> None:
    store = logged_in_client.app.state.store
    assert store.exists(ACCOUNT_KEY)
    response = logged_in_client.post("/api/logout")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert store.exists(ACCOUNT_KEY) is False
    assert logged_in_client.get("/api/me").status_code == 401
    # 幂等：再次登出也返回 ok。
    assert logged_in_client.post("/api/logout").status_code == 200


def test_logout_csrf_origin_is_rejected_and_keeps_tokens(logged_in_client) -> None:
    store = logged_in_client.app.state.store
    response = logged_in_client.post("/api/logout", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403
    assert response.json()["detail"] == "跨站请求被拒绝"
    assert store.exists(ACCOUNT_KEY)
    assert logged_in_client.get("/api/me").status_code == 200


def test_cookie_secure_flag_is_configurable(make_client, do_login) -> None:
    client = make_client(cookie_secure=True)
    response = do_login(client)
    assert response.status_code == 200, response.text
    assert "secure" in response.headers["set-cookie"].lower()

    client = make_client(cookie_secure=False)
    response = do_login(client)
    assert "secure" not in response.headers["set-cookie"].lower()


def test_me_clears_session_when_token_record_is_missing(logged_in_client) -> None:
    store = logged_in_client.app.state.store
    store.delete(ACCOUNT_KEY)
    response = logged_in_client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "未登录"
    # 会话已被清空；重新请求仍为 401。
    assert logged_in_client.get("/api/me").status_code == 401
