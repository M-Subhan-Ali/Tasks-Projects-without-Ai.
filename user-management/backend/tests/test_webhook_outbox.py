"""The webhook outbox: events are saved with the user change, and a worker sends them.

Covers what the task asks for:
- an outbox row is created with the user, in the same transaction;
- no row when the creation fails (and no user when queuing the event fails);
- the worker sends a row and marks it sent;
- the backoff: 1 min -> 5 min -> 30 min -> 2 h (-> 2 h);
- failed after the maximum of 6 attempts;
- the worker survives a restart (and a crash in the middle of a send);
- two workers never send the same row at the same time.

Time is controlled with run_worker(at=...): the worker believes the clock shows
that time, so "2 hours later" takes no time at all.
"""

import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.models import OutboxStatus, User, WebhookDelivery, WebhookOutbox
from app.repositories import webhook_repository
from app.services import webhook_outbox
from scripts import webhook_worker
from tests.conftest import RunWorker
from tests.factories import FakeReceiver, user_payload

RECEIVER_URL = "http://receiver.test/webhooks"


def register(admin_client: TestClient, events: list[str] | None = None) -> dict[str, Any]:
    body = {"url": RECEIVER_URL, "events": events or ["user.created", "user.updated", "user.deleted"]}
    response = admin_client.post("/webhooks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def outbox_rows(db: Session) -> list[WebhookOutbox]:
    db.expire_all()  # read what is in the database now, not a cached copy
    return list(db.scalars(select(WebhookOutbox).order_by(WebhookOutbox.id)))


def only_row(db: Session) -> WebhookOutbox:
    [row] = outbox_rows(db)
    return row


def as_utc(value: datetime) -> datetime:
    """SQLite gives datetimes back without a timezone; they are stored in UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def now() -> datetime:
    return webhook_outbox.utcnow()


# --- The outbox row is written with the user change ---------------------------------


def test_outbox_row_is_created_with_the_user(admin_client: TestClient, db_session: Session) -> None:
    hook = register(admin_client)

    user = admin_client.post("/users", json=user_payload()).json()

    row = only_row(db_session)
    assert row.subscription_id == hook["id"]
    assert (row.event, row.status, row.attempts) == ("user.created", "pending", 0)
    assert row.sent_at is None and row.locked_by is None
    # Due at once; the body is stored, ready to be signed and sent as it is.
    assert as_utc(row.next_attempt_at) <= now()
    payload = json.loads(row.payload)
    assert payload["event_id"] == row.event_id
    assert payload["data"] == user  # exactly what the API returned


def test_one_row_per_subscription_with_one_shared_event_id(
    admin_client: TestClient, db_session: Session
) -> None:
    first, second = register(admin_client), register(admin_client)
    register(admin_client, ["user.deleted"])  # doesn't want user.created

    admin_client.post("/users", json=user_payload())

    rows = outbox_rows(db_session)
    assert [row.subscription_id for row in rows] == [first["id"], second["id"]]
    assert rows[0].event_id == rows[1].event_id  # one event, two receivers
    assert rows[0].payload == rows[1].payload


def test_every_change_writes_its_own_row(admin_client: TestClient, db_session: Session) -> None:
    register(admin_client)
    user = admin_client.post("/users", json=user_payload()).json()
    admin_client.patch(f"/users/{user['id']}", json={"city": "Karachi"})
    admin_client.delete(f"/users/{user['id']}")

    rows = outbox_rows(db_session)
    assert [row.event for row in rows] == ["user.created", "user.updated", "user.deleted"]
    assert json.loads(rows[1].payload)["data"]["city"] == "Karachi"
    assert len({row.event_id for row in rows}) == 3


def test_no_row_when_nobody_subscribed(admin_client: TestClient, db_session: Session) -> None:
    admin_client.post("/users", json=user_payload())
    assert outbox_rows(db_session) == []


# --- No row when the change fails -----------------------------------------------------


def test_no_row_when_the_creation_fails(admin_client: TestClient, db_session: Session) -> None:
    register(admin_client)
    admin_client.post("/users", json=user_payload())  # the one success

    assert admin_client.post("/users", json=user_payload(name="")).status_code == 422
    assert admin_client.post("/users", json=user_payload()).status_code == 409  # duplicate email
    assert admin_client.patch("/users/9999", json={"city": "Karachi"}).status_code == 404
    assert admin_client.delete("/users/9999").status_code == 404

    assert [row.event for row in outbox_rows(db_session)] == ["user.created"]


def test_duplicate_caught_by_the_database_leaves_no_row(
    admin_client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The race: the Python email check passes, but the UNIQUE index refuses
    the INSERT. The flush fails before the event is queued: nothing is saved."""
    register(admin_client)
    admin_client.post("/users", json=user_payload())
    from app.repositories import user_repository

    monkeypatch.setattr(user_repository, "email_exists", lambda *args, **kwargs: False)

    assert admin_client.post("/users", json=user_payload()).status_code == 409

    assert len(outbox_rows(db_session)) == 1
    assert len(db_session.scalars(select(User)).all()) == 1


def test_no_user_when_the_event_cannot_be_queued(
    admin_client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other direction of "same transaction": if writing the outbox fails,
    the user is not saved either. No user without its event, ever."""
    register(admin_client)

    def broken_enqueue(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("outbox write failed")

    monkeypatch.setattr(webhook_outbox, "enqueue", broken_enqueue)

    assert admin_client.post("/users", json=user_payload()).status_code == 500

    assert db_session.scalars(select(User)).all() == []
    assert outbox_rows(db_session) == []


# --- The worker sends and marks sent ---------------------------------------------------


def test_worker_sends_and_marks_sent(
    admin_client: TestClient, db_session: Session, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    row = only_row(db_session)

    assert run_worker() == 1

    [request] = receiver.requests
    assert request.content == row.payload.encode()  # the stored bytes, unchanged
    sent = only_row(db_session)
    assert (sent.status, sent.attempts, sent.last_error) == ("sent", 1, None)
    assert sent.sent_at is not None
    assert sent.locked_by is None and sent.locked_until is None  # claim released
    [delivery] = db_session.scalars(select(WebhookDelivery)).all()
    assert (delivery.subscription_id, delivery.event_id, delivery.attempt) == (hook["id"], row.event_id, 1)
    assert delivery.success is True

    # A sent row is never sent again.
    assert run_worker(at=now() + timedelta(days=1)) == 0
    assert len(receiver.requests) == 1


def test_a_slow_or_broken_receiver_never_slows_the_api(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    receiver.replies = [httpx2.ReadTimeout]
    register(admin_client)

    response = admin_client.post("/users", json=user_payload())

    assert response.status_code == 201
    assert receiver.requests == []  # the API didn't even try: the worker will


# --- Backoff ------------------------------------------------------------------------------


def test_backoff_schedule() -> None:
    minutes = [webhook_outbox.backoff_after(attempt) / timedelta(minutes=1) for attempt in range(1, 6)]
    assert minutes == [1, 5, 30, 120, 120]


def test_failed_attempt_waits_for_the_backoff(
    admin_client: TestClient, db_session: Session, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    receiver.replies = [500, 503, httpx2.ConnectError]  # then 200
    register(admin_client)
    admin_client.post("/users", json=user_payload())
    start = now()

    # Attempt 1 fails: wait 1 minute.
    assert run_worker(at=start) == 1
    row = only_row(db_session)
    assert (row.status, row.attempts, row.last_error) == ("pending", 1, "HTTP 500")
    assert as_utc(row.next_attempt_at) == start + timedelta(minutes=1)

    # Not due yet: nothing is sent before the minute is over.
    assert run_worker(at=start + timedelta(seconds=59)) == 0
    assert len(receiver.requests) == 1

    # Attempt 2 fails: wait 5 minutes.
    second = start + timedelta(minutes=1)
    assert run_worker(at=second) == 1
    assert as_utc(only_row(db_session).next_attempt_at) == second + timedelta(minutes=5)

    # Attempt 3 (no response at all) fails: wait 30 minutes.
    third = second + timedelta(minutes=5)
    assert run_worker(at=third) == 1
    row = only_row(db_session)
    assert as_utc(row.next_attempt_at) == third + timedelta(minutes=30)
    assert row.last_error.startswith("ConnectError")

    # Attempt 4 succeeds.
    assert run_worker(at=third + timedelta(minutes=30)) == 1
    row = only_row(db_session)
    assert (row.status, row.attempts, row.last_error) == ("sent", 4, None)

    # Same event and the same bytes every time: a retry is the same event, re-signed.
    assert len(set(receiver.event_ids())) == 1
    assert len({request.content for request in receiver.requests}) == 1
    attempts = db_session.scalars(select(WebhookDelivery).order_by(WebhookDelivery.id)).all()
    assert [(d.attempt, d.success) for d in attempts] == [(1, False), (2, False), (3, False), (4, True)]


# --- Failed after the maximum ----------------------------------------------------------------


def test_failed_after_6_attempts(
    admin_client: TestClient, db_session: Session, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    receiver.replies = [500] * 20  # broken for good
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())

    clock = now()
    for attempt in range(1, 7):
        assert run_worker(at=clock) == 1
        clock += webhook_outbox.backoff_after(attempt)

    row = only_row(db_session)
    assert (row.status, row.attempts, row.last_error) == ("failed", 6, "HTTP 500")
    assert len(receiver.requests) == 6

    # Failed is final: a week later the worker still leaves it alone.
    assert run_worker(at=clock + timedelta(days=7)) == 0
    assert len(receiver.requests) == 6
    history = admin_client.get(f"/webhooks/{hook['id']}/deliveries").json()
    assert [d["attempt"] for d in history] == [6, 5, 4, 3, 2, 1]  # newest first


def test_blocked_destination_fails_at_once(
    admin_client: TestClient, db_session: Session, fake_dns: dict[str, list[str]], run_worker: RunWorker
) -> None:
    """The SSRF guard refusing the address is final: retrying can't change it."""
    register(admin_client)
    fake_dns["receiver.test"] = ["10.0.0.5"]  # rebinding after registration

    admin_client.post("/users", json=user_payload())
    run_worker()

    row = only_row(db_session)
    assert (row.status, row.attempts) == ("failed", 1)
    assert row.last_error.startswith("Blocked: 10.0.0.5")


# --- Restarts and crashes ----------------------------------------------------------------------


def test_events_wait_in_the_outbox_until_a_worker_runs(
    admin_client: TestClient, db_session: Session, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    """The worker is down (or restarting) while users change: nothing is lost,
    because the events are rows in the database, not tasks in memory."""
    register(admin_client)
    for index in range(3):
        admin_client.post("/users", json=user_payload(email=f"u{index}@example.com"))
    assert receiver.requests == []  # no worker running

    # A brand-new worker process (a new worker id) starts later.
    assert run_worker(worker_id="worker-after-restart") == 3

    assert receiver.events() == ["user.created"] * 3
    assert {row.status for row in outbox_rows(db_session)} == {"sent"}


def test_worker_survives_a_crash_in_the_middle_of_a_send(
    admin_client: TestClient,
    db_session: Session,
    session_factory: sessionmaker[Session],
    receiver: FakeReceiver,
    run_worker: RunWorker,
) -> None:
    """Worker A claims a row and dies before saving the result. Its claim runs
    out after LEASE; then the restarted worker sends the row."""
    register(admin_client)
    admin_client.post("/users", json=user_payload())
    start = now()

    with session_factory() as db:  # worker A: claim... then crash (no finish)
        claimed = webhook_repository.claim_next_outbox_row(db, "worker-a", start, webhook_outbox.LEASE)
        assert claimed is not None
    assert only_row(db_session).locked_by == "worker-a"

    # While A's claim is live, nobody else touches the row.
    assert run_worker(at=start + timedelta(minutes=1), worker_id="worker-b") == 0

    # Once it has run out, the new worker sends it.
    assert run_worker(at=start + webhook_outbox.LEASE + timedelta(seconds=1), worker_id="worker-b") == 1
    row = only_row(db_session)
    assert (row.status, row.attempts, row.locked_by) == ("sent", 1, None)
    assert len(receiver.requests) == 1


def test_a_worker_that_lost_its_claim_does_not_overwrite_the_new_owner(
    admin_client: TestClient, db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    register(admin_client)
    admin_client.post("/users", json=user_payload())
    start = now()
    lease = webhook_outbox.LEASE

    with session_factory() as db:
        slow = webhook_repository.claim_next_outbox_row(db, "slow-worker", start, lease)
        assert slow is not None
        row_id, event_id, subscription_id = slow.id, slow.event_id, slow.subscription_id
    with session_factory() as db:  # the lease ran out: another worker takes over
        assert webhook_repository.claim_next_outbox_row(db, "new-owner", start + lease * 2, lease) is not None

    # The slow worker finally reports a failure: it is recorded, but the row stays the new owner's.
    with session_factory() as db:
        attempt = WebhookDelivery(
            subscription_id=subscription_id, event_id=event_id, event="user.created",
            attempt=1, success=False, status_code=500, error="HTTP 500", duration_ms=1,
        )
        finished = webhook_repository.finish_outbox_attempt(
            db, row_id, "slow-worker", attempt, {"attempts": 1, "status": OutboxStatus.FAILED.value}
        )

    assert finished is False
    row = only_row(db_session)
    assert (row.status, row.locked_by) == ("pending", "new-owner")
    assert len(db_session.scalars(select(WebhookDelivery)).all()) == 1


# --- Two workers --------------------------------------------------------------------------------


def test_two_workers_never_claim_the_same_row(
    admin_client: TestClient, db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    register(admin_client)
    admin_client.post("/users", json=user_payload(email="a@example.com"))
    admin_client.post("/users", json=user_payload(email="b@example.com"))
    at = now()

    with session_factory() as db_a, session_factory() as db_b:
        first = webhook_repository.claim_next_outbox_row(db_a, "worker-a", at, webhook_outbox.LEASE)
        second = webhook_repository.claim_next_outbox_row(db_b, "worker-b", at, webhook_outbox.LEASE)
        third = webhook_repository.claim_next_outbox_row(db_b, "worker-b", at, webhook_outbox.LEASE)

        assert first is not None and second is not None
        assert first.id != second.id  # each got its own row
        assert third is None  # nothing left to claim

    assert sorted(row.locked_by for row in outbox_rows(db_session)) == ["worker-a", "worker-b"]


# --- The worker process (scripts/webhook_worker.py) ---------------------------------------------


def test_worker_loop_keeps_going_after_a_database_error(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    """E.g. PostgreSQL restarting: the round fails, the worker waits and tries again."""
    stop = threading.Event()
    rounds: list[str] = []

    def fake_run_once(*args: Any, **kwargs: Any) -> int:
        rounds.append("round")
        if len(rounds) == 1:
            raise OperationalError("SELECT 1", {}, Exception("database is restarting"))
        stop.set()  # second round worked: stop the loop
        return 0

    monkeypatch.setattr(webhook_outbox, "run_once", fake_run_once)
    monkeypatch.setattr(webhook_worker, "ERROR_PAUSE_SECONDS", 0)

    webhook_worker.run_forever(session_factory, stop, poll_seconds=0)

    assert rounds == ["round", "round"]


def test_worker_loop_sends_queued_events_then_stops(
    admin_client: TestClient,
    db_session: Session,
    session_factory: sessionmaker[Session],
    receiver: FakeReceiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(admin_client)
    admin_client.post("/users", json=user_payload())
    stop = threading.Event()
    real_run_once = webhook_outbox.run_once

    def run_once_then_stop(*args: Any, **kwargs: Any) -> int:
        sent = real_run_once(*args, **kwargs)
        stop.set()  # like Ctrl+C / docker compose stop
        return sent

    monkeypatch.setattr(webhook_outbox, "run_once", run_once_then_stop)

    webhook_worker.run_forever(session_factory, stop, poll_seconds=0)

    assert receiver.events() == ["user.created"]
    assert only_row(db_session).status == "sent"
