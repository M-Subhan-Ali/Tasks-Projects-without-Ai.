"""Webhook tests: registration, signed delivery, retries, history, and the receiver.

No real HTTP is sent. The `receiver` fixture (conftest.py) swaps the delivery
code's HTTP client for one built on httpx2.MockTransport, which hands every
request to a Python function instead of the network. That function records the
request and answers with whatever status code (or network error) the test asks for.

The API only writes outbox rows; `run_worker()` does one round of the worker,
which sends them. Retries, backoff and the outbox itself: test_webhook_outbox.py.
"""

import hashlib
import hmac
import json
import time
from collections import OrderedDict
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WebhookDelivery, WebhookOutbox, WebhookSubscription
from app.services import webhook_delivery
from scripts import webhook_receiver
from tests.conftest import RunWorker
from tests.factories import FakeReceiver, user_payload

RECEIVER_URL = "http://receiver.test/webhooks"
ALL_EVENTS = ["user.created", "user.updated", "user.deleted"]

def register(admin_client: TestClient, events: list[str] = ALL_EVENTS) -> dict[str, Any]:
    response = admin_client.post("/webhooks", json={"url": RECEIVER_URL, "events": events})
    assert response.status_code == 201, response.text
    return response.json()


def get_deliveries(admin_client: TestClient, webhook_id: int) -> list[dict[str, Any]]:
    response = admin_client.get(f"/webhooks/{webhook_id}/deliveries")
    assert response.status_code == 200, response.text
    return response.json()


# --- Registration and the secret -----------------------------------------------


def test_register_returns_secret_only_once(admin_client: TestClient, db_session: Session) -> None:
    created = register(admin_client, ["user.created"])

    assert created["url"] == RECEIVER_URL
    assert created["events"] == ["user.created"]
    assert created["secret"].startswith("whsec_")
    assert len(created["secret"]) > 40

    # The list never shows it again...
    listed = admin_client.get("/webhooks").json()
    assert listed == [{key: value for key, value in created.items() if key != "secret"}]
    # ...but the server kept it, because it needs it to sign deliveries.
    stored = db_session.get(WebhookSubscription, created["id"])
    assert stored is not None and stored.secret == created["secret"]


def test_each_webhook_gets_its_own_secret(admin_client: TestClient) -> None:
    assert register(admin_client)["secret"] != register(admin_client)["secret"]


@pytest.mark.parametrize(
    "body",
    [
        {"url": "ftp://receiver.test/hook", "events": ["user.created"]},
        {"url": "not a url", "events": ["user.created"]},
        {"url": RECEIVER_URL, "events": []},
        {"url": RECEIVER_URL, "events": ["user.exploded"]},
    ],
)
def test_register_rejects_bad_url_or_events(admin_client: TestClient, body: dict[str, Any]) -> None:
    assert admin_client.post("/webhooks", json=body).status_code == 422


def test_viewer_cannot_manage_webhooks(viewer_client: TestClient) -> None:
    body = {"url": RECEIVER_URL, "events": ["user.created"]}
    assert viewer_client.post("/webhooks", json=body).status_code == 403
    assert viewer_client.get("/webhooks").status_code == 403


# --- Payload and signature -------------------------------------------------------


