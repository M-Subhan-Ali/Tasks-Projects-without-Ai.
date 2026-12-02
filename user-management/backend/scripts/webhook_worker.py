"""The webhook worker: sends the events waiting in the webhook_outbox table.

The API never sends webhooks itself any more. It only writes outbox rows, in
the same transaction as the user change. This process, running on its own,
picks up every row that is due, sends it, and records the attempt:

    2xx                     -> sent
    failure                 -> retried after 1 min, 5 min, 30 min, 2 h, 2 h
    6th failure, or blocked -> failed (an admin can resend it later)

Run it next to the API (same DATABASE_URL, JWT_SECRET and ALLOW_LOCAL_WEBHOOKS
as the API: it reads the same settings):

    python -m scripts.webhook_worker

In Docker Compose it is the `worker` service. Stop it with Ctrl+C or
`docker compose stop worker`: it finishes the event it is sending, then exits.
Nothing is lost by stopping or crashing: unsent rows stay in the database and
are sent when a worker runs again (a row it had claimed is released after
LEASE, two minutes). Running two workers at once is safe: see
webhook_repository.claim_next_outbox_row.
"""

import logging
import signal
import threading
from types import FrameType

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.database import SessionLocal
from app.logging_config import configure_logging
from app.services import webhook_outbox

logger = logging.getLogger("webhook_worker")

# How long to sleep when nothing was due. Events are sent within this delay.
POLL_SECONDS = 2.0
# After a database error (e.g. PostgreSQL restarting, or the tables not
# created yet because the API is still running its migrations), wait longer.
ERROR_PAUSE_SECONDS = 10.0


def run_forever(
    session_factory: sessionmaker[Session],
    stop: threading.Event,
    poll_seconds: float = POLL_SECONDS,
) -> None:
    """Loop until `stop` is set. A failing round is logged, never fatal."""
    worker_id = webhook_outbox.new_worker_id()
    logger.info("Webhook worker started worker_id=%s poll=%ss", worker_id, poll_seconds)

    while not stop.is_set():
        try:
            sent = webhook_outbox.run_once(session_factory, worker_id)
        except SQLAlchemyError:
            # Not fatal: the rows are still in the database for the next round.
            logger.exception("Database error in the webhook worker; retrying in %ss", ERROR_PAUSE_SECONDS)
            stop.wait(ERROR_PAUSE_SECONDS)
            continue

        if sent == 0:
            stop.wait(poll_seconds)  # sleeps, but wakes at once on a stop signal

    logger.info("Webhook worker stopped worker_id=%s", worker_id)


def main() -> None:
    configure_logging()
    stop = threading.Event()

    def request_stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("Stop requested (%s): finishing the current event", signal.Signals(signum).name)
        stop.set()

    # SIGTERM is what `docker compose stop` sends; SIGINT is Ctrl+C.
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    run_forever(SessionLocal, stop)


if __name__ == "__main__":
    main()
