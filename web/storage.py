"""SQLite 令牌存储：只保存加密后的令牌 JSON，不保存密码。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account_key TEXT PRIMARY KEY,
    payload_enc TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


class TokenStore:
    """按归一化账号键读写 AES-GCM 密文。

    每次操作使用独立连接，因此可以在 FastAPI 的线程池中并发调用；
    同一账号的串行化由应用层的账号锁负责。
    """

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save(self, account_key: str, payload_enc: str) -> None:
        updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO accounts (account_key, payload_enc, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(account_key) DO UPDATE SET
                    payload_enc = excluded.payload_enc,
                    updated_at = excluded.updated_at
                """,
                (account_key, payload_enc, updated_at),
            )

    def load(self, account_key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_enc FROM accounts WHERE account_key = ?", (account_key,)
            ).fetchone()
        return row["payload_enc"] if row else None

    def exists(self, account_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM accounts WHERE account_key = ?", (account_key,)
            ).fetchone()
        return row is not None

    def delete(self, account_key: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM accounts WHERE account_key = ?", (account_key,))
        return cursor.rowcount > 0
