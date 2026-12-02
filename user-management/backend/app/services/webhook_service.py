"""Business rules for managing webhook subscriptions (no HTTP, no FastAPI)."""

import logging
import secrets

from sqlalchemy.orm import Session

from app import config, url_safety
from app.exceptions import (
    DeliveryAlreadySucceeded,
    DeliveryNotFound,
    DeliveryNotResendable,
    UnsafeWebhookUrl,
    WebhookNotFound,
)
from app.models import OutboxStatus, WebhookDelivery, WebhookOutbox, WebhookSubscription
from app.repositories import webhook_repository
from app.schemas import WebhookCreate
from app.services import webhook_outbox

# Never log the secret or the URL's query string (it may hold tokens).
logger = logging.getLogger(__name__)

SECRET_PREFIX = "whsec_"  # makes a leaked secret easy to recognise (and to scan for)
DELIVERY_HISTORY_LIMIT = 100


def generate_secret() -> str:
    # 32 random bytes from the OS's secure generator: impossible to guess.
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def create_subscription(db: Session, data: WebhookCreate) -> WebhookSubscription:
    # SSRF, second check: a hostname may resolve to an internal address
    # (internal.example.com -> 10.0.0.5). Refusing it here gives the admin a
    # clear 422 now. It does NOT make delivery safe on its own: DNS can change
    # later, so safe_http checks the address again on every connection.
    try:
        url_safety.resolve_safe(data.url.host or "", data.url.port or 0, config.ALLOW_LOCAL_WEBHOOKS)
    except url_safety.UnsafeDestination as error:
        logger.warning("Webhook registration refused: unsafe destination")
        raise UnsafeWebhookUrl(str(error)) from error

    subscription = WebhookSubscription(
        url=str(data.url),
        events=[event.value for event in data.events],
        secret=generate_secret(),
    )
    subscription = webhook_repository.add_subscription(db, subscription)
    logger.info(
        "Webhook registered webhook_id=%s events=%s", subscription.id, subscription.events
    )
    return subscription


def list_subscriptions(db: Session) -> list[WebhookSubscription]:
    return webhook_repository.list_subscriptions(db)


def get_subscription(db: Session, subscription_id: int) -> WebhookSubscription:
    subscription = webhook_repository.get_subscription(db, subscription_id)
    if subscription is None:
        raise WebhookNotFound(subscription_id)
    return subscription


def delete_subscription(db: Session, subscription_id: int) -> None:
    subscription = get_subscription(db, subscription_id)
    webhook_repository.delete_subscription(db, subscription)
    logger.info("Webhook deleted webhook_id=%s", subscription_id)


def list_deliveries(db: Session, subscription_id: int) -> list[WebhookDelivery]:
    get_subscription(db, subscription_id)  # 404 if the webhook doesn't exist
    return webhook_repository.list_deliveries(db, subscription_id, DELIVERY_HISTORY_LIMIT)


def resend_delivery(db: Session, subscription_id: int, delivery_id: int) -> WebhookOutbox:
    """Put a failed delivery's event back in the outbox, to be sent again with
    the SAME event_id and the same body (the receiver can spot a duplicate).

    - 404: no such webhook, or no such delivery FOR THIS webhook;
    - 409: this attempt, or any other attempt of the same event to this
      webhook, already succeeded: the receiver has the event;
    - 409: the event body isn't stored (sent before the outbox existed).

    A failed row starts a fresh round of MAX_ATTEMPTS attempts, due now. A row
    that is still pending (waiting for its next retry) is simply made due now;
    its attempt count is kept. Either way the worker sends it, so there is
    still only one sender for the event and no double sending.
    """
    get_subscription(db, subscription_id)
    delivery = webhook_repository.get_delivery(db, delivery_id)
    if delivery is None or delivery.subscription_id != subscription_id:
        raise DeliveryNotFound(delivery_id)

    if delivery.success or webhook_repository.event_was_delivered(
        db, subscription_id, delivery.event_id
    ):
        raise DeliveryAlreadySucceeded()

    row = webhook_repository.get_outbox_row(db, subscription_id, delivery.event_id)
    if row is None:
        raise DeliveryNotResendable()
    if row.status == OutboxStatus.SENT.value:  # sent, even if its attempt row is gone
        raise DeliveryAlreadySucceeded()

    now = webhook_outbox.utcnow()
    if row.status == OutboxStatus.FAILED.value:
        row.status = OutboxStatus.PENDING.value
        row.attempts = 0
        row.last_error = None
    row.next_attempt_at = now
    webhook_repository.save(db)
    db.refresh(row)

    logger.info(
        "Webhook delivery queued for resend webhook_id=%s delivery_id=%s event_id=%s",
        subscription_id, delivery_id, row.event_id,
    )
    return row
