# Backend Flow: an admin creates a user (`POST /users`)

This follows **one request** through the backend, from the cookie the browser
sends to the HTTP response, and the webhook that runs after the response.
Every stage names the real file and function.

```
Cookie → Middleware → get_current_account → require_role → Router → Service
       → Repository → Database Commit → Background Webhook → HTTP Response
```

The request used throughout:

```http
POST /users HTTP/1.1
Host: localhost:8000
Origin: http://localhost:5173
Cookie: access_token=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIiwicm9sZSI6ImFkbWluIiwiaWF0Ijox...
X-Request-ID: 5abf10d0-b38c-4640-b79d-1f4953c64672
Content-Type: application/json

{"name": "Ali Raza", "email": "Ali.Raza@Example.com", "phone": "0321-1234567",
 "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department_id": 1}
```

The SQL statements and log lines below were recorded from this exact request,
sent to the real app with a fresh SQLite database (see "Recorded trace" at the end).

## Overview

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant MW as Middleware<br/>(CORS + request_logging_middleware)
    participant DEP as dependencies.py
    participant R as routers/users.py
    participant S as services/user_service.py
    participant REPO as repositories/user_repository.py
    participant DB as Database
    participant BG as services/webhook_delivery.py

    B->>MW: POST /users + Cookie: access_token=JWT
    MW->>DEP: request (with request_id)
    DEP->>DB: SELECT account WHERE id = sub
    DEP->>DEP: get_current_account → require_role(admin, editor)
    DEP->>R: create_user(user_data, db, background_tasks, session_factory)
    R->>S: user_service.create_user(db, user_data)
    S->>DB: email free? department exists?
    S->>REPO: add_user(db, user)
    REPO->>DB: INSERT INTO users ... ; COMMIT ; SELECT (refresh)
    REPO-->>S: User (with id)
    S-->>R: User
    R->>R: UserResponse.from_model(user), queue webhook
    R-->>MW: 201 + JSON
    MW-->>B: 201 Created + X-Request-ID
    Note over BG: runs AFTER the response was sent
    MW->>BG: deliver_event(session_factory, "user.created", user)
    BG->>DB: subscriptions for user.created
    BG->>BG: sign, POST to receiver, retry if needed
    BG->>DB: INSERT INTO webhook_deliveries ; COMMIT
