# User Management API (backend)

A REST API for managing users, departments and webhooks, built with **FastAPI**,
**SQLAlchemy 2**, **Pydantic v2** and **Alembic**. Logins use a JWT in an
`HttpOnly` cookie, passwords are hashed with **Argon2id**, and every route is
protected by role (`admin` / `editor` / `viewer`). It runs on **SQLite** locally
and **PostgreSQL** in Docker.

This page takes a new developer from a fresh clone to a running, tested backend.
The other docs explain how it works:

| Doc | What it covers |
|---|---|
| [`API_TESTS.md`](API_TESTS.md) | Every endpoint, with curl commands and real responses (104 requests) |
| [`BACKEND_FLOW.md`](BACKEND_FLOW.md) | One `POST /users`, from the cookie to the response and the webhook |
| [`AUTH_FLOW.md`](AUTH_FLOW.md) | Registration, login, JWT, cookie, roles, expired tokens |
| [`CODE_WALKTHROUGH.md`](CODE_WALKTHROUGH.md) | Eight key functions explained in detail |
| [`AUTH_NOTES.md`](AUTH_NOTES.md), [`WEBHOOKS.md`](WEBHOOKS.md), [`RELATIONS.md`](RELATIONS.md) | Security decisions, webhook payload/signature/receiver, queries and N+1 |
| [`../PROJECT_GUIDE.md`](../PROJECT_GUIDE.md) | The whole project, frontend included |

---

## Setup

The commands are for **Windows PowerShell**, run from the `backend/` folder. The
macOS / Linux version is given where it differs.

### 1. Prerequisites

