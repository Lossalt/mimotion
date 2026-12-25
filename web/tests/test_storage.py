"""SQLite 令牌存储。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from web.storage import TokenStore


def test_save_load_exists_delete(tmp_path: Path) -> None:
    store = TokenStore(tmp_path / "nested" / "tokens.db")
    assert store.exists("a@example.com") is False
    assert store.load("a@example.com") is None

    store.save("a@example.com", "v1:ciphertext-one")
    assert store.exists("a@example.com") is True
    assert store.load("a@example.com") == "v1:ciphertext-one"

    store.save("a@example.com", "v1:ciphertext-two")
    assert store.load("a@example.com") == "v1:ciphertext-two"

    assert store.delete("a@example.com") is True
    assert store.delete("a@example.com") is False
    assert store.load("a@example.com") is None


def test_schema_has_only_encrypted_payload_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "schema.db"
    TokenStore(db_path)
    with sqlite3.connect(db_path) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(accounts)")]
    assert columns == ["account_key", "payload_enc", "updated_at"]
    # 明确不存在密码/明文令牌列。
    for forbidden in ("password", "access_token", "login_token", "app_token", "token"):
        assert forbidden not in columns
