"""Reliable webhooks with the outbox pattern.

1. enqueue(): when a user is created, updated or deleted, one webhook_outbox
   row per matching subscription is added to the SAME transaction as the user
   change. Both are committed together, or neither is.
2. run_once() (looped by scripts/webhook_worker.py, its own process): claim a
   due row, send it, record the attempt in webhook_deliveries, then
     - 2xx                      -> status "sent"
     - failure, attempts < 6    -> still "pending", next try after the backoff
     - failure, 6th attempt     -> status "failed" (resend it by hand later)
     - SSRF guard refused it    -> status "failed" at once (retrying can't help)

Backoff after failed attempt 1, 2, 3, 4, 5: 1 min, 5 min, 30 min, 2 h, 2 h.
So a receiver may be down for about 4.5 hours before an event fails.

Delivery is "at least once": if a worker crashes after the receiver got the
event but before the result was saved, the event is sent again later. The
event_id never changes, so receivers can ignore the duplicate.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.models import OutboxStatus, WebhookEvent, WebhookOutbox
from app.repositories import webhook_repository
from app.services import webhook_delivery

# IDs, events and attempt numbers only: never the payload (user data).
logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 6
# Wait after failed attempt 1, 2, 3, 4; every later failure waits the last one.
BACKOFF: tuple[timedelta, ...] = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
)
# How long a worker's claim on a row lasts. Far longer than one send can take
# (5 s timeout), so a working worker never loses its claim; short enough that a
# crashed worker's rows are picked up again soon.
LEASE = timedelta(minutes=2)
# run_once sends at most this many rows, then returns, so the worker loop can
# notice a stop signal even when the outbox is very full.
BATCH_LIMIT = 100

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_worker_id() -> str:
    """A fresh id per worker process: it marks which worker holds a claim."""
    return str(uuid.uuid4())


def backoff_after(attempt: int) -> timedelta:
    """How long to wait after failed attempt number `attempt` (1-based)."""
    return BACKOFF[min(attempt, len(BACKOFF)) - 1]


def enqueue(
    db: Session, event: WebhookEvent, user: dict[str, Any], now: datetime | None = None
) -> list[WebhookOutbox]:
    """Queue `event` for every subscription that wants it. Does NOT commit.

    The caller commits it together with the user change. One event_id for the
    event, shared by every subscription's row, and the body is serialised here,
    once, so every attempt (and a resend) sends exactly the same bytes.
    """
    subscriptions = webhook_repository.list_subscriptions_for_event(db, event.value)
    if not subscriptions:
        return []

    occurred_at = now or utcnow()
    event_id = str(uuid.uuid4())
    payload = webhook_delivery.encode_payload(
        webhook_delivery.build_payload(event.value, user, event_id, occurred_at)
    )
    rows = [
        WebhookOutbox(
            subscription_id=subscription.id,
            event_id=event_id,
            event=event.value,
            payload=payload,
            status=OutboxStatus.PENDING.value,
            attempts=0,
            next_attempt_at=occurred_at,  # due at once
        )
        for subscription in subscriptions
    ]
    webhook_repository.add_outbox_rows(db, rows)
    logger.info(
        "Webhook event queued event=%s event_id=%s webhooks=%d", event.value, event_id, len(rows)
    )
    return rows


def run_once(
    session_factory: sessionmaker[Session], worker_id: str, clock: Clock = utcnow
) -> int:
    """Send every row that is due now (up to BATCH_LIMIT). Returns how many."""
    processed = 0
    while processed < BATCH_LIMIT and process_next(session_factory, worker_id, clock):
        processed += 1
    return processed


def process_next(
    session_factory: sessionmaker[Session], worker_id: str, clock: Clock = utcnow
) -> bool:
    """Claim, send and record ONE due row. False if nothing was due."""
    with session_factory() as db:
        row = webhook_repository.claim_next_outbox_row(db, worker_id, clock(), LEASE)
        if row is None:
            return False
        _send(db, row, worker_id, clock)
        return True


def _send(db: Session, row: WebhookOutbox, worker_id: str, clock: Clock) -> None:
    attempt = row.attempts + 1
    with webhook_delivery.create_http_client() as client:
        delivery = webhook_delivery.send_attempt(
            client, row.subscription, row.event, row.event_id, row.payload.encode(), attempt
        )

    now = clock()  # after the send: it may have taken seconds
    values: dict[str, Any] = {"attempts": attempt, "last_error": delivery.error}
    if delivery.success:
        values |= {"status": OutboxStatus.SENT.value, "sent_at": now}
        logger.info(
            "Webhook delivered webhook_id=%s event=%s event_id=%s attempt=%d status=%s",
            row.subscription_id, row.event, row.event_id, attempt, delivery.status_code,
        )
    elif webhook_delivery.is_blocked(delivery) or attempt >= MAX_ATTEMPTS:
        values["status"] = OutboxStatus.FAILED.value
        logger.error(
            "Webhook failed for good webhook_id=%s event=%s event_id=%s attempts=%d error=%s",
            row.subscription_id, row.event, row.event_id, attempt, delivery.error,
        )
    else:
        values["next_attempt_at"] = now + backoff_after(attempt)
        logger.warning(
            "Webhook attempt failed webhook_id=%s event=%s event_id=%s attempt=%d error=%s retry_in=%s",
            row.subscription_id, row.event, row.event_id, attempt, delivery.error,
            backoff_after(attempt),
        )

    row_id = row.id
    if not webhook_repository.finish_outbox_attempt(db, row_id, worker_id, delivery, values):
        logger.warning(
            "Lost the claim on outbox_id=%s (lease ran out); left to the new owner", row_id
        )