```

One thing about the order in the brief: the webhook is **queued** before the
response (stage 9), but it **runs** after the response has been sent (stage 10).
The user never waits for the receiver.

---

## Stage 1. Cookie

| | |
|---|---|
| **File** | Set by `app/routers/auth.py` → `login()`; sent by the browser (`frontend/src/services/apiClient.ts` → `request()`) |
| **Function** | `login()` calls `response.set_cookie(...)`; on every later call the frontend's `fetch(..., { credentials: "include" })` sends it |
| **What it does** | Carries the JWT from the browser to the API on every request, without JavaScript ever reading it |
| **Data it receives** | At login: the JWT from `auth_service.login()`. On this request: nothing; the browser attaches it by itself |
| **What happens next** | The request, with `Cookie: access_token=<JWT>`, reaches the server and enters the middleware |

When the admin logged in, `login()` answered with:

```
Set-Cookie: access_token=<JWT>; HttpOnly; Max-Age=1800; Path=/; SameSite=strict; Secure
```

The browser stores it and sends it back on every request to `localhost:8000`.
The frontend (`localhost:5173`) can't read it (`HttpOnly`), it only tells
`fetch` to include it with `credentials: "include"`. `SameSite=strict` still
allows it here, because `localhost:5173` and `localhost:8000` are the **same
site** (a site ignores the port).

The JWT inside it has a payload like this (it is signed, not encrypted, so
anyone can read it; `iat`/`exp` are Unix seconds, 30 minutes apart):

```json
{"sub": "1", "role": "admin", "iat": 1796044612, "exp": 1796046412}
```

Before the real `POST`, the browser sends a CORS **preflight** (`OPTIONS /users`),
because the request is cross-origin and has `Content-Type: application/json`.
`CORSMiddleware` answers it on its own (stage 2); it never reaches the router.

---

## Stage 2. Middleware

| | |
|---|---|
| **File** | `app/main.py` (registration), `app/middleware.py` |
| **Function** | `CORSMiddleware` (Starlette), then `request_logging_middleware(request, call_next)` |
| **What it does** | CORS: checks the `Origin` and adds the `Access-Control-Allow-*` headers. Logging: gives the request an ID, times it, logs one line, and turns any unexpected crash into a clean 500 |
| **Data it receives** | The raw ASGI request: method, path, headers (cookie, `Origin`, `X-Request-ID`), body not yet read |
| **What happens next** | `await call_next(request)` passes the request to FastAPI's router, which matches `POST /users` and starts solving the route's dependencies |

`main.py` adds two middlewares. The **last one added is the outermost**:

```python
app.add_middleware(BaseHTTPMiddleware, dispatch=request_logging_middleware)  # inner
app.add_middleware(CORSMiddleware, allow_origins=[FRONTEND_URL], allow_credentials=True, ...)  # outer
```

So a request goes `CORSMiddleware → request_logging_middleware → router`, and the
response comes back the other way. Because logging is inside CORS, even the 500
that logging creates still gets CORS headers, so the browser can read it.

`request_logging_middleware` in `app/middleware.py`:

1. `resolve_request_id(request.headers.get("X-Request-ID"))`: keeps the
   frontend's ID if it is a valid UUID, otherwise makes a new `uuid4`.
2. `request_id_var.set(request_id)`: a context variable. From now on **every log
   line** written while handling this request (services, dependencies, and even
   the background webhook) carries `request_id=5abf10d0-...`.
3. Starts a timer, then `response = await call_next(request)`.
4. If the route raised something unexpected, logs the traceback and returns
   `{"detail": "Internal server error", "request_id": ...}` with status 500.
5. On the way out: adds the `X-Request-ID` header and logs
   `POST /users 201 38ms` (method, path, status, time, never bodies or headers).

---

## Stage 3. `get_current_account`

| | |
|---|---|
| **File** | `app/dependencies.py` (calls `app/services/auth_service.py`, `app/security.py`, `app/repositories/account_repository.py`) |
| **Function** | `get_current_account(request, credentials, db)` → `auth_service.get_account_from_token(db, token)` → `security.decode_access_token(token)` → `account_repository.get_by_id(db, account_id)` |
| **What it does** | Authentication: who is calling? Reads the token, checks it, and loads the account from the database |
| **Data it receives** | `request` (for the cookie), `credentials` (an `Authorization: Bearer` header, if any, from `HTTPBearer(auto_error=False)`), `db` (a `Session` from `get_db()`) |
| **What happens next** | Returns the `Account` ORM object (id 1, role `admin`). FastAPI caches it for this request and passes it to `require_role`'s inner function |

How FastAPI gets here: `routers/users.py` creates the router with a
**router-level dependency**:

```python
router = APIRouter(prefix="/users", tags=["Users"], dependencies=[Depends(get_current_account)])
```

so this runs for every `/users` route, before the route's own dependencies.

Step by step:

1. **`get_db()`** (`app/database.py`) runs first, because `get_current_account`
   needs `db`. It opens `SessionLocal()` and `yield`s it. FastAPI **caches** the
   result per request, so this same session is later given to the route too.
2. `token = request.cookies.get("access_token")`. If there is no cookie, it uses the
   Bearer header instead (Postman, scripts, tests).
3. No token at all → `raise NotAuthenticated()` → **401** `Not authenticated`.
4. `auth_service.get_account_from_token(db, token)`:
   - `decode_access_token(token)` calls
     `jwt.decode(token, JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "exp", "iat"]})`.
     It recomputes the HMAC-SHA256 signature with `JWT_SECRET` and compares,
     refuses any algorithm but HS256, checks `exp` is in the future, and
     requires the three claims.
   - `ExpiredSignatureError` → **401** `Token has expired`;
     any other `InvalidTokenError` (bad signature, malformed, `alg: none`, missing
     claim) or a non-numeric `sub` → **401** `Invalid token`.
   - `account_repository.get_by_id(db, 1)` → `db.get(Account, 1)`:

     ```sql
     SELECT accounts.id, accounts.email, accounts.hashed_password, accounts.role, accounts.created_at
     FROM accounts WHERE accounts.id = ?            -- (1,)
     ```

   - No row (the account was deleted after login) → **401** `Invalid token`.
5. Returns the `Account`.

The role used later comes from **this database row**, not from the `role` claim in
the token. A demoted admin loses admin rights at once, even with an old token.

---

## Stage 4. `require_role`

| | |
|---|---|
| **File** | `app/dependencies.py`, used in `app/routers/users.py` |
| **Function** | `require_role(Role.ADMIN, Role.EDITOR)` (the factory) returns `check_role(account)` (the dependency FastAPI really calls) |
| **What it does** | Authorization: may this account do this? Compares `account.role` with the allowed roles |
| **Data it receives** | `account: CurrentAccount`, the `Account` from stage 3 (taken from FastAPI's per-request cache, not loaded again) |
| **What happens next** | The admin is allowed, so `check_role` returns the account and FastAPI moves on to validating the body and calling the route function |

`require_role` runs **once, when `routers/users.py` is imported**, not per request:

```python
ADMIN_ONLY      = [Depends(require_role(Role.ADMIN))]               # DELETE
ADMIN_OR_EDITOR = [Depends(require_role(Role.ADMIN, Role.EDITOR))]  # POST, PUT, PATCH

