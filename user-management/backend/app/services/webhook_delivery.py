"""Send ONE webhook attempt: sign the body, POST it, record the result.

Called by the outbox worker (app/services/webhook_outbox.py, run by
scripts/webhook_worker.py), never inside an API request. When to retry, and
when to give up, is decided by the outbox, not here.

What a receiver gets:

    POST <subscription url>
    Content-Type: application/json
    X-Webhook-Event: user.created
    X-Webhook-Timestamp: 1764079200                 (Unix seconds, when SENT)
    X-Webhook-Signature: sha256=<hex HMAC>

    {"event_id": "...", "event": "user.created",
     "timestamp": "2026-11-25T12:00:00+00:00",      (when the event HAPPENED)
     "data": {"id": 1, "name": ..., "email": ..., ...}}

Signature = HMAC-SHA256(key=secret, message="<X-Webhook-Timestamp>.<raw body>").
The timestamp is part of the signed message, so an attacker who captured a
request can't resend it later with a fresh timestamp: the signature would break.

SSRF: the HTTP client comes from safe_http, which checks the IP of every
connection it opens. A blocked destination is saved as a failed attempt
("Blocked: ...") and the outbox does not retry it: the answer would be the same.
"""

import hashlib
import hmac
import json
import logging
import time
from datetime import datetime
from typing import Any

import httpx2

from app import config, safe_http, url_safety
from app.models import WebhookDelivery, WebhookSubscription

# Log IDs, events and status codes only: never the body (user data),
# the secret or the signature.
logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Webhook-Signature"
TIMESTAMP_HEADER = "X-Webhook-Timestamp"
EVENT_HEADER = "X-Webhook-Event"

TIMEOUT_SECONDS = 5.0
MAX_ERROR_LENGTH = 500  # the size of webhook_deliveries.error
BLOCKED_PREFIX = "Blocked: "  # error text of an attempt refused by the SSRF guard


def sign(secret: str, timestamp: str, body: bytes) -> str:
    message = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def is_blocked(delivery: WebhookDelivery) -> bool:
    """True if the SSRF guard refused the destination (retrying can't help)."""
    return delivery.error is not None and delivery.error.startswith(BLOCKED_PREFIX)


def build_payload(event: str, user: dict[str, Any], event_id: str, occurred_at: datetime) -> dict[str, Any]:
    return {
        "event_id": event_id,  # lets the receiver ignore a duplicate after a retry
        "event": event,
        "timestamp": occurred_at.isoformat(),
        "data": user,
    }


def encode_payload(payload: dict[str, Any]) -> str:
    """Serialise ONCE, when the event is queued: the signature of every attempt
    must be computed over exactly the bytes that are sent."""
    return json.dumps(payload, separators=(",", ":"))


def create_http_client() -> httpx2.Client:
    # Checks the IP of every connection (SSRF) and never follows redirects, so
    # a receiver can't bounce our signed request to some other address.
    # config.ALLOW_LOCAL_WEBHOOKS is read on every delivery, not once at import.
    return safe_http.create_guarded_client(TIMEOUT_SECONDS, config.ALLOW_LOCAL_WEBHOOKS)


def send_attempt(
    client: httpx2.Client,
    subscription: WebhookSubscription,
    event: str,
    event_id: str,
    body: bytes,
    attempt: int,
) -> WebhookDelivery:
    """POST the body once. Never raises for network problems: they come back as
    a failed WebhookDelivery (not yet saved: the caller adds it to its session).

    A fresh timestamp (and so a fresh signature) per attempt: a retry sent
    hours later must still pass the receiver's "not too old" check.
    """
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        EVENT_HEADER: event,
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: sign(subscription.secret, timestamp, body),
    }

    status_code: int | None = None
    error: str | None = None
    started_at = time.perf_counter()
    try:
        response = client.post(subscription.url, content=body, headers=headers)
        status_code = response.status_code
        if not response.is_success:
            error = f"HTTP {status_code}"
    except url_safety.UnsafeDestination as exc:
        # Refused by safe_http before any connection was opened.
        error = f"{BLOCKED_PREFIX}{exc}"[:MAX_ERROR_LENGTH]
    except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
        # Timeout, connection refused, DNS failure...: no response at all.
        error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH]

    return WebhookDelivery(
        subscription_id=subscription.id,
        event_id=event_id,
        event=event,
        attempt=attempt,
        success=error is None,
        status_code=status_code,
        error=error,
        duration_ms=round((time.perf_counter() - started_at) * 1000),
    )
