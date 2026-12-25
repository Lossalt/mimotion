"""Web 站点配置：全部来自环境变量（可选的 web/.env 仅用于本地开发）。

应用工厂 :func:`web.app.create_app` 在每次启动时调用 :func:`load_settings`，
缺少或非法配置会直接抛错，避免带着不安全的默认密钥运行。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .security import KEY_SIZE, parse_key

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent

DEFAULT_DB_PATH = "data/mimotion.db"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8788
SESSION_COOKIE_NAME = "mimotion_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
LOGIN_RATE_LIMIT = 5
STEP_RATE_LIMIT = 10
RATE_WINDOW_SECONDS = 60


class ConfigError(RuntimeError):
    """配置缺失或非法。错误信息不会包含密钥原文。"""


@dataclass(frozen=True)
class Settings:
    """运行所需的全部配置。测试可直接构造，无需环境变量。"""

    secret_key: bytes
    session_secret: str
    db_path: Path
    cookie_secure: bool = False
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    login_rate_limit: int = LOGIN_RATE_LIMIT
    step_rate_limit: int = STEP_RATE_LIMIT
    rate_window_seconds: int = RATE_WINDOW_SECONDS
    session_max_age: int = SESSION_MAX_AGE_SECONDS


def _read_dotenv() -> None:
    """本地开发便利：加载 web/.env，但不覆盖已存在的进程环境变量。

    没有安装 python-dotenv 或没有 .env 文件时静默跳过。
    """
    dotenv_path = WEB_DIR / ".env"
    if not dotenv_path.is_file():
        return
    try:
        from dotenv import load_dotenv  # type: ignore[import-not-found]
    except Exception:
        return
    load_dotenv(dotenv_path=dotenv_path, override=False)


def _parse_bool(value: str, *, name: str) -> bool:
    normalized = (value or "").strip().lower()
    if normalized in ("", "0", "false", "no", "off"):
        return False
    if normalized in ("1", "true", "yes", "on"):
        return True
    raise ConfigError(f"配置错误：{name} 只能是 true/false")


def _resolve_db_path(raw: str) -> Path:
    value = (raw or "").strip() or DEFAULT_DB_PATH
    path = Path(value).expanduser()
    if not path.is_absolute():
        # 相对路径固定相对仓库根解析，避免受启动目录影响。
        path = REPO_ROOT / path
    return path


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """从环境变量读取并校验配置；``env`` 为空时读取进程环境（含 web/.env）。"""
    if env is None:
        _read_dotenv()
        env = os.environ

    key_raw = env.get("WEB_SECRET_KEY", "")
    if not (key_raw or "").strip():
        raise ConfigError(
            "配置错误：缺少 WEB_SECRET_KEY（32 字节 AES-GCM 密钥）。"
            "请参考 web/.env.example 生成。"
        )
    try:
        secret_key = parse_key(key_raw)
    except ValueError as exc:
        # parse_key 的报错不包含密钥内容。
        raise ConfigError(
            f"配置错误：WEB_SECRET_KEY 无效（{exc}）。请参考 web/.env.example 生成 32 字节密钥。"
        ) from None
    if len(secret_key) != KEY_SIZE:  # 防御性检查，parse_key 已保证。
        raise ConfigError("配置错误：WEB_SECRET_KEY 长度必须为 32 字节")

    session_secret = (env.get("WEB_SESSION_SECRET", "") or "").strip()
    if not session_secret:
        raise ConfigError(
            "配置错误：缺少 WEB_SESSION_SECRET（会话 Cookie 签名密钥）。"
            "请参考 web/.env.example 生成。"
        )
    if len(session_secret) < 16:
        raise ConfigError("配置错误：WEB_SESSION_SECRET 至少需要 16 个字符，建议使用 32 字节随机数")

    try:
        port = int((env.get("WEB_PORT", "") or str(DEFAULT_PORT)).strip())
    except ValueError:
        raise ConfigError("配置错误：WEB_PORT 必须是 1-65535 的整数") from None
    if not 1 <= port <= 65535:
        raise ConfigError("配置错误：WEB_PORT 必须是 1-65535 的整数")

    return Settings(
        secret_key=secret_key,
        session_secret=session_secret,
        db_path=_resolve_db_path(env.get("WEB_DB_PATH", "") or DEFAULT_DB_PATH),
        cookie_secure=_parse_bool(env.get("WEB_COOKIE_SECURE", ""), name="WEB_COOKIE_SECURE"),
        host=(env.get("WEB_HOST", "") or DEFAULT_HOST).strip() or DEFAULT_HOST,
        port=port,
    )
