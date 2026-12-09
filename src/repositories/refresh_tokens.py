from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

Row = dict[str, Any]


def create(
    conn: psycopg.Connection,
    *,
    user_id: int,
    family_id: UUID,
    token_hash: str,
    expires_at: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO refresh_tokens (user_id, family_id, token_hash, expires_at)
        VALUES (%s, %s, %s, %s)
        """,
        (user_id, family_id, token_hash, expires_at),
    )


def get_for_update(conn: psycopg.Connection, token_hash: str) -> Row | None:
    """ردیف توکن را قفل می‌کند تا دو درخواست همزمان با یک توکن هم‌زمان چرخش نکنند."""
    return conn.execute(
        """
        SELECT id, user_id, family_id, used_at, revoked_at,
               (expires_at <= now()) AS expired
        FROM refresh_tokens
        WHERE token_hash = %s
        FOR UPDATE
        """,
        (token_hash,),
    ).fetchone()


def mark_used(conn: psycopg.Connection, token_id: int) -> None:
    conn.execute("UPDATE refresh_tokens SET used_at = now() WHERE id = %s", (token_id,))


def revoke_family(conn: psycopg.Connection, family_id: UUID) -> None:
    conn.execute(
        """
        UPDATE refresh_tokens SET revoked_at = now()
        WHERE family_id = %s AND revoked_at IS NULL
        """,
        (family_id,),
    )


def get_family_id(conn: psycopg.Connection, token_hash: str) -> UUID | None:
    row = conn.execute(
        "SELECT family_id FROM refresh_tokens WHERE token_hash = %s", (token_hash,)
    ).fetchone()
    return row["family_id"] if row else None


def revoke_all_for_user(conn: psycopg.Connection, user_id: int) -> None:
    conn.execute(
        """
        UPDATE refresh_tokens SET revoked_at = now()
        WHERE user_id = %s AND revoked_at IS NULL
        """,
        (user_id,),
    )
