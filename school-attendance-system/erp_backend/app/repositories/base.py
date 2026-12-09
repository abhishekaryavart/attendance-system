"""Shared repository base helpers enforcing parameterized queries."""

from __future__ import annotations

from typing import Any


class BaseRepository:
    """Thin parameterized query helper operating on caller-owned cursors."""

    @staticmethod
    def fetch_one(cur, query: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        cur.execute(query, params)
        return cur.fetchone()

    @staticmethod
    def fetch_all(cur, query: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        cur.execute(query, params)
        return cur.fetchall()

