# Code Walkthrough

Eight pieces of the backend, explained one by one. For each: **what it does**, **why it
exists**, **how it works inside**, **what problem it prevents**, and **what would
happen if it were removed**.

| # | Piece | File | Protects against |
|---|---|---|---|
| 1 | `burn_password_check_time()` | `app/security.py` | Finding out which emails have accounts by timing the login |
| 2 | `decode_access_token()` | `app/security.py` | Forged, unsigned and never-expiring tokens |
| 3 | Cookie flags | `app/routers/auth.py` | Token theft by XSS, sniffing and CSRF |
| 4 | `require_role()` | `app/dependencies.py` | Users doing what their role may not do |
| 5 | `_commit_and_refresh()` | `app/repositories/user_repository.py` | A broken session after a failed commit |
| 6 | `sign()` | `app/services/webhook_delivery.py` | Fake and replayed webhooks |
| 7 | `event_id` | `app/services/webhook_delivery.py` | A retried webhook being processed twice |
| 8 | Alembic `0002` | `alembic/versions/0002_add_city_to_users.py` | Migrations that SQLite can't run |

Measurements quoted below were taken on this machine on 2026-11-30, with an
in-memory database.

---

## 1. `burn_password_check_time()`: what timing attack does it prevent?

```python
# app/security.py
_DUMMY_HASH = _password_hasher.hash("dummy-password-for-timing")   # made once, at startup

def burn_password_check_time(password: str) -> None:
    """Spend the same time as a real check, for logins with an unknown email."""
    verify_password(_DUMMY_HASH, password)
```

```python
# app/services/auth_service.py → login()
account = account_repository.get_by_email(db, data.email)
if account is None:
    burn_password_check_time(data.password)        # ← here
    raise InvalidCredentials()
if not verify_password(account.hashed_password, data.password):
    raise InvalidCredentials()
```

**What it does.** When someone logs in with an email that has **no account**, it
still checks the password against a dummy Argon2 hash, and throws the result away.

**Why it exists.** A login can fail in two ways: unknown email, or wrong password.
Both already return the **same** 401 and the **same** message
(`Invalid email or password`), so the response body tells an attacker nothing. But
the *time* the server takes still could:

| Case | Work done | Time (median of 15) |
|---|---|---|
| Wrong password | 1 SELECT + Argon2 verify | **71.4 ms** |
| Unknown email, **with** the burn | 1 SELECT + Argon2 verify (dummy) | **70.9 ms** |
| Unknown email, **without** the burn | 1 SELECT | **~0 ms** |

Argon2 is deliberately slow (~70–90 ms here), so without the burn, "unknown email"
would answer about 70 ms faster. That difference is easy to measure, even over
the internet with network noise, by sending each guess a few times.