def test_user_created_sends_signed_payload(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    hook = register(admin_client, ["user.created"])
    sent_after = int(time.time())

    user = admin_client.post("/users", json=user_payload()).json()
    assert receiver.requests == []  # the API only queued it...
    assert run_worker() == 1  # ...the worker sends it

    assert len(receiver.requests) == 1
    request = receiver.requests[0]
    assert request.method == "POST"
    assert str(request.url) == RECEIVER_URL
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["X-Webhook-Event"] == "user.created"

    payload = json.loads(request.content)
    assert payload["event"] == "user.created"
    assert payload["data"] == user  # exactly what the API returned
    assert payload["event_id"]
    assert datetime.fromisoformat(payload["timestamp"]).tzinfo is not None

    timestamp = request.headers["X-Webhook-Timestamp"]
    assert sent_after <= int(timestamp) <= time.time() + 1

    # Recompute the HMAC the way any receiver would, over the exact bytes sent.
    expected = hmac.new(
        hook["secret"].encode(), f"{timestamp}.".encode() + request.content, hashlib.sha256
    ).hexdigest()
    assert request.headers["X-Webhook-Signature"] == f"sha256={expected}"


def test_update_and_delete_send_their_events(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    register(admin_client)
    user = admin_client.post("/users", json=user_payload()).json()

    admin_client.patch(f"/users/{user['id']}", json={"city": "Karachi"})
    admin_client.put(f"/users/{user['id']}", json=user_payload(name="Sara Khan"))
    admin_client.delete(f"/users/{user['id']}")
    run_worker()

    # Oldest first: the worker sends them in the order the changes happened.
    assert receiver.events() == ["user.created", "user.updated", "user.updated", "user.deleted"]
    payloads = [json.loads(request.content) for request in receiver.requests]
    assert payloads[1]["data"]["city"] == "Karachi"
    assert payloads[2]["data"]["name"] == "Sara Khan"
    assert payloads[3]["data"]["id"] == user["id"]
    # Every event gets its own ID.
    assert len({payload["event_id"] for payload in payloads}) == 4


def test_only_subscribed_events_are_sent(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    register(admin_client, ["user.deleted"])
    user = admin_client.post("/users", json=user_payload()).json()
    admin_client.patch(f"/users/{user['id']}", json={"city": "Karachi"})
    assert run_worker() == 0  # nothing was even queued
    assert receiver.requests == []

    admin_client.delete(f"/users/{user['id']}")
    run_worker()
    assert receiver.events() == ["user.deleted"]


def test_http_client_uses_a_5_second_timeout() -> None:
    with webhook_delivery.create_http_client() as client:
        assert client.timeout.connect == 5.0
        assert client.timeout.read == 5.0


# --- No event when the change fails ----------------------------------------------


def test_no_webhook_when_user_change_fails(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    register(admin_client)

    assert admin_client.post("/users", json=user_payload(name="")).status_code == 422
    run_worker()
    assert receiver.requests == []

    admin_client.post("/users", json=user_payload())  # the one success
    assert admin_client.post("/users", json=user_payload()).status_code == 409  # duplicate
    assert admin_client.patch("/users/9999", json={"city": "Karachi"}).status_code == 404
    assert admin_client.delete("/users/9999").status_code == 404
    run_worker()

    assert receiver.events() == ["user.created"]


def test_no_webhook_when_viewer_is_refused(
    admin_client: TestClient, viewer_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    register(admin_client)
    assert viewer_client.post("/users", json=user_payload()).status_code == 403
    assert run_worker() == 0
    assert receiver.requests == []


# --- Delivery history ------------------------------------------------------------------


def test_delivery_attempts_are_saved_in_database(
    admin_client: TestClient, receiver: FakeReceiver, db_session: Session, run_worker: RunWorker
) -> None:
    hook = register(admin_client, ["user.created"])
    admin_client.post("/users", json=user_payload())
    run_worker()
    sent_event_id = json.loads(receiver.requests[0].content)["event_id"]

    rows = db_session.scalars(select(WebhookDelivery)).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.subscription_id == hook["id"]
    assert (row.event, row.event_id, row.attempt) == ("user.created", sent_event_id, 1)
    assert (row.success, row.status_code, row.error) == (True, 200, None)
    assert row.duration_ms >= 0

    [listed] = get_deliveries(admin_client, hook["id"])
    assert listed["id"] == row.id and listed["success"] is True


def test_deliveries_of_unknown_webhook_returns_404(admin_client: TestClient) -> None:
    assert admin_client.get("/webhooks/9999/deliveries").status_code == 404


def test_delete_webhook_removes_it_and_its_history(
    admin_client: TestClient, receiver: FakeReceiver, db_session: Session, run_worker: RunWorker
) -> None:
    hook = register(admin_client, ["user.created"])
    admin_client.post("/users", json=user_payload())
    run_worker()
    admin_client.post("/users", json=user_payload(email="still.queued@example.com"))  # not sent yet

    assert admin_client.delete(f"/webhooks/{hook['id']}").status_code == 204

    assert admin_client.get("/webhooks").json() == []
    assert admin_client.get(f"/webhooks/{hook['id']}/deliveries").status_code == 404
    assert db_session.scalars(select(WebhookDelivery)).all() == []
    assert db_session.scalars(select(WebhookOutbox)).all() == []  # its queue went too
    assert admin_client.delete(f"/webhooks/{hook['id']}").status_code == 404

    admin_client.post("/users", json=user_payload(email="other@example.com"))
    run_worker()
    assert len(receiver.requests) == 1  # nothing sent after the webhook was deleted


# --- The receiver app (scripts/webhook_receiver.py) -------------------------------------

RECEIVER_SECRET = "whsec_test-secret"


@pytest.fixture
def receiver_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("WEBHOOK_SECRET", RECEIVER_SECRET)
    monkeypatch.setattr(webhook_receiver, "_seen_event_ids", OrderedDict())
    with TestClient(webhook_receiver.app) as test_client:
        yield test_client


def signed_body(event_id: str = "evt-1") -> bytes:
    user = {"id": 1, "name": "Ali Raza", "email": "ali.raza@example.com"}
    payload = webhook_delivery.build_payload("user.created", user, event_id, datetime.now())
    return json.dumps(payload).encode()


def signed_headers(body: bytes, timestamp: int | None = None, secret: str = RECEIVER_SECRET) -> dict[str, str]:
    ts = str(int(time.time()) if timestamp is None else timestamp)
    # Signed with the API's own sign(): proves sender and receiver agree.
    return {
        "X-Webhook-Timestamp": ts,
        "X-Webhook-Signature": webhook_delivery.sign(secret, ts, body),
    }


def test_receiver_accepts_a_correctly_signed_event(receiver_client: TestClient) -> None:
    body = signed_body()

    first = receiver_client.post("/webhooks", content=body, headers=signed_headers(body))
    assert first.status_code == 200
    assert first.json() == {"received": True}

    # A retry of the same event is accepted but not processed twice.
    again = receiver_client.post("/webhooks", content=body, headers=signed_headers(body))
    assert again.json() == {"received": True, "duplicate": True}


def test_receiver_rejects_bad_signatures(receiver_client: TestClient) -> None:
    body = signed_body()
    tampered = body.replace(b"Ali Raza", b"Evil Name")

    assert receiver_client.post("/webhooks", content=tampered, headers=signed_headers(body)).status_code == 401
    wrong_secret = signed_headers(body, secret="whsec_someone-else")
    assert receiver_client.post("/webhooks", content=body, headers=wrong_secret).status_code == 401
    no_signature = {"X-Webhook-Timestamp": str(int(time.time()))}
    assert receiver_client.post("/webhooks", content=body, headers=no_signature).status_code == 401


@pytest.mark.parametrize("timestamp", [None, "not-a-number", "OLD", "FUTURE"])
def test_receiver_rejects_missing_or_stale_timestamp(
    receiver_client: TestClient, timestamp: str | None
) -> None:
    body = signed_body()
    now = int(time.time())
    if timestamp == "OLD":
        headers = signed_headers(body, timestamp=now - 301)  # validly signed, but too old
    elif timestamp == "FUTURE":
        headers = signed_headers(body, timestamp=now + 301)
    else:
        headers = signed_headers(body)
        if timestamp is None:
            del headers["X-Webhook-Timestamp"]
        else:
            headers["X-Webhook-Timestamp"] = timestamp

    assert receiver_client.post("/webhooks", content=body, headers=headers).status_code == 400