@router.post("", response_model=UserResponse, status_code=201, dependencies=ADMIN_OR_EDITOR)
def create_user(...): ...
```

It builds `allowed = {"admin", "editor"}` and returns the inner function
`check_role`, which remembers `allowed` (a closure). On each request:

```python
def check_role(account: CurrentAccount) -> Account:
    if account.role not in allowed:      # "admin" in {"admin", "editor"} → allowed
        logger.warning("Permission denied account_id=%s role=%s required=%s", ...)
        raise PermissionDenied()         # → 403
    return account
```

`check_role` itself depends on `CurrentAccount` (`get_current_account`), so
authentication (401) is always checked **before** the role (403). A viewer
would get **403** `You do not have permission to perform this action` here, and
nothing below would run.

---

## Stage 5. Router

| | |
|---|---|
| **File** | `app/routers/users.py` (body rules in `app/schemas.py`) |
| **Function** | `create_user(user_data, db, background_tasks, session_factory)` |
| **What it does** | The HTTP layer only: receives the validated body, calls the service, converts the result to the API shape, queues the webhook, returns the response. No SQL, no business rules |
| **Data it receives** | `user_data: UserCreate` (validated body), `db: Session` (the cached session from `get_db`), `background_tasks: BackgroundTasks`, `session_factory` (from `get_session_factory()`, i.e. `SessionLocal`) |
| **What happens next** | Calls `user_service.create_user(db, user_data)` |

Before `create_user` is called, FastAPI turns the JSON body into a `UserCreate`
(`app/schemas.py`). Pydantic runs every rule and collects **all** errors:

| Field | Rule | Our request |
|---|---|---|
| `name` | 2–100 chars, `_check_name`: letters, spaces, `. ' -` | `Ali Raza` ✅ |
| `email` | `EmailStr`, then `_normalize_email`: ≤ 100 chars, **lowercased** | `Ali.Raza@Example.com` → `ali.raza@example.com` |
| `phone` | `_check_phone`: digits/spaces/`+ - ( )`, 7–15 digits | `0321-1234567` ✅ |
| `city` | optional, same rule as name | `Lahore` ✅ |
| `company` | `Company` with `name` 2–100 chars | ✅ |
| `department_id` | optional, `> 0` (existence is checked in the service) | `1` ✅ |

`str_strip_whitespace=True` also trims spaces. Any failure →
`RequestValidationError` → `validation_error_handler` in `main.py` → **422**
listing every bad field. The route function is never called.

The route itself is three lines:

```python
def create_user(user_data: UserCreate, db: DbSession, background_tasks: BackgroundTasks,
                session_factory: SessionFactory) -> UserResponse:
    user = UserResponse.from_model(user_service.create_user(db, user_data))
    _queue_webhook(background_tasks, session_factory, WebhookEvent.USER_CREATED, user)
    return user
```

`create_user` is a plain `def`, not `async def`, so FastAPI runs it in a worker
thread. Its blocking database calls don't stop the server from handling other
requests.

---

## Stage 6. Service

| | |
|---|---|
| **File** | `app/services/user_service.py` |
| **Function** | `create_user(db, user_data)`, with `_ensure_email_available()`, `_ensure_department_exists()`, `_to_column_values()`, `_raise_if_duplicate_email()` |
| **What it does** | The business rules: the email must not belong to another active user, the department must exist, and the API shape is mapped to table columns. It never imports FastAPI: it raises our own exceptions |
| **Data it receives** | `db: Session` and `user_data: UserCreate` |
| **What happens next** | Builds a `User` ORM object and calls `user_repository.add_user(db, user)` |

```python
def create_user(db: Session, user_data: UserCreate) -> User:
    _ensure_email_available(db, user_data.email)
    _ensure_department_exists(db, user_data.department_id)

    user = User(**_to_column_values(user_data.model_dump()))

    try:
        user = user_repository.add_user(db, user)
    except IntegrityError as error:
        _raise_if_duplicate_email(error, user_data.email)
        raise

    logger.info("User created user_id=%s", user.id)
    return user
```

