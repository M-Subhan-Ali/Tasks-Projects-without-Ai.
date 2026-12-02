"""POST /webhooks/{id}/deliveries/{delivery_id}/resend

Puts a failed delivery's event back in the outbox; the worker sends it again
with the SAME event_id and the same body. 404 if the webhook or the delivery is
missing, 409 if the event was already delivered.
"""

import json
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WebhookDelivery, WebhookOutbox
from app.services import webhook_outbox
from tests.conftest import RunWorker
from tests.factories import FakeReceiver, user_payload

RECEIVER_URL = "http://receiver.test/webhooks"


def register(admin_client: TestClient) -> dict[str, Any]:
    response = admin_client.post("/webhooks", json={"url": RECEIVER_URL, "events": ["user.created"]})
    assert response.status_code == 201, response.text
    return response.json()


def deliveries(admin_client: TestClient, webhook_id: int) -> list[dict[str, Any]]:
    """Newest first."""
    return admin_client.get(f"/webhooks/{webhook_id}/deliveries").json()


def resend_url(webhook_id: int, delivery_id: int) -> str:
    return f"/webhooks/{webhook_id}/deliveries/{delivery_id}/resend"


def fail_for_good(run_worker: RunWorker) -> None:
    """Run the worker through all 6 attempts (the receiver keeps failing)."""
    clock = webhook_outbox.utcnow()
    for attempt in range(1, webhook_outbox.MAX_ATTEMPTS + 1):
        run_worker(at=clock)
        clock += webhook_outbox.backoff_after(attempt)


def test_resend_failed_delivery_with_the_same_event_id(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker, db_session: Session
) -> None:
    receiver.replies = [500] * 6  # down for 6 attempts, then fixed
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    fail_for_good(run_worker)
    failed = deliveries(admin_client, hook["id"])[0]
    assert failed["success"] is False

    response = admin_client.post(resend_url(hook["id"], failed["id"]))

    assert response.status_code == 202
    body = response.json()
    assert (body["event_id"], body["event"], body["status"]) == (failed["event_id"], "user.created", "pending")

    assert run_worker() == 1  # due at once, no backoff wait
    resent = receiver.requests[-1]
    assert json.loads(resent.content)["event_id"] == failed["event_id"]  # SAME event
    assert resent.content == receiver.requests[0].content  # same body, byte for byte
    latest = deliveries(admin_client, hook["id"])[0]
    assert (latest["event_id"], latest["success"], latest["attempt"]) == (failed["event_id"], True, 1)
    [row] = db_session.scalars(select(WebhookOutbox)).all()
    assert row.status == "sent"


def test_resend_while_a_retry_is_pending_sends_it_now(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker, db_session: Session
) -> None:
    receiver.replies = [503]
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    start = webhook_outbox.utcnow()
    run_worker(at=start)  # attempt 1 fails; the next one is 1 minute away
    [failed] = deliveries(admin_client, hook["id"])

    assert admin_client.post(resend_url(hook["id"], failed["id"])).status_code == 202

    assert run_worker(at=webhook_outbox.utcnow()) == 1  # no need to wait the minute
    [row] = db_session.scalars(select(WebhookOutbox)).all()
    assert (row.status, row.attempts) == ("sent", 2)  # the attempt count goes on
    assert len(receiver.requests) == 2  # still one row: never sent twice in parallel


def test_resend_of_a_successful_delivery_returns_409(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    run_worker()
    [delivered] = deliveries(admin_client, hook["id"])

    response = admin_client.post(resend_url(hook["id"], delivered["id"]))

    assert response.status_code == 409
    assert "already delivered" in response.json()["detail"]
    assert run_worker(at=webhook_outbox.utcnow() + timedelta(hours=1)) == 0
    assert len(receiver.requests) == 1


def test_resend_of_a_failed_attempt_whose_retry_succeeded_returns_409(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    """Attempt 1 failed but attempt 2 got through: the receiver has the event."""
    receiver.replies = [500]
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    start = webhook_outbox.utcnow()
    run_worker(at=start)
    run_worker(at=start + timedelta(minutes=1))
    succeeded, failed = deliveries(admin_client, hook["id"])
    assert (failed["success"], succeeded["success"]) == (False, True)

    assert admin_client.post(resend_url(hook["id"], failed["id"])).status_code == 409


def test_resend_missing_webhook_or_delivery_returns_404(
    admin_client: TestClient, receiver: FakeReceiver, run_worker: RunWorker
) -> None:
    receiver.replies = [500]
    hook = register(admin_client)
    other = register(admin_client)
    admin_client.post("/users", json=user_payload())
    run_worker()
    failed = next(d for d in deliveries(admin_client, hook["id"]) if not d["success"])

    missing_webhook = admin_client.post(resend_url(9999, failed["id"]))
    missing_delivery = admin_client.post(resend_url(hook["id"], 9999))
    # A real delivery, but of ANOTHER webhook: as good as missing for this one.
    wrong_webhook = admin_client.post(resend_url(other["id"], failed["id"]))

    assert (missing_webhook.status_code, missing_webhook.json()["detail"]) == (404, "Webhook not found")
    assert (missing_delivery.status_code, missing_delivery.json()["detail"]) == (404, "Delivery not found")
    assert (wrong_webhook.status_code, wrong_webhook.json()["detail"]) == (404, "Delivery not found")


def test_delivery_from_before_the_outbox_cannot_be_resent(
    admin_client: TestClient, db_session: Session
) -> None:
    """An attempt recorded before the outbox existed: its body was never stored."""
    hook = register(admin_client)
    old = WebhookDelivery(
        subscription_id=hook["id"], event_id="old-event", event="user.created",
        attempt=4, success=False, status_code=500, error="HTTP 500", duration_ms=3,
    )
    db_session.add(old)
    db_session.commit()

    response = admin_client.post(resend_url(hook["id"], old.id))

    assert response.status_code == 409
    assert "before the outbox existed" in response.json()["detail"]


def test_only_admins_can_resend(
    admin_client: TestClient, editor_client: TestClient, viewer_client: TestClient,
    receiver: FakeReceiver, run_worker: RunWorker,
) -> None:
    receiver.replies = [500]
    hook = register(admin_client)
    admin_client.post("/users", json=user_payload())
    run_worker()
    [failed] = deliveries(admin_client, hook["id"])

    assert editor_client.post(resend_url(hook["id"], failed["id"])).status_code == 403
    assert viewer_client.post(resend_url(hook["id"], failed["id"])).status_code == 403


def test_resend_needs_a_login(client: TestClient) -> None:
    assert client.post(resend_url(1, 1)).status_code == 401
