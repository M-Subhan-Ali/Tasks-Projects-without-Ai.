# Webhook limits: BackgroundTasks vs the outbox

## How webhooks worked before (FastAPI BackgroundTasks)

```
POST /users ──► service saves user ──► COMMIT ──► response 201 sent
                                                     │
                                                     ▼
                     background task, in the SAME process, in memory:
                     POST to receiver; on failure sleep 1 s, 2 s, 4 s and retry (4 attempts)
```

The only record that "an event must be sent" was a Python function call waiting in the API process's memory.

## What goes wrong

| Situation | What happened with BackgroundTasks |
|---|---|
| **Restart** (deploy, `docker compose up --build`, crash-loop) | Every task that was queued or mid-retry lives in memory and is **gone**. The users were saved, but the receivers never hear about them. Nothing in the database says an event is missing, so nobody can even tell. |
| **Receiver outage** (down for 10 minutes) | 4 attempts over about 7 seconds (1 + 2 + 4 s), then it gives up for good. Any outage longer than about 7 s loses the event. There was no way to resend it later. |
| **Slow receiver** (answers in 5 s, or times out) | The retries `time.sleep()` inside the API's worker threads. Each event can hold a thread for up to about 4 × 5 s + 7 s = **27 s**. A burst of user changes fills the thread pool, and **normal API requests start waiting**. A slow outside system makes our API slow. |
| **Crash right after the COMMIT** (before or while the task runs) | The user change is committed, but the event existed only in memory, so it is **lost**. The database and the receivers now disagree, and nothing will ever fix it. (The opposite problem also existed in principle: if the event could have been sent before the commit, and the commit then failed, receivers would hear about a user that doesn't exist.) |

The root cause of all four: **the database change is durable, but the promise to send the event is not.**

## The outbox pattern

```
POST /users ──► one transaction:  INSERT users ...
                                  INSERT webhook_outbox (one row per subscription, status 'pending')
                                  COMMIT          ◄── both saved, or neither
            ──► response 201 (nothing sent from the API)

scripts/webhook_worker.py (separate process, `worker` in Docker Compose), every 2 s:
   claim a due row (lease 2 min) ──► POST ──► save the attempt in webhook_deliveries
        2xx                    → status 'sent'
        failure, attempt < 6   → next_attempt_at = now + 1 min / 5 min / 30 min / 2 h / 2 h
        6th failure or blocked → status 'failed' (an admin can resend it)
```

Code:
- `app/models.py`: the `WebhookOutbox` model.
- `alembic/versions/0008_create_webhook_outbox.py`: the migration that creates the table.
- `app/services/user_service.py`: `_save_with_event` writes the user and its event in one transaction.
- `app/services/webhook_outbox.py`: `enqueue` and `run_once`.
- `app/repositories/webhook_repository.py`: `claim_next_outbox_row`.
- `scripts/webhook_worker.py`: the worker loop.

## How the outbox fixes each limit

| Situation | With the outbox |
|---|---|
| **Restart** | The event is a **row in the database**, committed with the user. A restart of the API or the worker loses nothing. When the worker starts again, it finds the `pending` rows and sends them. *(Test: `test_events_wait_in_the_outbox_until_a_worker_runs`.)* |
| **Receiver outage** | Retries are spread over about **4.5 hours** (1 min, 5 min, 30 min, 2 h, 2 h, for 6 attempts), and they wait in the database, not in a sleeping thread. If the receiver is down even longer, the row ends as `failed`, visible in `/deliveries`. `POST /webhooks/{id}/deliveries/{delivery_id}/resend` puts it back, with the same `event_id`. *(Tests: `test_failed_attempt_waits_for_the_backoff`, `test_failed_after_6_attempts`, `test_webhook_resend.py`.)* |
| **Slow receiver** | The API **never** talks to the receiver: a request does two INSERTs and returns. Only the worker waits on the slow receiver, and the 5 s timeout is still enforced. API latency no longer depends on anyone else's server. *(Test: `test_a_slow_or_broken_receiver_never_slows_the_api`.)* |
| **Crash right after the COMMIT** | The commit that saves the user **also** saves the event, so there is no moment when one exists without the other. If writing the outbox fails, the user change is rolled back too. *(Tests: `test_outbox_row_is_created_with_the_user`, `test_no_row_when_the_creation_fails`, `test_no_user_when_the_event_cannot_be_queued`.)* If the **worker** crashes in the middle of a send, its claim (lease) runs out after 2 minutes and the row is retried. *(Test: `test_worker_survives_a_crash_in_the_middle_of_a_send`.)* |

### The trade-off: at least once, not exactly once

The worker can crash **after** the receiver accepted the event but **before** it saved "sent". The row is then still pending, and the event is sent again. Receivers must therefore ignore a repeated `event_id`. Ours does (`scripts/webhook_receiver.py`), and the `event_id` never changes across retries and resends.
Exactly-once delivery over a network isn't possible. "At least once, plus a stable id for de-duplication" is the standard answer.

## What happens if two workers run at once

It's safe: each row is sent by **one** worker at a time. A second worker simply shares the load.

1. **Claiming is a compare-and-set.** `claim_next_outbox_row` picks a due row, then runs
   `UPDATE webhook_outbox SET locked_by = :me, locked_until = now + 2 min WHERE id = :id AND status = 'pending' AND next_attempt_at <= now AND (locked_until IS NULL OR locked_until < now)`.
   If the other worker claimed that row a moment earlier, the `WHERE` no longer matches, **0 rows** change, and this worker moves on to the next row.
2. **PostgreSQL (Docker)** also uses `SELECT … FOR UPDATE SKIP LOCKED`. While worker A is claiming a row, worker B doesn't even wait for it: it skips to the next row. Two workers therefore pick different rows instead of racing for the same one.
3. **SQLite** ignores `FOR UPDATE`, but it allows only one writing transaction at a time, so the conditional `UPDATE` alone decides who wins.
4. **Finishing checks ownership:** `UPDATE … WHERE id = :id AND locked_by = :me`. A worker that was so slow its lease ran out, and another worker took the row, still records its attempt, because it really happened. It does **not** overwrite the new owner's state. *(Test: `test_a_worker_that_lost_its_claim_does_not_overwrite_the_new_owner`.)*

*(Test: `test_two_workers_never_claim_the_same_row`. Two sessions claim at once and get two different rows; a third claim finds nothing.)*

The one remaining duplicate case is the lease running out while the first worker is **still** sending. With a 5 s timeout and a 2 min lease, that only happens if a worker freezes for minutes. Even then, the receiver de-duplicates by `event_id`.

What two workers do **not** guarantee is **global order**. Worker A may send event 1 while worker B sends event 2, so they can arrive out of order. Each payload carries the event's `timestamp`, so receivers that care can order by it. With one worker, rows are sent oldest first.

## Running it

- **Docker:** `docker compose up --build` starts `db`, `backend`, `worker` and `frontend`. Run `docker compose logs -f worker` to watch the deliveries.
- **Demo receiver:** in Docker it has to run inside the **worker** container, because the worker now sends the requests and `localhost:9000` must be its own localhost:
  `docker compose exec -e WEBHOOK_SECRET=whsec_... worker python -m scripts.webhook_receiver`
- **Locally** (SQLite): run `uvicorn app.main:app --reload` in one terminal and `python -m scripts.webhook_worker` in another.
