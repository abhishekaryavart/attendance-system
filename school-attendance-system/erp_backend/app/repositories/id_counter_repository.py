"""Repository for school_registry, id_entity_types, and id_counters."""

from __future__ import annotations

from dataclasses import dataclass

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SchoolIdentity:
    id: str
    school_code: str
    status: str


@dataclass(frozen=True)
class EntityTypeSpec:
    entity_type: str
    default_prefix_code: str
    default_pad_length: int
    is_active: bool


@dataclass(frozen=True)
class CounterIncrementResult:
    prefix: str
    pad_length: int
    last_serial: int


class IDCounterRepository(BaseRepository):
    """Database access for centralized atomic ID generation."""

    def get_school_identity(self, cur, school_id: str) -> SchoolIdentity | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_code, status
            FROM school_registry
            WHERE id = %s;
            """,
            (school_id,),
        )
        if row is None:
            return None
        return SchoolIdentity(id=row[0], school_code=row[1], status=row[2])

    def get_entity_type_spec(self, cur, entity_type: str) -> EntityTypeSpec | None:
        row = self.fetch_one(
            cur,
            """
            SELECT entity_type, default_prefix_code, default_pad_length, is_active
            FROM id_entity_types
            WHERE entity_type = %s;
            """,
            (entity_type,),
        )
        if row is None:
            return None
        return EntityTypeSpec(
            entity_type=row[0],
            default_prefix_code=row[1],
            default_pad_length=int(row[2]),
            is_active=bool(row[3]),
        )

    def increment_counter(
        self,
        cur,
        school_id: str,
        entity_type: str,
        prefix: str,
        pad_length: int,
    ) -> CounterIncrementResult:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO id_counters (school_id, entity_type, prefix, pad_length, last_serial)
            VALUES (%s, %s, %s, %s, 1)
            ON CONFLICT (school_id, entity_type)
            DO UPDATE SET last_serial = id_counters.last_serial + 1
            RETURNING prefix, pad_length, last_serial;
            """,
            (school_id, entity_type, prefix, pad_length),
        )
        return CounterIncrementResult(
            prefix=row[0],
            pad_length=int(row[1]),
            last_serial=int(row[2]),
        )

