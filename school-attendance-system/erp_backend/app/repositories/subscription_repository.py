"""Repository for erp_db.school_subscriptions (ATTENDANCE and ERP scopes)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SubscriptionRow:
    id: str
    school_id: str
    subscription_scope: str
    plan_code: str
    plan_name: str
    status: str
    billing_cycle: str
    amount: Decimal
    currency: str
    starts_at: datetime
    ends_at: datetime
    grace_days: int
    grace_ends_at: datetime | None
    grace_policy: str
    auto_renew: bool
    notes: str | None


class SubscriptionRepository(BaseRepository):
    """Data access for scoped school_subscriptions."""

    _COLS = """
        id::text, school_id::text, subscription_scope, plan_code, plan_name,
        status, billing_cycle, amount, currency, starts_at, ends_at,
        grace_days, grace_ends_at, grace_policy, auto_renew, notes
    """

    def list_for_school(self, cur, school_id: str, *, scope: str | None = None) -> list[SubscriptionRow]:
        if scope:
            rows = self.fetch_all(
                cur,
                f"""
                SELECT {self._COLS}
                FROM school_subscriptions
                WHERE school_id = %s AND subscription_scope = %s
                ORDER BY starts_at DESC, created_at DESC;
                """,
                (school_id, scope),
            )
        else:
            rows = self.fetch_all(
                cur,
                f"""
                SELECT {self._COLS}
                FROM school_subscriptions
                WHERE school_id = %s
                ORDER BY subscription_scope ASC, starts_at DESC, created_at DESC;
                """,
                (school_id,),
            )
        return [self._to_row(r) for r in rows]

    def get_by_id(self, cur, school_id: str, subscription_id: str) -> SubscriptionRow | None:
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._COLS}
            FROM school_subscriptions
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, subscription_id),
        )
        return self._to_row(row) if row else None

    def get_live_for_scope(self, cur, school_id: str, scope: str) -> SubscriptionRow | None:
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._COLS}
            FROM school_subscriptions
            WHERE school_id = %s
              AND subscription_scope = %s
              AND status IN ('TRIAL', 'ACTIVE', 'GRACE')
            ORDER BY starts_at DESC
            LIMIT 1;
            """,
            (school_id, scope),
        )
        return self._to_row(row) if row else None

    def create_subscription(
        self,
        cur,
        *,
        school_id: str,
        subscription_scope: str,
        plan_code: str,
        plan_name: str,
        status: str,
        billing_cycle: str,
        amount: Decimal,
        currency: str,
        starts_at: datetime,
        ends_at: datetime,
        grace_days: int,
        grace_ends_at: datetime | None,
        grace_policy: str,
        auto_renew: bool,
        notes: str | None,
        created_by: str,
    ) -> SubscriptionRow:
        row = self.fetch_one(
            cur,
            f"""
            INSERT INTO school_subscriptions (
                school_id, subscription_scope, plan_code, plan_name, status,
                billing_cycle, amount, currency, starts_at, ends_at,
                grace_days, grace_ends_at, grace_policy, auto_renew, notes, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {self._COLS};
            """,
            (
                school_id,
                subscription_scope,
                plan_code,
                plan_name,
                status,
                billing_cycle,
                amount,
                currency,
                starts_at,
                ends_at,
                grace_days,
                grace_ends_at,
                grace_policy,
                auto_renew,
                notes,
                created_by,
            ),
        )
        return self._to_row(row)

    def update_subscription(
        self,
        cur,
        *,
        school_id: str,
        subscription_id: str,
        status: str,
        grace_policy: str,
        ends_at: datetime,
        grace_ends_at: datetime | None,
        notes: str | None,
        plan_code: str | None = None,
        plan_name: str | None = None,
        billing_cycle: str | None = None,
        amount: Decimal | None = None,
        currency: str | None = None,
        starts_at: datetime | None = None,
        grace_days: int | None = None,
        auto_renew: bool | None = None,
    ) -> SubscriptionRow | None:
        row = self.fetch_one(
            cur,
            f"""
            UPDATE school_subscriptions
            SET status = %s,
                grace_policy = %s,
                ends_at = %s,
                grace_ends_at = %s,
                notes = %s,
                plan_code = COALESCE(%s, plan_code),
                plan_name = COALESCE(%s, plan_name),
                billing_cycle = COALESCE(%s, billing_cycle),
                amount = COALESCE(%s, amount),
                currency = COALESCE(%s, currency),
                starts_at = COALESCE(%s, starts_at),
                grace_days = COALESCE(%s, grace_days),
                auto_renew = COALESCE(%s, auto_renew)
            WHERE school_id = %s AND id = %s
            RETURNING {self._COLS};
            """,
            (
                status,
                grace_policy,
                ends_at,
                grace_ends_at,
                notes,
                plan_code,
                plan_name,
                billing_cycle,
                amount,
                currency,
                starts_at,
                grace_days,
                auto_renew,
                school_id,
                subscription_id,
            ),
        )
        return self._to_row(row) if row else None

    @staticmethod
    def _to_row(row: tuple) -> SubscriptionRow:
        return SubscriptionRow(
            id=row[0],
            school_id=row[1],
            subscription_scope=row[2],
            plan_code=row[3],
            plan_name=row[4],
            status=row[5],
            billing_cycle=row[6],
            amount=row[7],
            currency=row[8],
            starts_at=row[9],
            ends_at=row[10],
            grace_days=int(row[11]),
            grace_ends_at=row[12],
            grace_policy=row[13],
            auto_renew=bool(row[14]),
            notes=row[15],
        )