1. **`_ensure_email_available`** → `user_repository.email_exists(db, email)`:

   ```sql
   SELECT users.id FROM users
   WHERE lower(users.email) = ? AND users.is_deleted IS 0      -- ('ali.raza@example.com',)
   ```

   Only **active** users count, so a deleted user's email can be reused. Found →
   `EmailAlreadyExists` → **409**.
2. **`_ensure_department_exists`** → `department_repository.get(db, 1)`:

   ```sql
   SELECT departments.id, departments.name, departments.created_at
   FROM departments WHERE departments.id = ?                   -- (1,)
   ```

   Not found → `UnknownDepartment` → **422** on the `department_id` field.
3. **`_to_column_values`**: the API has `"company": {"name": "Cloud Pacer"}`, the
   table has one column `company_name`, so it becomes `company_name="Cloud Pacer"`.
4. `User(name=..., email=..., phone=..., city=..., company_name=..., department_id=1)`:
   a Python object, **not in the database yet**, `id` is `None`.

The exceptions (`EmailAlreadyExists`, `UnknownDepartment`, ...) are turned into
HTTP responses in one place: `app_error_handler` + `APP_ERROR_STATUS_CODES` in
`main.py`.

---

## Stage 7. Repository

| | |
|---|---|
| **File** | `app/repositories/user_repository.py` |
| **Function** | `add_user(db, user)` → `_commit_and_refresh(db, user)` |
| **What it does** | The only layer that talks SQLAlchemy: adds the object to the session and commits |
| **Data it receives** | `db: Session` and the new `User` object (no id yet) |
| **What happens next** | `db.commit()` sends the INSERT and commits the transaction (stage 8) |

```python
def add_user(db: Session, user: User) -> User:
    db.add(user)                          # tracked by the session, nothing sent yet
    return _commit_and_refresh(db, user)

def _commit_and_refresh(db: Session, user: User) -> User:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()                     # the session is unusable until rolled back
        raise
    db.refresh(user)
    return user
```

`db.add()` only marks the object as *pending*. The SQL is sent at the commit.

---

## Stage 8. Database commit

| | |
|---|---|
| **File** | `app/repositories/user_repository.py` (the database: `users` table from `app/models.py` and Alembic migrations) |
| **Function** | `db.commit()` and `db.refresh(user)` inside `_commit_and_refresh()` |
| **What it does** | Writes the row for good, lets the database enforce its rules, then reloads the row so the object has its new `id` and defaults |
| **Data it receives** | The pending `User` in the session |
| **What happens next** | The saved `User` goes back up: repository → service → router |

What `commit()` sends (recorded):

```sql
INSERT INTO users (name, email, phone, city, company_name, is_deleted, deleted_at, department_id)
VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
-- ('Ali Raza', 'ali.raza@example.com', '0321-1234567', 'Lahore', 'Cloud Pacer', 0, None, 1)
COMMIT
```

- The **partial unique index** `uq_users_email_active` (`UNIQUE(email) WHERE
  is_deleted = 0`, migration 0005) is checked by the database itself. If another
  request inserted the same email between stage 6's check and this INSERT, the
  database refuses with `IntegrityError`. `_commit_and_refresh` rolls back and
  re-raises, and the service's `_raise_if_duplicate_email` uses
  `db_errors.is_unique_violation()` to confirm it was this index (constraint name
  on PostgreSQL, message text on SQLite) and raises `EmailAlreadyExists` → **409**,
  not a 500.
- After `COMMIT`, SQLAlchemy **expires** every object in the session
  (`expire_on_commit=True`), because the database may have changed values.
  `db.refresh(user)` reloads it at once:

  ```sql
  SELECT users.id, users.name, users.email, users.phone, users.city, users.company_name,
         users.is_deleted, users.deleted_at, users.department_id
  FROM users WHERE users.id = ?                              -- (1,)
  ```

- Back in the service: `logger.info("User created user_id=1")`.
- Back in the router: `UserResponse.from_model(user)` reads `user.department`. The
  department object was expired by the commit, so SQLAlchemy loads it again:

  ```sql
  SELECT departments.id, departments.name, departments.created_at
  FROM departments WHERE departments.id = ?                  -- (1,)
  ```

  `from_model` turns the flat row into the API shape:
  `company_name` → `{"company": {"name": ...}}` and the department → `{"id", "name"}`.

