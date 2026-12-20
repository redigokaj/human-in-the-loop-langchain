"""Application data: orders, refunds, conversations and the approval audit log.

SQLite locally, Postgres in Docker, through SQLAlchemy.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, String, Text, create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict[str, Any]: JSON}


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    customer_name: Mapped[str] = mapped_column(String(120))
    customer_email: Mapped[str] = mapped_column(String(200))
    item: Mapped[str] = mapped_column(String(200))
    amount_eur: Mapped[float] = mapped_column(Float)
    purchased_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(32), default="delivered")
    refunded_eur: Mapped[float] = mapped_column(Float, default=0.0)

    @property
    def refundable_eur(self) -> float:
        return round(self.amount_eur - self.refunded_eur, 2)


class Refund(Base):
    __tablename__ = "refunds"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))
    amount_eur: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text, default="")
    # The tool call ID: a retried or double-approved call is recognised and ignored.
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"

    thread_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class Approval(Base):
    """One paused tool call: what the agent proposed, who decided what, and when."""

    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # LangGraph interrupt ID
    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    tool_call_id: Mapped[str] = mapped_column(String(200))
    tool_name: Mapped[str] = mapped_column(String(100))
    proposed_args: Mapped[dict[str, Any]]
    description: Mapped[str] = mapped_column(Text, default="")
    allowed_decisions: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # pending | approved | edited | rejected | expired
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decision: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    executed_args: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)


class VerificationAttempt(Base):
    """Every name check against an order: evidence, and the basis for the lockout."""

    __tablename__ = "verification_attempts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    thread_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    order_id: Mapped[str] = mapped_column(String(32))
    given_name: Mapped[str] = mapped_column(String(200))
    success: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def configure(database_url: str) -> Engine:
    """(Re)create the engine. Called on startup and by tests."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        db_file = database_url.removeprefix("sqlite:///")
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(database_url, **kwargs)
    _SessionLocal = sessionmaker(_engine, expire_on_commit=False)
    Base.metadata.create_all(_engine)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database not configured; call db.configure() first.")
    return _engine


@contextmanager
def session() -> Iterator[Session]:
    if _SessionLocal is None:
        raise RuntimeError("Database not configured; call db.configure() first.")
    with _SessionLocal() as s:
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise


def seed_orders() -> None:
    """Demo orders: some small (auto), some large (review), one old, one already refunded."""
    now = utcnow()
    demo = [
        ("A-1001", "Ana Silva", "ana@example.com", "Linen cushion cover", 19.90, 5, "delivered", 0),
        ("A-1017", "Ben Carter", "ben@example.com", "Ceramic table lamp", 45.00, 12, "delivered", 0),
        ("A-1042", "Chloé Martin", "chloe@example.com", "Oak dining chair (x4)", 480.00, 9, "delivered", 0),
        ("A-1055", "Dario Rossi", "dario@example.com", "Wool area rug 200x300", 1290.00, 3, "delivered", 0),
        ("A-1063", "Emma Novak", "emma@example.com", "Bamboo bath towel set", 64.50, 41, "delivered", 0),
        ("A-1078", "Felix Wagner", "felix@example.com", "Cast iron casserole", 129.00, 2, "shipped", 0),
        ("A-1080", "Grace Lee", "grace@example.com", "Velvet armchair", 349.00, 20, "delivered", 349.00),
    ]
    with session() as s:
        if s.scalar(select(Order).limit(1)) is not None:
            return
        for oid, name, email, item, amount, days, status, refunded in demo:
            s.add(
                Order(
                    id=oid,
                    customer_name=name,
                    customer_email=email,
                    item=item,
                    amount_eur=amount,
                    purchased_at=now - timedelta(days=days),
                    status="refunded" if refunded >= amount else status,
                    refunded_eur=refunded,
                )
            )
