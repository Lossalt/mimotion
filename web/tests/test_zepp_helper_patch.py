"""对上游 util/zepp_helper.py 安全修补的回归测试（不访问网络）。"""

from __future__ import annotations

import ast
from pathlib import Path

from util import zepp_helper

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = REPO_ROOT / "util" / "zepp_helper.py"


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict:
        return self._payload


def test_every_requests_call_has_timeout() -> None:
    tree = ast.parse(HELPER_PATH.read_text(encoding="utf-8"))
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "requests"
        ):
            calls.append(node)
    assert len(calls) == 7
    for node in calls:
        keywords = {kw.arg: kw.value for kw in node.keywords}
        assert "timeout" in keywords, f"requests.{node.func.attr} 缺少 timeout"
        value = keywords["timeout"]
        assert isinstance(value, ast.Name) and value.id == "REQUEST_TIMEOUT"
    assert zepp_helper.REQUEST_TIMEOUT == 15


def test_grant_app_token_never_prints_tokens(monkeypatch, capsys) -> None:
    seen: dict = {}

    def fake_get(url, headers=None, timeout=None):
        seen["timeout"] = timeout
        return _FakeResponse(
            {
                "result": "ok",
                "error_code": 0,
                "token_info": {"app_token": "SECRET_APP_TOKEN_XYZ"},
            }
        )

    monkeypatch.setattr(zepp_helper.requests, "get", fake_get)
    app_token, error = zepp_helper.grant_app_token("SECRET_LOGIN_TOKEN_ABC")
    output = capsys.readouterr().out

    assert app_token == "SECRET_APP_TOKEN_XYZ"
    assert error is None
    assert seen["timeout"] == 15
    assert "SECRET_APP_TOKEN_XYZ" not in output
    assert "SECRET_LOGIN_TOKEN_ABC" not in output
    assert "result=ok" in output
    assert "error_code=0" in output


def test_grant_login_tokens_exception_path_never_prints_tokens(monkeypatch, capsys) -> None:
    def fake_post(url, data=None, headers=None, timeout=None):
        assert timeout == 15
        return _FakeResponse(
            {
                "result": "ok",
                "error_code": 42,
                "token_info": None,  # 触发取 login_token 时的异常
                "access_token": "SECRET_ACCESS_TOKEN_NOPE",
                "login_token": "SECRET_LOGIN_TOKEN_NOPE",
                "app_token": "SECRET_APP_TOKEN_NOPE",
            }
        )

    monkeypatch.setattr(zepp_helper.requests, "post", fake_post)
    login_token, app_token, user_id, error = zepp_helper.grant_login_tokens(
        "SECRET_ACCESS_TOKEN_INPUT", "device-id", True
    )
    output = capsys.readouterr().out

    assert login_token is None
    assert app_token is None
    assert user_id is None
    assert "提取login_token失败" in output
    assert "result=ok" in output
    assert "error_code=42" in output
    for secret in (
        "SECRET_ACCESS_TOKEN_NOPE",
        "SECRET_LOGIN_TOKEN_NOPE",
        "SECRET_APP_TOKEN_NOPE",
        "SECRET_ACCESS_TOKEN_INPUT",
    ):
        assert secret not in output


def test_grant_login_tokens_non_dict_response_does_not_crash_logging(monkeypatch, capsys) -> None:
    def fake_post(url, data=None, headers=None, timeout=None):
        return _FakeResponse(["unexpected"])  # type: ignore[arg-type]

    monkeypatch.setattr(zepp_helper.requests, "post", fake_post)
    assert zepp_helper.grant_login_tokens("SECRET_ACCESS_TOKEN_INPUT", "device-id", True) == (
        None,
        None,
        None,
        None,
    )
    output = capsys.readouterr().out
    assert "SECRET_ACCESS_TOKEN_INPUT" not in output
    assert "result=None" in output
