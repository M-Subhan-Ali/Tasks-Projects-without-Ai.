"""Database access for webhook subscriptions, the outbox and delivery attempts."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.orm import Session

from app.models import OutboxStatus, WebhookDelivery, WebhookOutbox, WebhookSubscription

# How many times claim_next_outbox_row looks for another row after losing one
# to a different worker, before it gives up for this round.
CLAIM_TRIES = 5


def add_subscription(db: Session, subscription: WebhookSubscription) -> WebhookSubscription:
    db.add(subscription)
    db.commit()
    db.refresh(subscription)
    return subscription


def list_subscriptions(db: Session) -> list[WebhookSubscription]:
    return list(db.scalars(select(WebhookSubscription).order_by(WebhookSubscription.id)))


def get_subscription(db: Session, subscription_id: int) -> WebhookSubscription | None:
    return db.get(WebhookSubscription, subscription_id)


def list_subscriptions_for_event(db: Session, event: str) -> list[WebhookSubscription]:
    # `events` is a JSON list, which SQLite can't filter on portably, so the
    # filter runs in Python. Fine for the handful of subscriptions an app has.
    return [sub for sub in list_subscriptions(db) if event in sub.events]


def delete_subscription(db: Session, subscription: WebhookSubscription) -> None:
    # The relationship cascades delete its deliveries and outbox rows too.
    db.delete(subscription)
    db.commit()


def list_deliveries(db: Session, subscription_id: int, limit: int) -> list[WebhookDelivery]:
    """Newest attempt first."""
    query = (
        select(WebhookDelivery)
        .where(WebhookDelivery.subscription_id == subscription_id)
        .order_by(WebhookDelivery.id.desc())
        .limit(limit)
    )
    return list(db.scalars(query))


def get_delivery(db: Session, delivery_id: int) -> WebhookDelivery | None:
    return db.get(WebhookDelivery, delivery_id)


def event_was_delivered(db: Session, subscription_id: int, event_id: str) -> bool:
    """True if ANY attempt of this event to this webhook succeeded."""
    query = select(
        exists().where(
            WebhookDelivery.subscription_id == subscription_id,
            WebhookDelivery.event_id == event_id,
            WebhookDelivery.success.is_(True),
        )
    )
    return bool(db.scalar(query))


# --- The outbox ---------------------------------------------------------------------


def add_outbox_rows(db: Session, rows: list[WebhookOutbox]) -> None:
    """Add to the CALLER's transaction. No commit here: the rows must be saved
    together with the user change, or not at all."""
    db.add_all(rows)


def get_outbox_row(db: Session, subscription_id: int, event_id: str) -> WebhookOutbox | None:
    query = select(WebhookOutbox).where(
        WebhookOutbox.subscription_id == subscription_id, WebhookOutbox.event_id == event_id
    )
    return db.scalars(query).first()


def _is_due(now: datetime) -> ColumnElement[bool]:
    """Pending, its time has come, and no worker holds a live claim on it."""
    return and_(
        WebhookOutbox.status == OutboxStatus.PENDING.value,
        WebhookOutbox.next_attempt_at <= now,
        or_(WebhookOutbox.locked_until.is_(None), WebhookOutbox.locked_until < now),
    )


def claim_next_outbox_row(
    db: Session, worker_id: str, now: datetime, lease: timedelta
) -> WebhookOutbox | None:
    """Claim the oldest due row for this worker, or return None if none is due.

    Safe with several workers, on both databases:
    - PostgreSQL: SELECT ... FOR UPDATE SKIP LOCKED. A row another worker is
      claiming at this moment is skipped instead of waited for.
    - Both: the UPDATE repeats the "is due" condition (compare-and-set). If
      another worker claimed the row between our SELECT and our UPDATE, the
      condition no longer matches, 0 rows change, and we try the next row.
      (SQLite ignores FOR UPDATE, but lets only one transaction write at a
      time, so this UPDATE alone is enough there.)

    The claim is a lease: locked_until = now + lease. A worker that crashes
    mid-send never releases it, so it runs out and another worker retries.
    """
    for _ in range(CLAIM_TRIES):
        candidate = db.scalars(
            select(WebhookOutbox.id)
            .where(_is_due(now))
            .order_by(WebhookOutbox.next_attempt_at, WebhookOutbox.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if candidate is None:
            db.rollback()  # end the read transaction (and release any row lock)
            return None

        claimed = db.execute(
            update(WebhookOutbox)
            .where(WebhookOutbox.id == candidate, _is_due(now))
            .values(locked_by=worker_id, locked_until=now + lease)
            .execution_options(synchronize_session=False)
        ).rowcount
        db.commit()
        if claimed == 1:
            return db.get(WebhookOutbox, candidate)
    return None


def finish_outbox_attempt(
    db: Session, row_id: int, worker_id: str, delivery: WebhookDelivery, values: dict[str, Any]
) -> bool:
    """Save the attempt and the row's new state in ONE transaction, and release
    the claim. Returns False if this worker no longer held the claim (its lease
    ran out and another worker took the row): the attempt is still recorded,
    because it really happened, but the row is left to its new owner."""
    db.add(delivery)
    updated = db.execute(
        update(WebhookOutbox)
        .where(WebhookOutbox.id == row_id, WebhookOutbox.locked_by == worker_id)
        .values(**values, locked_by=None, locked_until=None)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return updated == 1


def save(db: Session) -> None:
    db.commit()
