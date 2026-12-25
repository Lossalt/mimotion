"""密钥解析、AES-GCM 加解密、账号归一化与脱敏。"""

from __future__ import annotations

import base64

import pytest

from web.security import (
    InvalidAccountError,
    TokenCipherError,
    decrypt_json,
    encrypt_json,
    mask_account,
    normalize_account,
    parse_key,
)

KEY_BYTES = bytes(range(32))
AAD = "+8613800138000"
PAYLOAD = {
    "access_token": "access-token-SECRET-111",
    "login_token": "login-token-SECRET-222",
    "app_token": "app-token-SECRET-333",
    "user_id": "user-SECRET-444",
    "device_id": "device-uuid",
    "is_phone": True,
    "bound_device_id": None,
}


def test_parse_key_accepts_base64_hex_and_urlsafe() -> None:
    assert parse_key(base64.b64encode(KEY_BYTES).decode()) == KEY_BYTES
    assert parse_key(base64.urlsafe_b64encode(KEY_BYTES).decode()) == KEY_BYTES
    assert parse_key(KEY_BYTES.hex()) == KEY_BYTES
    assert parse_key("  " + KEY_BYTES.hex().upper() + "\n") == KEY_BYTES


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "short",
        base64.b64encode(b"x" * 31).decode(),
        "0" * 63,
        "z" * 64,
        "not-base64-!@#$%^&*()",
    ],
)
def test_parse_key_rejects_bad_input_without_echoing_it(raw: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        parse_key(raw)
    if raw.strip():
        assert raw.strip() not in str(excinfo.value)


def test_encrypt_decrypt_roundtrip() -> None:
    encrypted = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    assert encrypted.startswith("v1:")
    for secret in ("access-token-SECRET-111", "login-token-SECRET-222", "app-token-SECRET-333"):
        assert secret not in encrypted
    assert decrypt_json(encrypted, KEY_BYTES, aad=AAD) == PAYLOAD


def test_encrypt_uses_fresh_nonce() -> None:
    first = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    second = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    assert first != second
    assert decrypt_json(first, KEY_BYTES, aad=AAD) == PAYLOAD
    assert decrypt_json(second, KEY_BYTES, aad=AAD) == PAYLOAD


def test_ciphertext_tampering_is_detected() -> None:
    encrypted = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    raw = bytearray(base64.urlsafe_b64decode(encrypted[3:]))
    raw[-1] ^= 0x01
    tampered = "v1:" + base64.urlsafe_b64encode(bytes(raw)).decode("ascii")
    with pytest.raises(TokenCipherError):
        decrypt_json(tampered, KEY_BYTES, aad=AAD)


def test_truncated_ciphertext_is_rejected() -> None:
    encrypted = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    with pytest.raises(TokenCipherError):
        decrypt_json(encrypted[:-12], KEY_BYTES, aad=AAD)


def test_wrong_key_or_aad_is_rejected() -> None:
    encrypted = encrypt_json(PAYLOAD, KEY_BYTES, aad=AAD)
    with pytest.raises(TokenCipherError):
        decrypt_json(encrypted, bytes(range(1, 33)), aad=AAD)
    with pytest.raises(TokenCipherError):
        decrypt_json(encrypted, KEY_BYTES, aad="+8613900139000")


def test_invalid_token_format_is_rejected() -> None:
    for token in ("", "plain", "v2:abc", "v1:!!!!"):
        with pytest.raises(TokenCipherError):
            decrypt_json(token, KEY_BYTES, aad=AAD)


@pytest.mark.parametrize(
    ("raw", "expected_key", "expected_phone"),
    [
        ("13800138000", "+8613800138000", True),
        (" 138 0013 8000 ", "+8613800138000", True),
        ("138-0013-8000", "+8613800138000", True),
        ("+86 138 0013 8000", "+8613800138000", True),
        ("8613800138000", "+8613800138000", True),
        ("User@Example.COM", "user@example.com", False),
        ("  Test.User+tag@Sub.Example.cn ", "test.user+tag@sub.example.cn", False),
    ],
)
def test_normalize_account(raw: str, expected_key: str, expected_phone: bool) -> None:
    assert normalize_account(raw) == (expected_key, expected_phone)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "12345",
        "12800138000",  # 第二位不是 3-9
        "+861380013800",  # 少一位
        "+86138001380000",  # 多一位
        "user@",
        "@example.com",
        "user@example",
        "用户@example.com",
        "a" * 255,
    ],
)
def test_normalize_account_rejects_invalid(raw: str) -> None:
    with pytest.raises(InvalidAccountError):
        normalize_account(raw)


def test_mask_account() -> None:
    assert mask_account("+8613800138000") == "138****8000"
    assert mask_account("user@example.com") == "us***@example.com"
    assert mask_account("a@example.com") == "a***@example.com"
    assert mask_account("ab") == "****"
