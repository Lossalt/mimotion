"""修改步数接口：鉴权、校验、令牌刷新链、设备缓存与错误处理。"""

from __future__ import annotations

import pytest

from web.app import SESSION_INVALID_MESSAGE
from web.security import decrypt_json

ACCOUNT_KEY = "+8613800138000"
ACCESS_TOKEN = "access-token-SECRET-111"
LOGIN_TOKEN = "login-token-SECRET-222"
APP_TOKEN = "app-token-SECRET-333"
USER_ID = "user-SECRET-444"
BOUND_DEVICE = "bound-device-SECRET-555"
PASSWORD = "S3cret-password-!@#"


def stored_tokens(client, account_key: str = ACCOUNT_KEY) -> dict:
    encrypted = client.app.state.store.load(account_key)
    assert encrypted
    return decrypt_json(
        encrypted, client.app.state.settings.secret_key, aad=account_key
    )


def step_calls(helper) -> list:
    return [call for call in helper.calls if call[0] in {"post_fake_brand_data"}]


def test_step_requires_login(client) -> None:
    response = client.post("/api/step", json={"step": 20000})
    assert response.status_code == 401
    assert response.json()["detail"] == "请先登录"


@pytest.mark.parametrize(
    "step",
    [0, 98001, -1, 1.5, "20000", True, False, None, [], {}, 20000.0],
)
def test_step_rejects_invalid_values(logged_in_client, helper, step) -> None:
    response = logged_in_client.post("/api/step", json={"step": step})
    assert response.status_code == 400, (step, response.text)
    assert response.json() == {"detail": "请求参数不合法"}
    assert step_calls(helper) == []


def test_step_rejects_missing_and_extra_fields(logged_in_client, helper) -> None:
    assert logged_in_client.post("/api/step", json={}).status_code == 400
    assert (
        logged_in_client.post("/api/step", json={"step": 1000, "extra": 1}).status_code
        == 400
    )
    assert step_calls(helper) == []


@pytest.mark.parametrize("step", [1, 1000, 98000])
def test_step_accepts_bounds(logged_in_client, helper, step) -> None:
    response = logged_in_client.post("/api/step", json={"step": step})
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "step": step, "message": "修改成功"}
    post_call = step_calls(helper)[-1]
    assert post_call[1] == str(step)


def test_step_success_uses_saved_tokens_and_caches_bound_device(logged_in_client, helper) -> None:
    helper.calls.clear()
    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "step": 20000, "message": "修改成功"}

    assert helper.calls == [
        ("check_app_token", APP_TOKEN),
        ("get_user_device_id", APP_TOKEN, USER_ID),
        ("post_fake_brand_data", "20000", APP_TOKEN, USER_ID, BOUND_DEVICE),
    ]
    assert stored_tokens(logged_in_client)["bound_device_id"] == BOUND_DEVICE

    # 第二次提交直接使用缓存的 bound_device_id，不再查询。
    helper.calls.clear()
    response = logged_in_client.post("/api/step", json={"step": 12345})
    assert response.status_code == 200, response.text
    assert helper.calls == [
        ("check_app_token", APP_TOKEN),
        ("post_fake_brand_data", "12345", APP_TOKEN, USER_ID, BOUND_DEVICE),
    ]


def test_step_refreshes_app_token_via_grant_app_token(logged_in_client, helper) -> None:
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [("app-token-REFRESHED", "ok")]

    response = logged_in_client.post("/api/step", json={"step": 30000})
    assert response.status_code == 200, response.text
    assert ("grant_app_token", LOGIN_TOKEN) in helper.calls
    assert not any(call[0] == "renew_login_token" for call in helper.calls)
    assert step_calls(helper) == [
        ("post_fake_brand_data", "30000", "app-token-REFRESHED", USER_ID, BOUND_DEVICE)
    ]
    assert stored_tokens(logged_in_client)["app_token"] == "app-token-REFRESHED"
    assert stored_tokens(logged_in_client)["login_token"] == LOGIN_TOKEN


def test_step_refreshes_app_token_after_renew_login_token(logged_in_client, helper) -> None:
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [(None, "failed"), ("app-token-AFTER-RENEW", "ok")]
    helper.renew_responses = [("login-token-RENEWED", "ok")]

    response = logged_in_client.post("/api/step", json={"step": 40000})
    assert response.status_code == 200, response.text
    assert helper.calls[:4] == [
        ("check_app_token", APP_TOKEN),
        ("grant_app_token", LOGIN_TOKEN),
        ("renew_login_token", LOGIN_TOKEN),
        ("grant_app_token", "login-token-RENEWED"),
    ]
    assert step_calls(helper) == [
        ("post_fake_brand_data", "40000", "app-token-AFTER-RENEW", USER_ID, BOUND_DEVICE)
    ]
    tokens = stored_tokens(logged_in_client)
    assert tokens["login_token"] == "login-token-RENEWED"
    assert tokens["app_token"] == "app-token-AFTER-RENEW"


