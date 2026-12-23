"""Per-transaction user scope for PostgreSQL Row Level Security (B4).

The backend always filters by `user_id` in SQL; RLS is the second layer. On
PostgreSQL the session variable `app.user_id` is set with `set_config(...,
true)` so the policy sees the identity for exactly this transaction. On SQLite
(development/tests) RLS does not exist and the helper is a no-op.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text


def is_postgresql(session: Any) -> bool:
    bind = session.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"


def apply_user_scope(session: Any, user_id: str) -> None:
    """Set `app.user_id` for the current transaction (must be inside one)."""
    if not is_postgresql(session):
        return
    value = str(user_id or "").strip()
    if not value:
        raise ValueError("app.user_id não pode ser vazio")
    session.execute(
        text("SELECT set_config('app.user_id', :user_id, true)"),
        {"user_id": value},
    )
