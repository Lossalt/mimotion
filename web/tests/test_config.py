"""环境变量配置加载与启动校验。"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from web.config import (
    ConfigError,
    DEFAULT_DB_PATH,
    DEFAULT_HOST,
    DEFAULT_PORT,
    REPO_ROOT,
    TAPP_LOGIN_RATE_LIMIT,
    TAPP_SESSION_TTL_SECONDS,
    TAPP_STEP_RATE_LIMIT,
    load_settings,
)
from web.security import parse_key

KEY_B64 = base64.b64encode(bytes(range(32))).decode("ascii")
KEY_HEX = bytes(range(32)).hex()
SESSION_SECRET = "session-secret-0123456789abcdef"


def base_env() -> dict[str, str]:
    # WEB_TAPP_API_KEY 让这些配置测试不触碰默认 data/ 目录的 tapp_api.key 文件；
    # Tapp key 的文件读取/生成在 test_tapp_api.py 中用临时目录单独验证。
    return {
        "WEB_SECRET_KEY": KEY_B64,
        "WEB_SESSION_SECRET": SESSION_SECRET,
        "WEB_TAPP_API_KEY": "test-tapp-api-key",
    }


def test_missing_secret_key_fails() -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_settings(env={"WEB_SESSION_SECRET": SESSION_SECRET})
    assert "WEB_SECRET_KEY" in str(excinfo.value)


def test_missing_session_secret_fails() -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_settings(env={"WEB_SECRET_KEY": KEY_B64})
    assert "WEB_SESSION_SECRET" in str(excinfo.value)


def test_invalid_secret_key_does_not_echo_value() -> None:
    leaked = "this-is-not-a-valid-WEB-SECRET-KEY-value-1234567890"
    with pytest.raises(ConfigError) as excinfo:
        load_settings(env={"WEB_SECRET_KEY": leaked, "WEB_SESSION_SECRET": SESSION_SECRET})
    assert leaked not in str(excinfo.value)
    assert "WEB_SECRET_KEY" in str(excinfo.value)


def test_short_session_secret_fails() -> None:
    with pytest.raises(ConfigError):
        load_settings(env={"WEB_SECRET_KEY": KEY_B64, "WEB_SESSION_SECRET": "too-short"})


def test_invalid_bool_and_port_fail() -> None:
    env = base_env()
    env["WEB_COOKIE_SECURE"] = "maybe"
    with pytest.raises(ConfigError):
        load_settings(env=env)

    env = base_env()
    env["WEB_PORT"] = "not-a-port"
    with pytest.raises(ConfigError):
        load_settings(env=env)

    env = base_env()
    env["WEB_PORT"] = "70000"
    with pytest.raises(ConfigError):
        load_settings(env=env)


def test_defaults_and_hex_key(tmp_path: Path) -> None:
    env = {
        "WEB_SECRET_KEY": KEY_HEX,
        "WEB_SESSION_SECRET": SESSION_SECRET,
        "WEB_TAPP_API_KEY": "test-tapp-api-key",
    }
    settings = load_settings(env=env)
    assert settings.secret_key == bytes(range(32))
    assert settings.session_secret == SESSION_SECRET
    assert settings.db_path == REPO_ROOT / DEFAULT_DB_PATH
    assert settings.cookie_secure is False
    assert settings.host == DEFAULT_HOST
    assert settings.port == DEFAULT_PORT
    assert settings.login_rate_limit == 5
    assert settings.step_rate_limit == 10
    assert settings.session_max_age == 30 * 24 * 60 * 60
    assert settings.tapp_api_key == "test-tapp-api-key"
    assert settings.tapp_login_rate_limit == TAPP_LOGIN_RATE_LIMIT == 5
    assert settings.tapp_step_rate_limit == TAPP_STEP_RATE_LIMIT == 20
    assert settings.tapp_session_ttl_seconds == TAPP_SESSION_TTL_SECONDS == 7 * 24 * 60 * 60


def test_explicit_values() -> None:
    env = {
        "WEB_SECRET_KEY": KEY_B64,
        "WEB_SESSION_SECRET": SESSION_SECRET,
        "WEB_TAPP_API_KEY": "test-tapp-api-key",
        "WEB_DB_PATH": "custom/dir/test.db",
        "WEB_COOKIE_SECURE": "TRUE",
        "WEB_HOST": "127.0.0.1",
        "WEB_PORT": "9000",
    }
    settings = load_settings(env=env)
    assert settings.db_path == REPO_ROOT / "custom/dir/test.db"
    assert settings.cookie_secure is True
    assert settings.host == "127.0.0.1"
    assert settings.port == 9000


def test_absolute_db_path_is_kept(tmp_path: Path) -> None:
    db_path = tmp_path / "absolute.db"
    settings = load_settings(env={**base_env(), "WEB_DB_PATH": str(db_path)})
    assert settings.db_path == db_path


def test_settings_accept_bytes_key() -> None:
    settings = load_settings(env=base_env())
    assert settings.secret_key == parse_key(KEY_B64)