def test_step_falls_back_to_access_token_relogin(logged_in_client, helper) -> None:
    original_device_id = stored_tokens(logged_in_client)["device_id"]
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [(None, "failed"), (None, "failed")]
    helper.renew_responses = [("login-token-RENEWED", "ok")]
    helper.grant_login_responses = [
        ("login-token-V2", "app-token-V2", USER_ID, "ok")
    ]

    response = logged_in_client.post("/api/step", json={"step": 50000})
    assert response.status_code == 200, response.text
    grant_login_calls = [c for c in helper.calls if c[0] == "grant_login_tokens"]
    assert grant_login_calls == [
        ("grant_login_tokens", ACCESS_TOKEN, original_device_id, True)
    ]
    assert step_calls(helper) == [
        ("post_fake_brand_data", "50000", "app-token-V2", USER_ID, BOUND_DEVICE)
    ]
    tokens = stored_tokens(logged_in_client)
    assert tokens["login_token"] == "login-token-V2"
    assert tokens["app_token"] == "app-token-V2"
    assert tokens["access_token"] == ACCESS_TOKEN


def test_step_all_refresh_paths_fail_returns_401_and_clears_session(
    logged_in_client, helper, caplog
) -> None:
    helper.calls.clear()
    helper.check_responses = [(False, "expired")]
    helper.grant_app_responses = [(None, "failed"), (None, "failed")]
    helper.renew_responses = [(None, "failed")]
    helper.grant_login_responses = [(None, None, None, "failed")]

    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 401
    assert response.json() == {"detail": SESSION_INVALID_MESSAGE}
    assert step_calls(helper) == []
    for secret in (ACCESS_TOKEN, LOGIN_TOKEN, APP_TOKEN, USER_ID):
        assert secret not in response.text
        assert secret not in caplog.text
    # 会话已清除，需要重新登录。
    assert logged_in_client.get("/api/me").status_code == 401


def test_step_transport_error_returns_502_and_keeps_session(logged_in_client, helper) -> None:
    helper.check_responses = [RuntimeError("connection reset")]

    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 502
    assert response.json()["detail"] == "Zepp 服务暂时不可用，请稍后重试"
    assert "connection reset" not in response.text
    assert step_calls(helper) == []
    assert logged_in_client.get("/api/me").status_code == 200


def test_step_post_failure_returns_502_with_sanitized_reason(logged_in_client, helper) -> None:
    helper.post_responses = [
        (False, f"today already set for {APP_TOKEN} / {USER_ID} / {BOUND_DEVICE}")
    ]

    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail.startswith("修改步数失败：")
    for secret in (APP_TOKEN, USER_ID, BOUND_DEVICE, ACCESS_TOKEN, LOGIN_TOKEN):
        assert secret not in response.text
    assert "***" in detail
    assert logged_in_client.get("/api/me").status_code == 200


def test_step_upstream_failure_without_reason_is_generic(logged_in_client, helper) -> None:
    helper.post_responses = [(False, "")]
    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 502
    assert response.json()["detail"] == "修改步数失败，请稍后重试"


def test_step_device_lookup_failure_falls_back_to_default(logged_in_client, helper) -> None:
    helper.device_responses = [RuntimeError("device list unavailable")]
    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 200, response.text
    assert step_calls(helper) == [
        ("post_fake_brand_data", "20000", APP_TOKEN, USER_ID, None)
    ]
    assert stored_tokens(logged_in_client)["bound_device_id"] is None


def test_step_tampered_ciphertext_returns_401_and_deletes_record(logged_in_client) -> None:
    store = logged_in_client.app.state.store
    store.save(ACCOUNT_KEY, "v1:AAAA")

    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 401
    assert response.json() == {"detail": SESSION_INVALID_MESSAGE}
    assert store.load(ACCOUNT_KEY) is None
    assert logged_in_client.get("/api/me").status_code == 401


def test_step_missing_record_returns_401(logged_in_client) -> None:
    logged_in_client.app.state.store.delete(ACCOUNT_KEY)
    response = logged_in_client.post("/api/step", json={"step": 20000})
    assert response.status_code == 401
    assert response.json() == {"detail": SESSION_INVALID_MESSAGE}
    assert logged_in_client.get("/api/me").status_code == 401
