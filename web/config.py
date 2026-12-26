"""Web 站点配置：全部来自环境变量（可选的 web/.env 仅用于本地开发）。

应用工厂 :func:`web.app.create_app` 在每次启动时调用 :func:`load_settings`，
缺少或非法配置会直接抛错，避免带着不安全的默认密钥运行。
"""

from __future__ import annotations

import os
import secrets
import time
from dataclasses import dataclass, field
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

# Myriad Tapp RPC：共享 key 环境变量名、key 文件名、会话 TTL 与按用户的限流配额。
TAPP_API_KEY_ENV = "WEB_TAPP_API_KEY"
TAPP_API_KEY_FILENAME = "tapp_api.key"
TAPP_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
TAPP_LOGIN_RATE_LIMIT = 5
TAPP_STEP_RATE_LIMIT = 20


class ConfigError(RuntimeError):
    """配置缺失或非法。错误信息不会包含密钥原文。"""


def default_tapp_api_key_path(db_path: Path) -> Path:
    """Tapp API 共享 key 的默认位置：数据库所在目录（生产即 appdata 目录）。"""
    return db_path.parent / TAPP_API_KEY_FILENAME


def _read_tapp_api_key_file(path: Path, *, missing_ok: bool) -> str | None:
    """读取 key 文件并去除首尾空白；空文件视为错误，缺失由 ``missing_ok`` 决定。"""
    try:
        content = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        if missing_ok:
            return None
        raise ConfigError(f"配置错误：Tapp API 密钥文件不存在（{path}）") from None
    except OSError:
        raise ConfigError(f"配置错误：无法读取 Tapp API 密钥文件（{path}）") from None
    if not content:
        raise ConfigError(
            f"配置错误：Tapp API 密钥文件为空（{path}）。请删除该文件后重启以重新生成。"
        )
    return content


def load_or_create_tapp_api_key(key_path: str | Path) -> str:
    """读取 Tapp API 共享 key；不存在时生成并以 0600 权限写入。

    错误信息绝不包含 key 内容。已存在但为空的文件不会被静默覆盖，
    而是报错要求人工处理，避免应用在空 key 状态下启动。
    """
    path = Path(key_path)
    existing = _read_tapp_api_key_file(path, missing_ok=True)
    if existing is not None:
        return existing

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise ConfigError(f"配置错误：无法创建 Tapp API 密钥目录（{path.parent}）") from None

    new_key = secrets.token_urlsafe(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # 其他进程/线程抢先创建：短暂等待对方写完，再读取同一个 key。
        for _ in range(20):
            try:
                existing = _read_tapp_api_key_file(path, missing_ok=False)
            except ConfigError:
                existing = None
            if existing is not None:
                return existing
            time.sleep(0.05)
        raise ConfigError(
            f"配置错误：Tapp API 密钥文件暂不可用（{path}），请稍后重试。"
        ) from None
    except OSError:
        raise ConfigError(f"配置错误：无法写入 Tapp API 密钥文件（{path}）") from None

    write_failed = False
    try:
        os.fchmod(fd, 0o600)
        # 写入裸 key（无换行），读取时统一 strip，便于用 cat/命令替换直接使用。
        payload = new_key.encode("utf-8")
        offset = 0
        while offset < len(payload):
            offset += os.write(fd, payload[offset:])
        os.fsync(fd)
    except OSError:
        write_failed = True
    finally:
        os.close(fd)
    if write_failed:
        # 只清理本次以 O_EXCL 创建的文件，避免留下半截空 key 文件。
        try:
            path.unlink()
        except OSError:
            pass
        raise ConfigError(f"配置错误：无法生成 Tapp API 密钥文件（{path}）") from None
    return new_key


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
    # 共享 key 不进 repr，避免被意外写进日志/报错。
    tapp_api_key: str = field(default="", repr=False)
    tapp_api_key_path: Path | None = None
    tapp_session_ttl_seconds: int = TAPP_SESSION_TTL_SECONDS
    tapp_login_rate_limit: int = TAPP_LOGIN_RATE_LIMIT
    tapp_step_rate_limit: int = TAPP_STEP_RATE_LIMIT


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

    cookie_secure = _parse_bool(env.get("WEB_COOKIE_SECURE", ""), name="WEB_COOKIE_SECURE")
    host = (env.get("WEB_HOST", "") or DEFAULT_HOST).strip() or DEFAULT_HOST
    db_path = _resolve_db_path(env.get("WEB_DB_PATH", "") or DEFAULT_DB_PATH)

    # Tapp 共享 key：优先环境变量；否则读取/生成数据库目录下的 tapp_api.key。
    # 生成文件权限 0600；错误信息不包含 key 内容。
    tapp_key_path = default_tapp_api_key_path(db_path)
    tapp_api_key = (env.get(TAPP_API_KEY_ENV, "") or "").strip()
    if not tapp_api_key:
        tapp_api_key = load_or_create_tapp_api_key(tapp_key_path)

    return Settings(
        secret_key=secret_key,
        session_secret=session_secret,
        db_path=db_path,
        cookie_secure=cookie_secure,
        host=host,
        port=port,
        tapp_api_key=tapp_api_key,
        tapp_api_key_path=tapp_key_path,
    )


def resolve_tapp_api_key(settings: Settings) -> str:
    """取本次运行使用的共享 key；直接构造的 ``Settings`` 缺 key 时读取/生成文件。"""
    if settings.tapp_api_key:
        return settings.tapp_api_key
    key_path = settings.tapp_api_key_path or default_tapp_api_key_path(settings.db_path)
    return load_or_create_tapp_api_key(key_path)