| Tool | Version | Check with | Needed for |
|---|---|---|---|
| Python | **3.11 or newer** (developed on 3.13) | `python --version` | Everything. FastAPI 0.165 and SQLAlchemy 2.1 need ≥ 3.11 |
| pip | comes with Python | `python -m pip --version` | Installing packages |
| Git | any recent | `git --version` | Getting the code |
| Docker Desktop | optional | `docker --version` | Only for PostgreSQL / the full stack ([Docker](#docker-and-postgresql)) |
| curl (Git Bash) | optional | `curl --version` | Running [`API_TESTS.md`](API_TESTS.md) by hand |

No database server is needed for local development: SQLite is a single file
(`backend/users.db`) and comes with Python.

### 2. Project setup

```powershell
git clone <repository-url>
cd "<repository>\user-management\backend"
```

Every command below runs from this `backend/` folder: `alembic.ini`, `.env` and the
`app` package are found relative to it.

### 3. Virtual environment

A virtual environment keeps this project's packages separate from every other
Python project on the machine.

```powershell
python -m venv venv                 # creates backend/venv/ (git-ignored)
.\venv\Scripts\Activate.ps1         # macOS / Linux: source venv/bin/activate
```

The prompt now starts with `(venv)`. Activate it again in **every new terminal**
before running the commands below.

> If PowerShell says *"running scripts is disabled on this system"*, allow scripts
> for your user once: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### 4. Installing dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

- `requirements.txt`: what the app needs to run: FastAPI, Uvicorn, SQLAlchemy,
  Alembic, Pydantic's email validator, PyJWT, argon2-cffi, python-dotenv, httpx2 /
  httpcore2 (webhook client), psycopg (PostgreSQL driver).
- `requirements-dev.txt`: the same plus **pytest**. Use this one for development.

Every version is pinned (`==`), so everyone gets the same packages. `httpx2` must
stay pinned exactly: `app/safe_http.py` relies on one of its internals (and a test
fails if an upgrade breaks it).

### 5. `.env` configuration

```powershell
Copy-Item .env.example .env         # macOS / Linux: cp .env.example .env
```

Then make a secret and paste it into `.env` as `JWT_SECRET=...`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Variable | Default in `.env.example` | What it does |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./users.db` | Which database. SQLite file locally; `postgresql+psycopg://user:pass@localhost:5432/user_management` for the Docker PostgreSQL |
| `FRONTEND_URL` | `http://localhost:5173` | The only origin CORS allows (the React app) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `LOG_SQL` | `false` | `true` prints every SQL statement. Debugging only: noisy, and shows query values |
| `JWT_SECRET` | `change-me-...` | Signs login tokens. **Required.** The app **refuses to start** if it is missing, shorter than 32 characters, or still the placeholder |
| `JWT_EXPIRE_MINUTES` | `30` | How long a login (token and cookie) lasts |
| `COOKIE_SECURE` | `true` | Marks the auth cookie `Secure` (HTTPS only; browsers treat `localhost` as secure, so it works in development). Set `false` only if your browser refuses the cookie on plain http |
| `ALLOW_LOCAL_WEBHOOKS` | `false` | Lets webhooks go to `localhost`. **Local development only.** See [below](#allow_local_webhooksfalse) |

- `.env` is git-ignored. **Never commit it**: it holds the JWT secret.
- `.env.example` is committed and lists every setting with a safe value.
- Settings are read once, at startup (`app/config.py`, `app/database.py`). After
  changing `.env`, **restart** the server.

### 6. Database setup

Nothing to install for SQLite: the first migration creates the file
`backend/users.db`.

To use PostgreSQL instead (from Docker, without running the whole stack):

```powershell
cd ..                                   # user-management/
Copy-Item .env.example .env             # once; set POSTGRES_PASSWORD and JWT_SECRET
docker compose up -d db                 # PostgreSQL 16 on localhost:5432
cd backend
```

and in `backend/.env`:

```
DATABASE_URL=postgresql+psycopg://user_management:<POSTGRES_PASSWORD>@localhost:5432/user_management
```

### 7. Running Alembic migrations

The **schema is created by Alembic only**. The app never calls `create_all()`,
so an empty database stays empty until you migrate it.

```powershell
alembic upgrade head          # apply every migration (0001 → 0007)
alembic current               # should print: 0007 (head)
```

| Migration | Change |
|---|---|
| `0001` | `users` table |
| `0002` | `users.city` (nullable) |
| `0003` | `accounts` table, `CHECK role IN ('admin','viewer')` |
| `0004` | `webhook_subscriptions`, `webhook_deliveries` |
| `0005` | email unique among **active** users only (partial index `uq_users_email_active`) |
| `0006` | `editor` role allowed |
| `0007` | `departments` table, `users.department_id` |

Optional: `python -m scripts.seed` adds sample users if the table is empty.

Other useful commands: `alembic history`, `alembic downgrade -1` (undo the last
one). To change the schema, see [Changing the schema](#changing-the-schema).

### 8. Running `create_admin`

`POST /auth/register` only ever creates **viewers**, so the first admin (and every
editor) is made from the command line:

```powershell
python -m scripts.create_admin --email admin@example.com
#   Password (min 8 characters):        ← hidden input
#   Repeat password:
#   Created admin admin@example.com (id 1).

python -m scripts.create_admin --email editor@example.com --role editor
```

- `--role` is `admin` (default) or `editor`.
- If the email already has an account, its role is changed and its password is
  kept: `Changed x@y.com from viewer to editor (password unchanged).`
- The same email and password rules as the API apply (valid email, 8–128 characters).
- There is **no `--password` option** on purpose: command-line arguments end up in
  shell history. For automation, set `ADMIN_EMAIL`, `ADMIN_PASSWORD` (and
  `ADMIN_ROLE`) as environment variables instead.

### 9. Starting the backend

```powershell
uvicorn app.main:app --reload --reload-dir app --no-access-log
```

- API: <http://localhost:8000> → `{"message": "User Management API is running"}`
- Swagger UI: <http://localhost:8000/docs>: run `POST /auth/login` there, and the
  cookie is used for every other request from Swagger.

| Option | Why |
|---|---|
| `--reload` | Restarts the server when code changes (development only) |
| `--reload-dir app` | Watches only `app/` (~30 files). Without it, uvicorn watches `venv/` too (~4,300 files), uses a CPU core and restarts on unrelated changes |
| `--no-access-log` | The app logs every request itself, with its request ID: `request_id=3f2c... GET /users 200 4ms` |

Then start the frontend (`cd ../frontend; npm install; npm run dev`) and open
<http://localhost:5173>.

**Run only one API at a time.** If requests hang ("pending" in the browser), a
crashed `--reload` worker may be holding port 8000:

1. Stop every API (`Ctrl+C` in each terminal).
2. Check the port is free (this should print nothing):
   `Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue`
3. If something is still listening: `Stop-Process -Id <OwningProcess> -Force`.
4. Start one API again.

### 10. Running tests

```powershell
pytest              # quick: one dot per test
pytest -v           # one line per test
pytest tests/test_auth.py -k expired     # one file, tests matching a name
```

Expected result (2026-11-30): **`280 passed`** in about 16 seconds.

- Every test gets a **fresh in-memory SQLite database** (`tests/conftest.py`), so
  tests never depend on each other or on your data. The run **fails if `users.db`
  is modified**.
- No test uses the network: DNS is faked (`fake_dns` fixture) and webhook HTTP calls
  go to `httpx2.MockTransport`.
- Your `.env` doesn't matter for tests: `conftest.py` sets its own `DATABASE_URL`,
  `JWT_SECRET` and `ALLOW_LOCAL_WEBHOOKS=false` before the app is imported.
- Fixtures: `client` (no token), `admin_client`, `editor_client`, `viewer_client`,
  and `admin_headers` / `editor_headers` / `viewer_headers`.

| File | Covers |
|---|---|
| `test_users.py` | Users API: CRUD, validation, paging, search, soft delete, email reuse |
| `test_auth.py` | Register, hashing, login, cookie flags, logout, bad/tampered/`alg:none`/expired tokens, roles |
| `test_editor_role.py` | Editor can create/update, can't delete or manage webhooks; full permission matrix; `create_admin --role` |
| `test_departments.py` | Department CRUD, unique names, 409 delete rule, `department_id` on users |
| `test_relations.py` | Department filter in SQL, counts in one `GROUP BY`, no N+1 |
| `test_webhooks.py` | Registration, one-time secret, payload, signature, retries, delivery records |
| `test_webhook_url_safety.py` | SSRF: private/loopback/link-local IPs, `ALLOW_LOCAL_WEBHOOKS`, DNS rebinding |
| `test_db_errors.py` | Unique-violation detection on SQLite and PostgreSQL |
| `test_logging.py` | Request IDs on every line, no passwords or emails in logs |
| `test_migrations.py` | Migrations 0005–0007 run on a real SQLite file holding users: every row kept, constraints really change |

Manual tests through the HTTP API, with real responses: [`API_TESTS.md`](API_TESTS.md).

---

## `ALLOW_LOCAL_WEBHOOKS=false`

```
ALLOW_LOCAL_WEBHOOKS=false
```

**What it controls.** When a user is created, updated or deleted, the API itself
sends a POST to every registered webhook URL, **from inside our network**. If an
admin could register `http://localhost:5432`, `http://192.168.1.10` or
`http://169.254.169.254` (the cloud metadata service), the server would send
requests to machines the outside world can't reach. That attack is called
**SSRF** (Server-Side Request Forgery). So webhook URLs are checked three times:
at registration without DNS (`schemas.py`), at registration with DNS
(`webhook_service.py`), and on **every connection** when delivering
(`safe_http.py`).

| Destination | `false` (default) | `true` |
|---|---|---|
| Public internet addresses | ✅ allowed | ✅ allowed |
| **Loopback**: `localhost`, `*.localhost`, `127.0.0.0/8`, `::1` | ❌ 422 / blocked | ✅ **allowed** |
| Private: `10/8`, `172.16/12`, `192.168/16`, `fc00::/7`, `0.0.0.0` | ❌ | ❌ still blocked |
| Link-local: `169.254/16` (cloud metadata), `fe80::/10` | ❌ | ❌ still blocked |
| Other non-public: CGNAT `100.64/10`, multicast, reserved | ❌ | ❌ still blocked |

`true` only opens **loopback**, i.e. your own machine. It never opens the private
network or the metadata service.

**When to set it to `true`:** only on your own computer, when you want to see
webhooks arrive at a receiver running **on the same machine**, such as the demo
receiver:

```powershell
# 1. backend/.env:  ALLOW_LOCAL_WEBHOOKS=true     then restart uvicorn
# 2. as admin, register the receiver (POST /webhooks), e.g. in Swagger:
#      {"url": "http://localhost:9000/webhooks", "events": ["user.created", "user.updated", "user.deleted"]}
#    and copy the "secret" from the response (shown only once)
# 3. in a second terminal (venv active):
$env:WEBHOOK_SECRET = "whsec_..."
python -m scripts.webhook_receiver          # listens on http://localhost:9000
# 4. create / edit / delete a user: the receiver prints each event and checks its signature
```

**Keep it `false`:**

- in every shared, staging or production environment. There, "localhost" is the
  server itself, and its other services (database, admin panels) listen on it;
- in Docker: inside the container, `localhost` is the backend container, not your
  computer, so it wouldn't reach a receiver on your machine anyway
  (`../.env.example` sets it to `false`);
- when running tests (`conftest.py` forces `false`; tests that need it turn it on
  themselves).

Set it back to `false` when you are done with the demo. Webhooks already registered
to `localhost` are then refused at delivery (saved as `Blocked: ...` in
`GET /webhooks/{id}/deliveries`), because every delivery checks the address again.
More in [`WEBHOOKS.md`](WEBHOOKS.md) and `API_TESTS.md` (S1–S19).

---

## Project structure

```
backend/
├── app/
│   ├── main.py                       # app, middleware, exception handlers (the one place errors → status codes)
│   ├── config.py                     # settings from .env; refuses to start with a weak JWT_SECRET
│   ├── database.py                   # engine, SessionLocal, get_db / get_session_factory dependencies
│   ├── models.py                     # User, Department, Account, WebhookSubscription, WebhookDelivery
│   ├── schemas.py                    # Pydantic request/response models and validation
│   ├── dependencies.py               # get_current_account (401), require_role (403)
│   ├── security.py                   # Argon2 hashing, JWT create/decode
│   ├── exceptions.py                 # AppError and its subclasses
│   ├── middleware.py                 # request ID, timing, one log line per request, clean 500s
│   ├── logging_config.py             # log format, request_id on every line
│   ├── db_errors.py                  # which unique rule failed (SQLite and PostgreSQL)
│   ├── url_safety.py                 # SSRF: which webhook addresses are allowed
│   ├── safe_http.py                  # HTTP client that checks the IP of every connection
│   ├── routers/                      # HTTP only: auth, users, departments, webhooks
│   ├── services/                     # business rules; never import FastAPI
│   └── repositories/                 # SQLAlchemy queries only
├── alembic/versions/                 # migrations 0001–0007
├── scripts/                          # create_admin, seed, inspect_db, webhook_receiver
├── tests/                            # pytest suite
├── requirements.txt / requirements-dev.txt
└── .env.example
```

Each layer only talks to the one below it: **router → service → repository →
database**. Services raise our own exceptions (`EmailAlreadyExists`,
`PermissionDenied`...), and `main.py` maps them to status codes in one table
(`APP_ERROR_STATUS_CODES`).

## API overview

| Method | Path | Access | Success | Errors |
|---|---|---|---|---|
| `GET` | `/` | public | 200 | |
| `POST` | `/auth/register` | public | 201 `{id, email, role}` (always viewer) | 409, 422 |
| `POST` | `/auth/login` | public | 200 `{id, email, role}` + `Set-Cookie` | 401, 422 |
| `POST` | `/auth/logout` | public | 204, cookie deleted | |
| `GET` | `/auth/me` | logged in | 200 | 401 |
| `GET` | `/users?search=&department_id=&page=1&limit=10` | any role | 200 `{items, total, page, limit}` | 401, 422 |
| `GET` | `/users/{id}` | any role | 200 | 401, 404, 422 |
| `POST` | `/users` | admin, editor | 201 | 401, 403, 409, 422 |
| `PUT` | `/users/{id}` | admin, editor | 200 (replaces every field) | 401, 403, 404, 409, 422 |
| `PATCH` | `/users/{id}` | admin, editor | 200 (only the fields sent) | 401, 403, 404, 409, 422 |
| `DELETE` | `/users/{id}` | admin | 204 (soft delete) | 401, 403, 404 |
| `GET` | `/departments`, `/departments/{id}` | any role | 200 with `user_count` | 401, 404 |
| `POST` / `PATCH` / `DELETE` | `/departments...` | admin | 201 / 200 / 204 | 401, 403, 404, 409, 422 |
| `POST` | `/webhooks` `{url, events}` | admin | 201, **secret shown once** | 401, 403, 422 |
| `GET` | `/webhooks` | admin | 200 (no secret) | 401, 403 |
| `DELETE` | `/webhooks/{id}` | admin | 204 | 401, 403, 404 |
| `GET` | `/webhooks/{id}/deliveries` | admin | 200, newest first | 401, 403, 404 |

- **401** = we don't know who you are; **403** = we know, but your role may not.
- Emails are stored lowercase and are unique among **active** users: a soft-deleted
  user's email can be used again.
- Errors look like `{"detail": "..."}`; validation errors (422) list every bad field:
  `{"detail": "Validation failed", "errors": [{"field": "email", "message": "..."}]}`.
- Unexpected errors return `{"detail": "Internal server error", "request_id": "..."}`;
  the traceback is in the server log under that request ID.
- Every response has an `X-Request-ID` header (the client's own, if it sent a valid UUID).

## Changing the schema

1. Edit the model in `app/models.py`.
2. `alembic revision --autogenerate -m "describe the change"`
3. **Read the generated file** in `alembic/versions/` and fix what autogenerate got
   wrong (renames appear as drop + add; server defaults may be missing).
4. Check it applies **and** undoes:
   `alembic upgrade head`, `alembic downgrade -1`, `alembic upgrade head`.
5. `alembic check` should print "No new upgrade operations detected".

SQLite can't alter most columns in place, so `alembic/env.py` uses
`render_as_batch=True`: Alembic copies the table, applies the change and swaps it in
(see `CODE_WALKTHROUGH.md` §8).

## Docker and PostgreSQL

The full environment (PostgreSQL 16, the API and the frontend) starts with one
command, from the `user-management/` folder:

```powershell
Copy-Item .env.example .env      # once; then replace every "change-me" value
docker compose up --build        # --build the first time and after code changes
```

- Frontend: <http://localhost:5173> · API: <http://localhost:8000/docs> ·
  PostgreSQL: `localhost:5432` (from this computer only).
- `db` starts first. The API waits for its healthcheck (`pg_isready`), then the
  backend container runs **`alembic upgrade head`** and only then starts Uvicorn. If
  a migration fails, the API doesn't start.
- All credentials come from `user-management/.env`. `docker-compose.yml` builds
  `DATABASE_URL` from them and contains no passwords.
- The database is empty the first time: create an admin with
  `docker compose exec backend python -m scripts.create_admin --email admin@example.com`.
- `docker compose down` stops everything and keeps the data (volume
  `postgres-data`); `docker compose down -v` also deletes the data.

**Checking the migrations on PostgreSQL:**

```powershell
docker compose logs backend | Select-String "Running upgrade"   # 0001 → 0007
docker compose exec backend alembic current                     # 0007 (head)
docker compose exec backend alembic downgrade base              # undo every migration...
docker compose exec backend alembic upgrade head                # ...and apply them again
```

**What had to change for PostgreSQL** (all of it had only ever run on SQLite):

| Problem | Fix |
|---|---|
| No PostgreSQL driver | `psycopg[binary]` in `requirements.txt`; URL `postgresql+psycopg://...` |
| `connect_args={"check_same_thread": False}` was passed to every database; PostgreSQL's driver rejects it | `database.py` passes it to SQLite only |
| Migration 0005 dropped the constraint `uq_users_email`, a name only the SQLite path creates. PostgreSQL named the 0001 constraint `users_email_key`, so **the upgrade failed** | On PostgreSQL, 0005 looks up the real name by reflection and drops that |
| Duplicate-email/name races were recognised by SQLite's message text. PostgreSQL words it differently, so they became **500 instead of 409** | `app/db_errors.py` checks the constraint name on PostgreSQL and the message on SQLite |

## SQLite for tests, PostgreSQL in Docker

The automated tests use an in-memory SQLite database. PostgreSQL runs in Docker and
is checked by running the real migrations and using the app.

**Why SQLite is acceptable for unit tests**

- It is fast and needs nothing installed: every test gets a brand-new in-memory
  database in milliseconds, so tests are isolated and the suite runs in seconds.
- The tests check **our** logic: validation, permissions, status codes, business
  rules, the webhook flow. That logic sits above SQLAlchemy, which writes the right
  SQL for each database.
- The features we rely on exist in both: transactions, `UNIQUE`, `CHECK`, partial
  indexes, `LEFT OUTER JOIN`, `GROUP BY`, `ILIKE` (SQLAlchemy turns it into
  `LOWER(...) LIKE` on SQLite).

**Differences between SQLite and PostgreSQL that matter here**

| | SQLite | PostgreSQL |
|---|---|---|
| Altering tables | Most `ALTER`s impossible: Alembic batch mode copies the whole table | Real `ALTER TABLE` |
| Constraint names | Unnamed constraints have no name | Generated names (`users_email_key`) |
| Error messages | `UNIQUE constraint failed: users.email` | Constraint name in `diag.constraint_name` |
| Foreign keys | **Not enforced** unless `PRAGMA foreign_keys=ON` (this app doesn't turn it on) | Always enforced |
| Types | Loose: a `VARCHAR(100)` accepts 1,000 characters, booleans are 0/1 | Strict: too-long strings and wrong types are errors; real `BOOLEAN` |
| Text comparison | `=` is case-sensitive, `LIKE` is case-insensitive for ASCII only | `=` and `LIKE` case-sensitive, `ILIKE` case-insensitive (Unicode) |
| Concurrency | One writer at a time (the whole file is locked) | Many writers, row locks, isolation levels |
| `GROUP BY` | Allows selecting columns that aren't grouped | Only columns that are grouped (or depend on the primary key) |
| Dates | Stored as text; timezones ignored | `timestamptz` stores the moment, with the timezone |

**Risks if the app is only tested against SQLite**

- **Migrations can fail on PostgreSQL** even though they pass on SQLite. That really
  happened here (0005), and it would only have shown up at deploy time.
- **Foreign-key mistakes stay hidden**, because SQLite here doesn't enforce them.
- **Lengths and types:** a value longer than its column passes on SQLite and fails
  on PostgreSQL.
- **Database-specific error handling** (like the duplicate races above) can work in
  tests and fail in production.
- **Concurrency:** SQLite's single writer hides race conditions and locking.
- **Performance and query plans** (indexes, N+1, `ILIKE` on large tables) differ.

To reduce these risks: run `alembic upgrade head` and `downgrade base` on PostgreSQL
before every merge (the commands above). A next step would be running the test suite
against a PostgreSQL service in CI (`DATABASE_URL=postgresql+psycopg://...`).