**How it works internally.** `_DUMMY_HASH` is a real Argon2id hash
(`$argon2id$v=19$m=65536,t=3,p=4$...`) made with the **same `PasswordHasher` and the
same parameters** as real passwords, so verifying against it costs the same 64 MiB
and 3 passes. It is made once when the module is imported, not per request.
`verify_password()` reads the parameters and salt from that hash, hashes the
submitted password with them, and compares. The comparison fails (the password
isn't `dummy-password-for-timing`... and even if it were, the result is ignored),
and `login()` raises the same `InvalidCredentials` as the wrong-password branch.

**What problem it prevents.** **User enumeration by timing.** An attacker sends
`POST /auth/login` with a list of emails and any password, times each answer, and
learns which emails have accounts (the slow ones). With that list they can aim
password-guessing (credential stuffing with leaked passwords) or phishing at real
accounts only.

**If it were removed.** Everything would still work and every test of the response
would still pass: same status, same message. But unknown emails would answer ~70 ms
faster, so anyone could tell which emails are registered. The identical error
message would no longer protect anything.

---

## 2. `decode_access_token()`: why pin the JWT algorithm and require claims?

```python
# app/security.py
def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        JWT_SECRET,
        algorithms=[JWT_ALGORITHM],                      # ["HS256"], pinned
        options={"require": ["sub", "exp", "iat"]},      # these claims must exist
    )
```

**What it does.** Checks a token and returns its payload
(`{"sub": "1", "role": "admin", "iat": ..., "exp": ...}`), or raises a
`jwt.InvalidTokenError` subclass. `auth_service.get_account_from_token()` turns
those into 401s.

**Why it exists.** A JWT is just text the **client** sends. Before the server
trusts "I am account 1", it must prove the server itself wrote that text, that
nobody changed it, and that it is still valid.

**How it works internally.** `jwt.decode`:

1. splits the token into `header.payload.signature` and base64url-decodes them
   (bad format → `DecodeError`);
2. reads `alg` from the header and checks it is **in our list** `["HS256"]`
   (otherwise `InvalidAlgorithmError`);
3. computes `HMAC-SHA256(JWT_SECRET, "<header>.<payload>")` and compares it with the
   signature in constant time (`InvalidSignatureError`);
4. checks the required claims exist (`MissingRequiredClaimError`);
5. checks `exp` is in the future (`ExpiredSignatureError`) and `iat` is a valid time.

**Why pin the algorithm.** The token's header says which algorithm to use, and the
header is written by whoever made the token, possibly an attacker. If the server
used whatever the header says:

- `"alg": "none"` means *no signature*. An attacker writes
  `{"sub": "1", "role": "admin"}`, sets `alg` to `none`, leaves the signature empty,
  and is admin. (Real libraries have shipped with exactly this bug.)
- On servers that use public/private keys (RS256), switching the header to HS256
  makes the server check an HMAC keyed with its **public** key, which the attacker
  knows ("algorithm confusion").

`algorithms=["HS256"]` means the **server** decides. The token is only allowed to
say what the server already expects. Tested: `API_TESTS.md` A15 sends an
`alg: none` token and gets 401 `Invalid token`.

**Why require claims.** PyJWT only checks the claims that are present:

- **no `exp`** → no expiry check → a token valid **forever**. Tested in A17: a
  correctly signed token without `exp` is refused;
- **no `sub`** → the signature is fine, then `int(payload["sub"])` raises `KeyError`,
  which `get_account_from_token()` doesn't catch → a **500** instead of a 401;
- **no `iat`** → we wouldn't know when it was issued, which is needed to ever
  support "log out everywhere / reject tokens issued before X".

Tokens we create always have all three, so `require` only rejects tokens we didn't
make the normal way.

**What problem it prevents.** Forged tokens (no secret needed with `alg: none`),
algorithm confusion, tokens that never expire, and a crash on a malformed payload.

**If it were removed.**

- Remove `algorithms=`: PyJWT 2 refuses to decode at all ("It is required that you
  pass in a value for the "algorithms" argument"), so every request would be 401.
  The danger is "fixing" that by reading `alg` from the token header, or allowing a
  list like `["HS256", "none"]`: then anyone can become admin.
- Remove `require`: a signed token without `exp` never expires; one without `sub`
  crashes the request with a 500.

---

## 3. Cookie flags: `httponly`, `secure`, `samesite="strict"`

```python
# app/routers/auth.py → login()
response.set_cookie(
    key=AUTH_COOKIE_NAME,              # "access_token"
    value=result.access_token,
    max_age=JWT_EXPIRE_MINUTES * 60,
    httponly=True,
    secure=COOKIE_SECURE,              # True unless .env says false
    samesite="strict",
    path="/",
)
```

```
Set-Cookie: access_token=<JWT>; HttpOnly; Max-Age=1800; Path=/; SameSite=strict; Secure
```

**What it does.** Stores the login token in the browser in the safest place it can
be: a cookie that scripts can't read, that never travels unencrypted, and that is
never sent on requests started by other sites.

**Why it exists.** Whoever has the token **is** the user for 30 minutes. The token
must survive page reloads, so it has to be stored somewhere in the browser. Each
flag closes one way of stealing or misusing it.

**How each flag works, the problem it prevents, and what removing it does:**

### `HttpOnly`

- **Works:** the browser keeps the cookie out of JavaScript: `document.cookie`
  doesn't show it, and no script API can read it. The browser still sends it with
  requests.
- **Prevents:** **token theft by XSS.** If an attacker ever gets a script onto our
  page (a library bug, an unescaped value), that script runs as us, but it can't
  read the token, so it can't send it to the attacker's server.
- **If removed:** one XSS bug = every visitor's token leaked and usable from the
  attacker's own computer until it expires. (Storing the token in `localStorage` has
  the same problem, which is why the token isn't in the login response body.)

### `Secure`

- **Works:** the browser sends the cookie only over HTTPS. `http://localhost` is the
  exception browsers make for development, so it works locally too.
- **Prevents:** **sniffing.** On plain HTTP, anyone on the path (public Wi-Fi, a
  proxy) can read the request headers, cookie included. It also stops the cookie
  being sent if the site is ever opened over `http://` by mistake.
- **If removed:** the token travels in clear text whenever HTTP is used, and anyone
  who can see the traffic can copy it.

### `SameSite=strict`

- **Works:** the browser attaches the cookie only to requests started by **our own
  site**. A *site* is the scheme + registrable domain, ignoring the port, so the
  frontend `http://localhost:5173` and the API `http://localhost:8000` are the same
  site and the cookie is sent. A request started by `https://evil.example` (a form,
  an image, a `fetch`) gets **no cookie**.
- **Prevents:** **CSRF** (cross-site request forgery). Without it, a page on another
  site could contain a hidden form that POSTs to our API; the browser would add our
  cookie automatically, and the request would run as the logged-in admin, e.g.
  deleting users.
- **Why `strict` and not `lax`:** `lax` still sends the cookie when the user follows a
  link from another site (top-level GET). Our API is only called by our own
  frontend with `fetch`, never navigated to from other sites, so `strict` costs
  nothing and is the tighter rule.
- **If removed:** older browsers send the cookie on every cross-site request; modern
  ones default to `lax`, which is weaker than `strict`. The API would then depend on
  CORS alone, and CORS doesn't stop a simple form POST from being **sent**, only its
  response from being read.

`Max-Age=1800` and `Path=/` complete it: the cookie disappears when the token
expires, and it's sent to every API path. `logout()` deletes it with the **same**
flags and `Max-Age=0`; with different flags the browser would treat it as another
cookie and keep the old one.

---

## 4. `require_role()`: how does a dependency factory work?

```python
# app/dependencies.py
def require_role(*allowed_roles: Role) -> Callable[[Account], Account]:
    allowed = {role.value for role in allowed_roles}

    def check_role(account: CurrentAccount) -> Account:
        if account.role not in allowed:
            logger.warning("Permission denied account_id=%s role=%s required=%s", ...)
            raise PermissionDenied()
        return account

    return check_role
```

```python
# app/routers/users.py
ADMIN_ONLY      = [Depends(require_role(Role.ADMIN))]
ADMIN_OR_EDITOR = [Depends(require_role(Role.ADMIN, Role.EDITOR))]

@router.post("", ..., dependencies=ADMIN_OR_EDITOR)
@router.delete("/{user_id}", ..., dependencies=ADMIN_ONLY)
```

**What it does.** Lets a route say which roles may call it, in one line. An
account with another role gets **403** before the route runs.

**Why it exists.** FastAPI's `Depends()` needs a **function** whose parameters
FastAPI can fill in from the request. But a dependency can't take our own settings
as arguments: FastAPI would treat a parameter like `allowed_roles` as a query
parameter. We need *the same check with different settings* on different routes.
A **factory** solves that: a function that *builds and returns* the dependency.

**How it works internally.**

1. **Once, at import time:** `require_role(Role.ADMIN, Role.EDITOR)` runs when
   `routers/users.py` is loaded. It makes `allowed = {"admin", "editor"}`, defines a
   new `check_role` function, and returns it. `check_role` is a **closure**: it
   remembers `allowed` even after `require_role` has returned. So `ADMIN_ONLY` and
   `ADMIN_OR_EDITOR` hold two different `check_role` functions, each with its own set.
2. **On every request:** FastAPI inspects `check_role`'s signature. It needs
   `account: CurrentAccount`, i.e. `Annotated[Account, Depends(get_current_account)]`,
   so FastAPI first runs `get_current_account` (cookie → JWT → account from the
   database). That's why **authentication always comes before authorization**:
   no token → 401 before the role is even looked at.
3. FastAPI calls `check_role(account)`. `"admin" in {"admin", "editor"}` → returns the
   account and the route runs. `"viewer"` → `PermissionDenied` →
   `app_error_handler` → **403** `You do not have permission to perform this action`,
   and a warning in the log with the account id, its role and the roles required.
4. `get_current_account` runs only **once** per request, even though the router-level
   dependency and `check_role` both need it: FastAPI caches dependency results per
   request.

Note the parentheses: `Depends(require_role(Role.ADMIN))`, not
`Depends(require_role)`. Without calling it, FastAPI would try to call the factory
itself as the dependency.

**What problem it prevents.** Missing or inconsistent permission checks. Every rule
is one visible line on the route decorator, all checks behave the same way (same
403, same log line), and the role is read from the **database** row, so a demoted
admin is stopped on their next request.

**If it were removed.** Routes would only have `get_current_account` (from the
router), so **any logged-in account, viewers included, could create, edit and delete
users and register webhooks**. The fix would be an `if account.role != ...` inside
every route, which is easy to forget on one route, and the checks would drift apart.
(Tests `API_TESTS.md` V2–V5 and E7–E11 would all turn from 403 into success.)

---

## 5. `_commit_and_refresh()`: why is rollback necessary?

```python
# app/repositories/user_repository.py
def _commit_and_refresh(db: Session, user: User) -> User:
    """Commit the session. On a constraint error, roll back and re-raise.

    The rollback is required: after a failed commit the session is unusable
    until it is rolled back.
    """
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise

    db.refresh(user)
    return user
```

**What it does.** Saves the pending changes (`add_user`, `save_user`). If the
database refuses them, it cleans the session up and passes the error on. If they're
saved, it reloads the row.

**Why it exists.** The service checks the email is free **before** inserting, but
two requests can pass that check at the same moment. The database's partial unique
index `uq_users_email_active` then refuses the second INSERT with an
`IntegrityError`. The repository must leave the session usable, and the service must
still see the error, to turn it into a 409.

**How it works internally.**

- `db.commit()` **flushes** (sends the `INSERT`/`UPDATE`) and then commits. If the
  flush fails, SQLAlchemy rolls back the database transaction itself, but marks
  the **session** as "inactive: needs `rollback()`". The failed `User` is still
  in the session as a pending object.
- In that state **any** further use of the session fails. Measured here:

  ```
  commit failed: IntegrityError
  next query without rollback: PendingRollbackError - This Session's transaction has been
      rolled back due to a previous exception during flush. To begin a new transaction
      with this Session, first issue Session.rollback().
  after rollback: 1 user(s)
  ```

- `db.rollback()` ends that state: it removes the pending object, expires the rest,
  and leaves the session ready for a new transaction.
- `raise` (bare) re-raises the **same** `IntegrityError`. The repository doesn't
  decide what it means: `user_service._raise_if_duplicate_email()` asks
  `db_errors.is_unique_violation()` whether it was the email index (constraint name
  on PostgreSQL, message text on SQLite) → `EmailAlreadyExists` → **409**; any other
  integrity error stays an error → 500.
- On success, `db.refresh(user)` runs a `SELECT` for the row. `commit()` expires
  every loaded object (`expire_on_commit`), so the refresh loads what the database
  now holds, including what it filled in itself: the new `id` and server defaults
  such as `is_deleted = false`.

**What problem it prevents.** A session stuck after a failed commit, the failed
object lingering in it, and (on PostgreSQL) a connection in "current transaction is
aborted" state. It also keeps responsibilities apart: the repository cleans up the
database state, the service decides what the error means.

**If it were removed.**

- **Remove the `rollback()`:** the session would be left broken. In today's
  `POST /users` flow you wouldn't notice at once: the service raises straight away,
  and `get_db()` closes the session at the end of the request, which discards it.
  But any code that uses the session after catching the error (a retry, a second
  query, a script like `create_admin` that keeps its session, a test fixture) would
  fail with `PendingRollbackError`, a 500 far away from the real cause.
- **Remove the `try/except` entirely:** the same, without a clear place that owns the
  cleanup.
- **Remove the `raise`:** the error would be swallowed, and the code would go on to
  `db.refresh(user)` for a user that was never saved. Checked: that raises
  `InvalidRequestError: Instance '<User ...>' is not persistent within this Session`,
  so a duplicate email would become a confusing **500** instead of a 409.
- **Remove the `refresh()`:** it would still work. Checked: after a commit, reading
  `user.id` or `user.is_deleted` reloads the expired row automatically (one
  `SELECT`). The refresh makes that reload happen **here**, in the repository, on
  purpose, instead of as a side effect of whatever reads the object first (the
  service's log line, `from_model()`).

---

## 6. `sign()`: why include the timestamp in the signature?

```python
# app/services/webhook_delivery.py
def sign(secret: str, timestamp: str, body: bytes) -> str:
    message = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"
```

```http
POST /webhooks HTTP/1.1          (to the receiver)
Content-Type: application/json
X-Webhook-Event: user.created
X-Webhook-Timestamp: 1796053133
X-Webhook-Signature: sha256=f3876c0b1416e9a80451fd1bb8f370671a51ff68b7aa59b38d08e9f9edf063c0

{"event_id":"...","event":"user.created","timestamp":"...","data":{...}}
```

**What it does.** Signs each webhook request so the receiver can check that it came
from us, wasn't changed on the way, and was sent just now.

**Why it exists.** The receiver's URL is public: anyone can POST to it. Without a
signature, an attacker could send a fake `user.deleted` event. The secret
(`whsec_...`, from `POST /webhooks`, shown once) is known only to us and the
receiver.

**How it works internally.**

1. `deliver_event()` serialises the payload to bytes **once**
   (`json.dumps(..., separators=(",", ":"))`), so the signature is over exactly the
   bytes that are sent.
2. For **each attempt**, `_attempt()` takes the current time,
   `timestamp = str(int(time.time()))`, and signs
   `"<timestamp>.<body>"` with HMAC-SHA256 keyed by the subscription's secret.
3. It sends the timestamp and the signature as headers.
4. The receiver (`scripts/webhook_receiver.py`) recomputes the HMAC over the
   **raw** body with the timestamp from the header, compares with
   `hmac.compare_digest()` (constant time, so the comparison time leaks nothing), and
   refuses the request if the timestamp is more than **300 seconds** away from its
   own clock.

HMAC means only someone with the secret can produce a valid signature, and
changing **any** byte of the signed message changes the whole result. Measured: the
same body signed with timestamps one second apart:

```
1796053133 → sha256=f3876c0b1416e9a80451fd1bb8f370671a51ff68b7aa59b38d08e9f9edf063c0
1796053134 → sha256=fe0b10d924b7be3db79ac37156722e669b1e34517a125c40fe9d05e8c8dd6c8c
```

**Why the timestamp must be *inside* the signature.** Say an attacker records one
real webhook (from a log, a proxy, a compromised network hop). They can't make new
signatures, but they can **resend that exact request later**: a **replay**. The
receiver's defence is "refuse anything older than 5 minutes", but that only works
if the timestamp can be trusted:

- If the timestamp were **only a header, not signed**, the attacker would change it
  to the current time and resend. The signature over the body alone would still be
  valid, so the replay would pass.
- Because the timestamp is **part of the signed message**, changing it breaks the
  signature, and keeping it means the request is soon too old. A captured request
  is useless after 5 minutes.

Each retry gets a **fresh** timestamp and signature, so a retry sent minutes later
(after waiting 1, 2, 4 s, plus timeouts) still passes the receiver's age check.

**What problem it prevents.** Forged webhooks (no secret → no valid signature),
modified webhooks (body or timestamp changed → signature breaks) and **replayed**
webhooks (old timestamp → rejected; new timestamp → signature breaks).

**If it were removed.**

- **Remove `sign()` entirely:** the receiver can't tell our requests from anyone
  else's. Anyone who finds its URL can send fake user events.
- **Sign the body only (no timestamp):** forgeries are still stopped, but a captured
  request can be replayed **forever**, e.g. one real `user.deleted` replayed every
  day.

---

## 7. `event_id`: how does it identify individual webhook events?

```python
# app/services/webhook_delivery.py
def deliver_event(session_factory, event: str, user: dict) -> None:
    event_id = str(uuid.uuid4())                       # one id for this event
    payload = build_payload(event, user, event_id, datetime.now(timezone.utc))
    ...
            _deliver_with_retries(db, client, subscription, event, event_id, body)

def build_payload(event, user, event_id, occurred_at):
    return {
        "event_id": event_id,  # lets the receiver ignore a duplicate after a retry
        "event": event,
        "timestamp": occurred_at.isoformat(),
        "data": user,
    }
```

**What it does.** Gives every event (one user created / updated / deleted) its own
random ID, e.g. `6170e4f5-60bd-48cb-a3bc-a6e5b3752b19`. The ID is in the payload,
and in every row of `webhook_deliveries` for that event.

**Why it exists.** Webhook delivery is **at least once**: when in doubt, we send
again. Sometimes the receiver *did* process a request but we never got the answer
(the 5-second timeout hit, the connection dropped after it was handled). We count
that as a failure and retry, so the receiver gets the **same event twice**. It needs
a way to recognise that, and the data alone isn't enough: two separate updates can
carry the same user data.

**How it works internally.**

- `uuid.uuid4()` is 122 random bits: two events will never get the same ID.
- It is made **once per event**, in `deliver_event()`, **before** the loops. So:
  - every **retry** of that event carries the same `event_id`;
  - every **subscription** that receives the event gets the same `event_id`;
  - a **new** change, even to the same user with the same data, gets a new ID.
- The body (with the `event_id`) is built once; only the timestamp header and the
  signature change between retries.
- Each attempt is saved as a `WebhookDelivery` row with `event_id` (`String(36)`) and
  `attempt` (1–4). `GET /webhooks/{id}/deliveries` shows e.g. three rows with the
  same `event_id` and `attempt` 1, 2, 3: one event, delivered on the third try.
- The demo receiver keeps the last processed IDs in a bounded `OrderedDict`
  (`_seen_event_ids`). If an `event_id` is already there it logs
  `Duplicate event ignored` and answers 200 without processing it again. The 200 is
  important, so we stop retrying.

This makes the receiver **idempotent**: processing the same event twice has the
same effect as processing it once.

**What problem it prevents.** Double processing after a retry: a welcome email sent
twice, a user counted twice, a second record created in another system. It also
makes the delivery history readable, because it groups the attempts of one event.

**If it were removed.**

- Receivers couldn't tell a retry from a real second event, so every retry after a
  lost response would be processed again.
- If the ID were made **per attempt** instead of per event (a common mistake: moving
  the `uuid4()` into `_attempt()`), every retry would look like a new event, and
  deduplication would silently never work.
- `webhook_deliveries` couldn't group attempts: three failed rows would look like
  three separate events.

---

## 8. Alembic `0002`: why use `batch_alter_table`?

```python
# alembic/versions/0002_add_city_to_users.py
def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('city', sa.String(length=100), nullable=True))

def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('city')
```

**What it does.** Adds the nullable `city` column to `users` (upgrade) and removes
it again (downgrade), in a way that works on **SQLite and PostgreSQL**.

**Why it exists.** SQLite's `ALTER TABLE` is very limited. It can add a column and
rename things, and newer versions can drop a simple column, but it **can't** change
a column's type or nullability, or add or drop a constraint. PostgreSQL can do all
of these. Alembic's answer is **batch mode**, and our `alembic/env.py` turns it on
for every autogenerated migration:

```python
context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
```

That's why `alembic revision --autogenerate` wrote 0002 with `batch_alter_table`
instead of a plain `op.add_column`.

**How it works internally.** Inside the `with` block, Alembic **collects** the
operations; when the block ends, it decides how to run them:

- **On SQLite, when the change can't be done in place**, it uses "move and copy":
  1. `CREATE TABLE _alembic_tmp_users (...)` with the **new** structure;
  2. `INSERT INTO _alembic_tmp_users (...) SELECT ... FROM users` (copies every row);
  3. `DROP TABLE users`;
  4. `ALTER TABLE _alembic_tmp_users RENAME TO users`.

  Indexes and constraints are recreated on the new table from the reflected schema.
- **On SQLite, when the change *can* be done in place**, it runs the normal
  `ALTER`. Alembic's rule (`requires_recreate_in_batch` in `alembic/ddl/sqlite.py`):
  only `add_column` (without a SQL-expression server default) and index changes are
  done in place; everything else copies the table.
- **On PostgreSQL**, batch mode just runs the normal `ALTER TABLE` statements; there
  is nothing to work around.

So for 0002 specifically:

| | SQLite | PostgreSQL |
|---|---|---|
| `upgrade` (add nullable `city`, no default) | in place: `ALTER TABLE users ADD COLUMN city VARCHAR(100)` | `ALTER TABLE users ADD COLUMN city VARCHAR(100)` |
| `downgrade` (drop `city`) | **move and copy** (the 4 steps above) | `ALTER TABLE users DROP COLUMN city` |

The batch block pays off mainly in the **downgrade**, and in the migrations after
it that change constraints (0005 swaps the email `UNIQUE` for a partial index; 0006
replaces the role `CHECK`). Without batch mode, Alembic stops with *"No support for
ALTER of constraints in SQLite dialect. Please refer to the batch mode feature..."*.

**What problem it prevents.** Migrations that work on PostgreSQL but **can't run on
SQLite** (or the other way round), downgrades that fail, and hand-written
copy-the-table SQL that could lose a column, an index or rows.

**If it were removed.**

- **For 0002 itself**, if rewritten as plain `op.add_column` / `op.drop_column`: the
  upgrade works everywhere (SQLite supports `ADD COLUMN`). The downgrade would run
  SQLite's own `DROP COLUMN`, which exists since SQLite 3.35 (this machine has
  3.50.4) and works for a simple column like `city`. It fails on older SQLite, or
  when the column is part of an index, a constraint or a view.
- **For the constraint migrations** (0005, 0006), removing batch mode breaks them on
  SQLite completely: the upgrade fails with the error above, and the tests and every
  developer's local database could no longer be migrated.
- **Turning off `render_as_batch` in `env.py`** would make future autogenerated
  migrations use plain `op.*` calls, and the first constraint change would fail on
  SQLite.

Batch mode is the reason one set of migration files serves SQLite (development,
tests) and PostgreSQL (Docker).
