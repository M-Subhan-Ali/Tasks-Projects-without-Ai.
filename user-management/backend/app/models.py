from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Role(StrEnum):
    """What an account may do. Who may do what is decided in the routers
    (require_role); this list must match ck_accounts_role below."""

    ADMIN = "admin"  # everything, including deleting users and managing webhooks
    EDITOR = "editor"  # read, create and update users
    VIEWER = "viewer"  # read users


class WebhookEvent(StrEnum):
    """The events a webhook subscription can ask for."""

    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DELETED = "user.deleted"


class OutboxStatus(StrEnum):
    """Where one webhook_outbox row is in its life. Must match ck_webhook_outbox_status."""

    PENDING = "pending"  # waiting for the worker (first try, or a retry later)
    SENT = "sent"  # the receiver answered 2xx
    FAILED = "failed"  # gave up: 6 attempts failed, or the URL is blocked (SSRF)


# Emails must be unique among ACTIVE users only. A partial unique index covers
# just the rows that match its WHERE clause, so soft-deleted rows
# (is_deleted = 1) are skipped and their email can be used again.
# SQLite stores booleans as 0/1.
ACTIVE_USER_EMAIL_INDEX = "uq_users_email_active"


class Department(Base):
    """A department. One department has many users; a user has at most one."""

    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("name", name="uq_departments_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # passive_deletes="all": deleting a department must NEVER touch its users.
    # Without it, SQLAlchemy would quietly set their department_id to NULL.
    # The service refuses (409) while active users are assigned, and the
    # repository detaches soft-deleted users explicitly before deleting.
    users: Mapped[list["User"]] = relationship(
        back_populates="department", passive_deletes="all"
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index(
            ACTIVE_USER_EMAIL_INDEX,
            "email",
            unique=True,
            sqlite_where=text("is_deleted = 0"),
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    # Not unique=True: that would also block the emails of deleted users.
    email: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(50))
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    company_name: Mapped[str] = mapped_column(String(100))
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # Nullable: users created before departments existed have none.
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("departments.id", name="fk_users_department_id"),
        index=True,
        default=None,
    )

    # Loaded lazily by default (one SELECT the first time it is used). Queries
    # that return many users must load it eagerly, or they run one extra query
    # per user (N+1): user_repository uses joinedload(User.department).
    department: Mapped[Department | None] = relationship(back_populates="users")


class Account(Base):
    """A login account. Separate from User: a User is data the app manages,
    an Account is someone who can sign in and manage it."""

    __tablename__ = "accounts"
    __table_args__ = (
        # The database itself rejects any role other than admin/editor/viewer,
        # even if a bug or a manual INSERT bypasses the Python code.
        # Changed by migrations only (0003 created it, 0006 added editor).
        CheckConstraint(
            "role IN ('admin', 'editor', 'viewer')",
            name="ck_accounts_role",
        ),
        UniqueConstraint("email", name="uq_accounts_email"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(100))
    # Never the password itself: an Argon2 hash (~100 characters).
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(
        String(20), default=Role.VIEWER.value, server_default=Role.VIEWER.value
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class WebhookSubscription(Base):
    """An external URL that wants to be told when users change."""

    __tablename__ = "webhook_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(2048))
    # A list of WebhookEvent values, e.g. ["user.created", "user.deleted"].
    events: Mapped[list[str]] = mapped_column(JSON)
    # Stored as plain text on purpose: unlike a password, the server must be able
    # to READ it to sign every request. It is returned once, at registration.
    secret: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Deleting a subscription deletes its delivery history too. The ORM does it
    # (SQLite does not enforce foreign keys unless asked to).
    deliveries: Mapped[list["WebhookDelivery"]] = relationship(
        back_populates="subscription", cascade="all, delete-orphan"
    )
    outbox: Mapped[list["WebhookOutbox"]] = relationship(
        back_populates="subscription", cascade="all, delete-orphan"
    )


class WebhookDelivery(Base):
    """One attempt to POST one event to one subscription. Retries are new rows."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey(
            "webhook_subscriptions.id",
            ondelete="CASCADE",
            name="fk_webhook_deliveries_subscription_id",
        ),
        index=True,
    )
    # Same for every attempt of one event, so retries can be grouped together.
    event_id: Mapped[str] = mapped_column(String(36))
    event: Mapped[str] = mapped_column(String(50))
    attempt: Mapped[int]
    success: Mapped[bool] = mapped_column(Boolean)
    # None when no response came back at all (timeout, connection refused).
    status_code: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(String(500))
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    subscription: Mapped[WebhookSubscription] = relationship(back_populates="deliveries")


class WebhookOutbox(Base):
    """One event that must reach one subscription: the outbox pattern.

    Written in the SAME transaction as the user change, so either both are
    saved or neither is. scripts/webhook_worker.py sends the pending rows,
    retries with backoff, and records every attempt in webhook_deliveries.
    """

    __tablename__ = "webhook_outbox"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'sent', 'failed')", name="ck_webhook_outbox_status"
        ),
        # One row per (event, subscription): an event is never queued twice
        # for the same receiver.
        UniqueConstraint("event_id", "subscription_id", name="uq_webhook_outbox_event_subscription"),
        # What the worker asks for on every poll: pending rows that are due.
        Index("ix_webhook_outbox_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey(
            "webhook_subscriptions.id",
            ondelete="CASCADE",
            name="fk_webhook_outbox_subscription_id",
        ),
        index=True,
    )
    event_id: Mapped[str] = mapped_column(String(36))
    event: Mapped[str] = mapped_column(String(50))
    # The exact JSON body, serialised once when the event happened. Every
    # attempt (and a manual resend) signs and sends these same bytes.
    payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(10), default=OutboxStatus.PENDING.value, server_default=OutboxStatus.PENDING.value
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # Pending rows are sent once this time has passed (backoff after a failure).
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Claim (lease) by one worker: while locked_until is in the future, other
    # workers skip the row. A crashed worker's claim simply runs out.
    locked_by: Mapped[str | None] = mapped_column(String(36), default=None)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    subscription: Mapped[WebhookSubscription] = relationship(back_populates="outbox")
