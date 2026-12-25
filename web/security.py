"""安全相关的基础能力：密钥解析、AES-GCM 令牌加密、账号归一化与脱敏。"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
from typing import Any

from Crypto.Cipher import AES

KEY_SIZE = 32
_NONCE_SIZE = 12
_TAG_SIZE = 16
_PREFIX = "v1:"

_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_MAINLAND_MOBILE_RE = re.compile(r"^1[3-9]\d{9}$")


class TokenCipherError(Exception):
    """令牌密文无法解密（数据损坏或被篡改）。"""


class InvalidAccountError(ValueError):
    """账号格式不合法。"""


def parse_key(raw: str) -> bytes:
    """把 32 字节主密钥从 base64 / hex 文本解析为字节。

    支持标准 base64、URL-safe base64 以及 64 位 hex。错误信息绝不回显原始密钥。
    """
    value = (raw or "").strip()
    if not value:
        raise ValueError("密钥不能为空")
    if re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return bytes.fromhex(value)
    normalized = value.replace("-", "+").replace("_", "/")
    padded = normalized + "=" * (-len(normalized) % 4)
    try:
        key = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("密钥必须是 32 字节密钥的 base64 或 64 位 hex 编码") from None
    if len(key) != KEY_SIZE:
        raise ValueError("密钥长度必须为 32 字节")
    return key


def encrypt_json(payload: dict[str, Any], key: bytes, *, aad: str) -> str:
    """用 AES-256-GCM 加密 JSON 负载。

    输出格式为 ``v1:`` + URL-safe base64(nonce || tag || ciphertext)。
    ``aad`` 绑定账号标识，密文被移动到其它账号行下也无法解密。
    """
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_SIZE:
        raise ValueError("AES-GCM 密钥长度必须为 32 字节")
    plaintext = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    nonce = os.urandom(_NONCE_SIZE)
    cipher = AES.new(bytes(key), AES.MODE_GCM, nonce=nonce)
    cipher.update(aad.encode("utf-8"))
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    encoded = base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")
    return _PREFIX + encoded


def decrypt_json(token: str, key: bytes, *, aad: str) -> dict[str, Any]:
    """解密 :func:`encrypt_json` 的输出；任何校验失败都抛出 :class:`TokenCipherError`。"""
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_SIZE:
        raise TokenCipherError("令牌解密失败")
    try:
        if not isinstance(token, str) or not token.startswith(_PREFIX):
            raise TokenCipherError("令牌格式无效")
        raw = base64.urlsafe_b64decode(token[len(_PREFIX):].encode("ascii"))
        if len(raw) < _NONCE_SIZE + _TAG_SIZE + 2:
            raise TokenCipherError("令牌长度无效")
        nonce = raw[:_NONCE_SIZE]
        tag = raw[_NONCE_SIZE:_NONCE_SIZE + _TAG_SIZE]
        ciphertext = raw[_NONCE_SIZE + _TAG_SIZE:]
        cipher = AES.new(bytes(key), AES.MODE_GCM, nonce=nonce)
        cipher.update(aad.encode("utf-8"))
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        data = json.loads(plaintext.decode("utf-8"))
    except TokenCipherError:
        raise
    except Exception:
        # 不把底层的 padding / MAC / 解码异常暴露给调用方。
        raise TokenCipherError("令牌解密失败") from None
    if not isinstance(data, dict):
        raise TokenCipherError("令牌内容无效")
    return data


def normalize_account(raw: str) -> tuple[str, bool]:
    """归一化 Zepp 账号，返回 ``(account_key, is_phone)``。

    规则与上游 ``MiMotionRunner`` 兼容：邮箱保持原样（按需求转小写），
    大陆手机号统一转为 ``+86`` 开头并去掉空格/连字符。
    """
    if not isinstance(raw, str):
        raise InvalidAccountError("请输入正确的手机号或邮箱")
    account = raw.strip()
    if not account or len(account) > 254:
        raise InvalidAccountError("请输入正确的手机号或邮箱")
    if "@" in account:
        email = account.lower()
        if not _EMAIL_RE.fullmatch(email):
            raise InvalidAccountError("请输入正确的邮箱地址")
        return email, False
    compact = re.sub(r"[\s-]+", "", account)
    if compact.startswith("+86"):
        digits = compact[3:]
    elif compact.startswith("86") and len(compact) == 13:
        digits = compact[2:]
    else:
        digits = compact
    if not _MAINLAND_MOBILE_RE.fullmatch(digits):
        raise InvalidAccountError("请输入正确的 11 位大陆手机号或邮箱")
    return "+86" + digits, True


def mask_account(account: str) -> str:
    """把归一化账号转成可展示的脱敏形式。"""
    if account.startswith("+86"):
        digits = account[3:]
        if len(digits) == 11:
            return f"{digits[:3]}****{digits[-4:]}"
    if "@" in account:
        local, _, domain = account.partition("@")
        if len(local) <= 1:
            masked_local = (local[:1] or "*") + "***"
        else:
            masked_local = local[:2] + "***"
        return f"{masked_local}@{domain}"
    if len(account) <= 4:
        return "****"
    return account[:2] + "****" + account[-2:]