---

## Stage 9. Background webhook

| | |
|---|---|
| **File** | Queued in `app/routers/users.py`; runs in `app/services/webhook_delivery.py` (with `app/repositories/webhook_repository.py`, `app/safe_http.py`, `app/url_safety.py`) |
| **Function** | `_queue_webhook()` → `background_tasks.add_task(webhook_delivery.deliver_event, ...)`; later `deliver_event()` → `_deliver_with_retries()` → `_attempt()` → `sign()` |
| **What it does** | Tells every subscribed receiver "a user was created", with a signed POST, retries and a saved record of every attempt |
| **Data it receives** | `session_factory` (`SessionLocal`), `event = "user.created"`, `user = UserResponse.model_dump()` (a plain dict) |
| **What happens next** | **Queuing** returns at once, and the router returns the response (stage 10). The task **runs** after the response has been sent |

**Queuing (inside the request):**

```python
def _queue_webhook(background_tasks, session_factory, event, user):
    background_tasks.add_task(webhook_delivery.deliver_event, session_factory, event.value, user.model_dump())
```

Nothing is sent yet. If the service had raised (409, 422...), this line would never
run, so a failed create never sends an event. The task gets a **plain dict**, not
the ORM object, and a **session factory**, not the request's session. The task
must not depend on the request's session or objects, so it opens its own.

**Running (after the response):** `deliver_event(session_factory, "user.created", user)`

1. `event_id = str(uuid.uuid4())`: one ID for this event, the same in every retry.
2. `build_payload(...)` → `{"event_id", "event", "timestamp", "data": user}`, and
   `json.dumps(...)` **once**: the signature must match the exact bytes sent.
3. `with session_factory() as db:` opens a new session, and
   `webhook_repository.list_subscriptions_for_event(db, "user.created")`:

   ```sql
   SELECT webhook_subscriptions.id, webhook_subscriptions.url, webhook_subscriptions.events,
          webhook_subscriptions.secret, webhook_subscriptions.created_at
   FROM webhook_subscriptions ORDER BY webhook_subscriptions.id
   ```

   (filtered in Python by `event in sub.events`). No subscriptions → return.
4. `create_http_client()` → `safe_http.create_guarded_client(5.0, ALLOW_LOCAL_WEBHOOKS)`:
   5-second timeout, no redirects, no proxy, and a `GuardedBackend` that resolves
   the host and refuses loopback/private/link-local IPs **on every connection**
   (SSRF and DNS rebinding).
5. For each subscription, `_deliver_with_retries()` makes up to **4 attempts**
   (1 + 3 retries, waiting 1, 2, 4 s). Each `_attempt()`:
   - `timestamp = str(int(time.time()))`, then
     `sign(secret, timestamp, body)` = `"sha256=" + HMAC-SHA256(secret, f"{timestamp}.{body}")`;
   - `client.post(url, content=body, headers={X-Webhook-Event, X-Webhook-Timestamp, X-Webhook-Signature})`;
   - 2xx = success; other status, timeout, connection error = failure; a
     destination blocked by the guard = failure that is **not retried**.
6. Every attempt is saved with `webhook_repository.add_delivery(db, delivery)`:

   ```sql
   INSERT INTO webhook_deliveries (subscription_id, event_id, event, attempt, success,
                                   status_code, error, duration_ms)
   VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id, created_at
   -- (1, '6170e4f5-...', 'user.created', 1, 1, 200, None, 1)
   COMMIT
   ```

   The admin can read these with `GET /webhooks/{id}/deliveries`.

---

## Stage 10. HTTP response

| | |
|---|---|
| **File** | FastAPI (serialization), `app/middleware.py`, `app/main.py` (CORS) |
| **Function** | `create_user` returns `user`; FastAPI validates it against `response_model=UserResponse`; `request_logging_middleware` finishes; `CORSMiddleware` adds headers |
| **What it does** | Turns the returned `UserResponse` into JSON with status 201 and sends it to the browser |
| **Data it receives** | The `UserResponse` object returned by the router |
| **What happens next** | The browser gets the response, the frontend updates the table. **Then** the background webhook runs (stage 9), and **then** FastAPI closes the request's `get_db` session |

What the browser receives (body and `x-request-id` from the recorded run; the
`access-control-*` headers are what the API adds for `Origin: http://localhost:5173`,
checked separately; `content-length` and `date` left out):

