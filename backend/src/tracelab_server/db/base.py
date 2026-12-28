"""Declarative base and shared column helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, overload

from sqlalchemy import JSON, DateTime, MetaData
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

#: Explicit naming so Alembic autogenerate produces stable, reviewable names.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


#: JSONB on PostgreSQL, JSON elsewhere. The wire contract is identical; only the
#: index and operator support differs, which is why CI runs the suite on both.
JsonType = JSON().with_variant(JSONB(), "postgresql")


@overload
def timestamp_column(*, nullable: Literal[False] = False, **kwargs: Any) -> Mapped[datetime]: ...


@overload
def timestamp_column(*, nullable: Literal[True], **kwargs: Any) -> Mapped[datetime | None]: ...


def timestamp_column(*, nullable: bool = False, **kwargs: Any) -> Any:
    """``timestamptz`` column, typed by nullability.

    The overloads exist for mypy's sake: ``Column(nullable=True)`` assigned a
    ``None`` is legal SQLAlchemy but a type error against ``Mapped[datetime]``,
    so the nullable form must say so in its type.
    """
    return mapped_column(DateTime(timezone=True), nullable=nullable, **kwargs)
