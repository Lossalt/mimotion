"""pytest 公共夹具。

测试不访问真实 Zepp：所有上游调用都由 ``FakeZeppHelper`` 接管。
"""

from __future__ import annotations

import base64
import dataclasses
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

# 允许从仓库根目录或 web/ 目录运行 pytest：把仓库根加入 sys.path。
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from web.app import create_app  # noqa: E402
from web.config import Settings  # noqa: E402
from web.security import parse_key  # noqa: E402
from web.zepp_service import ZeppService  # noqa: E402

TEST_SECRET_KEY = base64.b64encode(bytes(range(32))).decode("ascii")
TEST_SESSION_SECRET = "test-session-secret-0123456789abcdef"
TEST_ACCOUNT = "13800138000"
TEST_ACCOUNT_KEY = "+8613800138000"
TEST_PASSWORD = "S3cret-password-!@#"
TEST_ACCESS_TOKEN = "access-token-SECRET-111"
TEST_LOGIN_TOKEN = "login-token-SECRET-222"
TEST_APP_TOKEN = "app-token-SECRET-333"
TEST_USER_ID = "user-SECRET-444"
TEST_DEVICE_ID = "bound-device-SECRET-555"


class FakeZeppHelper:
    """记录调用并返回可编排结果的假 ``util.zepp_helper``。

    每个方法都有一个响应队列；队列里的值按调用顺序弹出。元素为异常实例时
    抛出该异常。队列为空时返回方法的默认成功值。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.login_responses: list[Any] = [(TEST_ACCESS_TOKEN, "ok")]
        self.grant_login_responses: list[Any] = [
            (TEST_LOGIN_TOKEN, TEST_APP_TOKEN, TEST_USER_ID, "ok")
        ]
        self.check_responses: list[Any] = [(True, "ok")]
        self.grant_app_responses: list[Any] = [("app-token-NEW-999", "ok")]
        self.renew_responses: list[Any] = [("login-token-RENEWED-888", "ok")]
        self.device_responses: list[Any] = [TEST_DEVICE_ID]
        self.post_responses: list[Any] = [(True, "success")]

    @staticmethod
    def _pop(queue: list[Any], default: Any) -> Any:
        if not queue:
            return default
        value = queue.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    def login_access_token(self, user: str, password: str) -> Any:
        self.calls.append(("login_access_token", user, password))
        return self._pop(self.login_responses, (TEST_ACCESS_TOKEN, "ok"))

    def grant_login_tokens(self, access_token: str, device_id: str, is_phone: bool = False) -> Any:
        self.calls.append(("grant_login_tokens", access_token, device_id, is_phone))
        return self._pop(
            self.grant_login_responses,
            (TEST_LOGIN_TOKEN, TEST_APP_TOKEN, TEST_USER_ID, "ok"),
        )

    def check_app_token(self, app_token: str) -> Any:
        self.calls.append(("check_app_token", app_token))
        return self._pop(self.check_responses, (True, "ok"))

    def grant_app_token(self, login_token: str) -> Any:
        self.calls.append(("grant_app_token", login_token))
        return self._pop(self.grant_app_responses, ("app-token-NEW-999", "ok"))

    def renew_login_token(self, login_token: str) -> Any:
        self.calls.append(("renew_login_token", login_token))
        return self._pop(self.renew_responses, ("login-token-RENEWED-888", "ok"))

    def get_user_device_id(self, app_token: str, userid: str) -> Any:
        self.calls.append(("get_user_device_id", app_token, userid))
        return self._pop(self.device_responses, TEST_DEVICE_ID)

    def post_fake_brand_data(
        self, step: str, app_token: str, userid: str, device_id: str | None = None
    ) -> Any:
        self.calls.append(("post_fake_brand_data", step, app_token, userid, device_id))
        return self._pop(self.post_responses, (True, "success"))


@pytest.fixture
def helper() -> FakeZeppHelper:
    return FakeZeppHelper()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        secret_key=parse_key(TEST_SECRET_KEY),
        session_secret=TEST_SESSION_SECRET,
        db_path=tmp_path / "mimotion.db",
        # 测试默认放大限流配额，限流专项测试自行覆盖。
        login_rate_limit=1000,
        step_rate_limit=1000,
        tapp_login_rate_limit=1000,
        tapp_step_rate_limit=1000,
    )


@pytest.fixture
def make_client(settings: Settings, helper: FakeZeppHelper):
    """返回构造 TestClient 的工厂；可用 dataclasses 字段名覆盖配置。"""

    def factory(**overrides: Any) -> TestClient:
        config = dataclasses.replace(settings, **overrides)
        app = create_app(settings=config, service=ZeppService(helper=helper))
        return TestClient(app, base_url="http://testserver")

    return factory


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def do_login():
    def _login(
        client: TestClient,
        account: str = TEST_ACCOUNT,
        password: str = TEST_PASSWORD,
    ):
        return client.post("/api/login", json={"account": account, "password": password})

    return _login


@pytest.fixture
def logged_in_client(make_client, do_login) -> TestClient:
    client = make_client()
    response = do_login(client)
    assert response.status_code == 200, response.text
    return client