```http
HTTP/1.1 201 Created
content-type: application/json
x-request-id: 5abf10d0-b38c-4640-b79d-1f4953c64672
access-control-allow-origin: http://localhost:5173
access-control-allow-credentials: true
access-control-expose-headers: X-Request-ID

{"id": 1, "name": "Ali Raza", "email": "ali.raza@example.com", "phone": "0321-1234567",
 "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department": {"id": 1, "name": "Engineering"}}
```

- **201**, from `status_code=status.HTTP_201_CREATED` on the route.
- `response_model=UserResponse` decides which fields are sent; there is no
  `is_deleted` or `deleted_at` in it, so they never leave the server.
- The email is lowercase: it was normalised in stage 5.
- On the way out, `request_logging_middleware` sets `X-Request-ID` and logs the
  request line; `CORSMiddleware` adds the `Access-Control-*` headers so the
  browser lets the frontend read the response (and the `X-Request-ID` header).

When things end (from FastAPI's `request_response()` in `fastapi/routing.py`):
the response is sent, **then** the background tasks run (Starlette's
`Response.__call__` awaits `self.background` after sending the body), and **then**
the request's dependency exit stack closes, which runs `get_db()`'s `finally:
db.close()`. The recorded log shows the order:

```
INFO [app.services.user_service] request_id=5abf10d0-... User created user_id=1
INFO [app.requests]              request_id=5abf10d0-... POST /users 201 38ms
INFO [app.services.webhook_delivery] request_id=5abf10d0-... Delivering user.created event_id=6170e4f5-... to 1 webhook(s)
INFO [app.services.webhook_delivery] request_id=5abf10d0-... Webhook delivered webhook_id=1 event=user.created attempt=1 status=200
```

The request is logged as finished (`201 38ms`) **before** the delivery starts, and
the delivery lines still carry the same `request_id`, so one search for that ID
finds the whole story.

---

## Where the request can stop

| Stage | Check | Result |
|---|---|---|
| 1–2 | Origin not allowed | CORS headers missing → the **browser** blocks the response |
| 2 | Body is not valid JSON | 422 `JSON decode error`, even without a token: FastAPI parses the JSON before it solves the dependencies (field *contents* are validated after the auth checks) |
| 3 | No cookie / Bearer header | 401 `Not authenticated` |
| 3 | Bad signature, `alg` not HS256, missing claim | 401 `Invalid token` |
| 3 | `exp` in the past | 401 `Token has expired` |
| 3 | Account deleted since login | 401 `Invalid token` |
| 4 | Role is `viewer` | 403 `You do not have permission to perform this action` |
| 5 | A field breaks a schema rule | 422, every bad field listed |
| 6 | Email used by an **active** user | 409 `This email already exists` |
| 6 | `department_id` doesn't exist | 422, field `department_id` |
| 8 | Same email inserted by a parallel request | `IntegrityError` → rollback → 409 |
| any | Unexpected exception | 500 `{"detail": "Internal server error", "request_id": ...}`, traceback in the log |
| 9 | Receiver down or blocked | **Doesn't affect the response.** Saved as failed deliveries |

In every error case before stage 9, the webhook is never queued.

## Recorded trace

Everything recorded for this one request, in order (SQLite, fresh database, one
webhook subscription for `user.created` whose receiver was mocked to answer 200):

```sql
-- stage 3: get_current_account
SELECT accounts.* FROM accounts WHERE accounts.id = ?                          -- (1,)
-- stage 6: service checks
SELECT users.id FROM users WHERE lower(users.email) = ? AND users.is_deleted IS 0  -- ('ali.raza@example.com',)
SELECT departments.* FROM departments WHERE departments.id = ?                 -- (1,)
-- stage 8: commit and refresh
INSERT INTO users (name, email, phone, city, company_name, is_deleted, deleted_at, department_id)
  VALUES (...) RETURNING id
COMMIT
SELECT users.* FROM users WHERE users.id = ?                                   -- refresh
SELECT departments.* FROM departments WHERE departments.id = ?                 -- user.department in from_model
-- (response sent here)
-- stage 9: background webhook, in its own session
SELECT webhook_subscriptions.* FROM webhook_subscriptions ORDER BY webhook_subscriptions.id
INSERT INTO webhook_deliveries (...) VALUES (...) RETURNING id, created_at
COMMIT
ROLLBACK   -- the webhook session closes (nothing left to undo)
ROLLBACK   -- the request's get_db session closes, after the background task
```

The two `ROLLBACK`s at the end are normal: closing a session gives its connection
back to the pool with a rollback, and there was nothing left to undo.
