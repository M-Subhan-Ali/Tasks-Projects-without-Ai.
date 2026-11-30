# API Tests

Every endpoint of the backend, tested with a real request: what was sent, what
was expected, what the API actually answered, and why that answer is right.

- **Tests:** 104 requests, **all 104 returned the expected status** ✅
- **Date of the run:** 2026-11-30, branch `feat/docker-postgres`
- **Status codes covered:** 200, 201, 204, 401, 403, 404, 409, 422

## How the "Actual response" was captured

Each request was sent to the real application (`app.main:app`, with every router,
dependency, service, repository and exception handler) through FastAPI's
`TestClient`, against a **fresh, empty SQLite database**. That is the same code
`uvicorn` runs; only the network socket is skipped. The real `users.db` was not
touched. Ids (user 1, department 1...) are the ones a fresh database gives.

The response bodies and headers below are copied exactly, with three changes:
the JWT in `Set-Cookie` is replaced by `<JWT>`, webhook secrets are shortened,
and `X-Request-ID` (a new UUID every time) is left out.

Two SSRF tests (S12, S13) and the DNS-rebinding test (S17 to S19) need a hostname
whose DNS answer we control. Those names (`*.corp.test`) are made up, and their
DNS answers were faked, exactly like the `fake_dns` fixture in `tests/conftest.py`
does. Every other request used real behaviour, including the real DNS lookup of
`example.com` in W1.

## Running the same tests with curl

Use **Git Bash** (in PowerShell, `curl` can be an alias for `Invoke-WebRequest`
and the quoting is different). Start from an empty database and run the tests
**in the order they appear**, so the ids match (later tests use users and
departments made by earlier ones).

```bash
cd backend
# 1. one admin and one editor (asks for the password each time)
python -m scripts.create_admin --email admin@example.com              # AdminPass123
python -m scripts.create_admin --email editor@example.com --role editor  # EditorPass123
# 2. start the API in another terminal
uvicorn app.main:app --reload --reload-dir app --no-access-log

BASE=http://localhost:8000
```

**Cookies.** The token is in an `HttpOnly` cookie, so curl stores it in a cookie
jar file: `-c admin.txt` saves it at login (test A6), and `-b admin.txt` sends it
back. The viewer and editor jars are made the same way:

```bash
curl -s -X POST "$BASE/auth/login" -c viewer.txt -H "Content-Type: application/json" \
  -d '{"email":"viewer@example.com","password":"ViewerPass123"}'     # after test A1
```

(The cookie is `Secure`. curl, like browsers, treats `http://localhost` as secure,
so it is sent. If yours doesn't send it, use `-H "Authorization: Bearer <token>"`.)

**Special tokens** for tests A11 and A14 to A17 (run in `backend/` with the venv
active; they read `JWT_SECRET` from `.env`):

```bash
ADMIN_TOKEN=$(grep access_token admin.txt | cut -f7)
EXPIRED=$(python -c "import jwt,datetime as d;from app.config import JWT_SECRET as s;n=d.datetime.now(d.timezone.utc);print(jwt.encode({'sub':'1','role':'admin','iat':n-d.timedelta(hours=1),'exp':n-d.timedelta(minutes=30)},s,'HS256'))")
NO_EXP=$(python -c "import jwt,datetime as d;from app.config import JWT_SECRET as s;print(jwt.encode({'sub':'1','role':'admin','iat':d.datetime.now(d.timezone.utc)},s,'HS256'))")
ALG_NONE=$(python -c "import jwt,datetime as d;n=d.datetime.now(d.timezone.utc);print(jwt.encode({'sub':'1','role':'admin','iat':n,'exp':n+d.timedelta(minutes=30)},None,'none'))")
# TAMPERED: take the viewer's token, change "sub" to "1" and "role" to "admin" in
# the middle part (base64url JSON, e.g. on jwt.io), and keep the old signature.
```

## Summary

| # | Request | Token | Test | Expected | Actual |
|---|---|---|---|---|---|
| H1 | `GET /` | none | Health check | 200 | 200 ✅ |
| A1 | `POST /auth/register` | none | Register a new account | 201 | 201 ✅ |
| A2 | `POST /auth/register` | none | Register with an email that already has an account | 409 | 409 ✅ |
| A3 | `POST /auth/register` | none | Register the same email in different case | 409 | 409 ✅ |
| A4 | `POST /auth/register` | none | Register with an invalid email and a short password | 422 | 422 ✅ |
| A5 | `POST /auth/register` | none | Register and try to make yourself an admin | 201 | 201 ✅ |
| A6 | `POST /auth/login` | none | Log in as admin (correct password) | 200 | 200 ✅ |
| A7 | `POST /auth/login` | none | Log in with a wrong password | 401 | 401 ✅ |
| A8 | `POST /auth/login` | none | Log in with an email that has no account | 401 | 401 ✅ |
| A9 | `POST /auth/login` | none | Log in without a password | 422 | 422 ✅ |
| A10 | `GET /auth/me` | admin | Who am I? (with the cookie) | 200 | 200 ✅ |
| A11 | `GET /auth/me` | see the curl command | Who am I? (Bearer header instead of cookie) | 200 | 200 ✅ |
| A12 | `GET /auth/me` | none | Who am I? (no token) | 401 | 401 ✅ |
| A13 | `GET /auth/me` | see the curl command | Who am I? (garbage token) | 401 | 401 ✅ |
| A14 | `GET /auth/me` | see the curl command | Tampered token (payload changed to the admin's id, old signature kept) | 401 | 401 ✅ |
| A15 | `GET /auth/me` | see the curl command | Unsigned token (alg: none) | 401 | 401 ✅ |
| A16 | `GET /auth/me` | see the curl command | Expired token (correct signature, exp in the past) | 401 | 401 ✅ |
| A17 | `GET /auth/me` | see the curl command | Token without an exp claim (correct signature) | 401 | 401 ✅ |
| A18 | `POST /auth/logout` | admin | Log out | 204 | 204 ✅ |
| D1 | `POST /departments` | admin | Create a department (admin) | 201 | 201 ✅ |
| D2 | `POST /departments` | admin | Create a department with a name that exists (other case) | 409 | 409 ✅ |
| D3 | `POST /departments` | admin | Create a department with a 1-character name | 422 | 422 ✅ |
| D4 | `GET /departments` | admin | List departments | 200 | 200 ✅ |
| U1 | `POST /users` | admin | Create a user (admin) | 201 | 201 ✅ |
| U2 | `POST /users` | admin | Create a second user | 201 | 201 ✅ |
| U3 | `POST /users` | admin | Create a user with several invalid fields | 422 | 422 ✅ |
| U4 | `POST /users` | admin | Create a user with no body fields at all | 422 | 422 ✅ |
| U5 | `POST /users` | admin | Create a user with an email an active user already has | 409 | 409 ✅ |
| U6 | `POST /users` | admin | Same duplicate email, different case | 409 | 409 ✅ |
| U7 | `POST /users` | admin | Create a user in a department that doesn't exist | 422 | 422 ✅ |
| U8 | `GET /users` | admin | List users | 200 | 200 ✅ |
| U9 | `GET /users?search=sara&page=1&limit=5` | admin | Search users | 200 | 200 ✅ |
| U10 | `GET /users?limit=100` | admin | List users with limit over 50 | 422 | 422 ✅ |
| U11 | `GET /users?department_id=1` | admin | Filter users by department | 200 | 200 ✅ |
| U12 | `GET /users/1` | admin | Get one user | 200 | 200 ✅ |
| U13 | `GET /users/9999` | admin | Get a user that does not exist | 404 | 404 ✅ |
| U14 | `GET /users/abc` | admin | Get /users/abc (id is not a number) | 422 | 422 ✅ |
| U15 | `PUT /users/2` | admin | Replace a user (PUT) | 200 | 200 ✅ |
| U16 | `PUT /users/9999` | admin | Replace a user that does not exist | 404 | 404 ✅ |
| U17 | `PATCH /users/2` | admin | Change one field (PATCH) | 200 | 200 ✅ |
| U18 | `PATCH /users/2` | admin | PATCH a required field to null | 422 | 422 ✅ |
| U19 | `PATCH /users/2` | admin | PATCH a user's email to another active user's email | 409 | 409 ✅ |
| U20 | `GET /users` | none | List users without a token | 401 | 401 ✅ |
| U21 | `POST /users` | none | Create a user without a token | 401 | 401 ✅ |
| R1 | `POST /users` | admin | Create a user with reuse@example.com | 201 | 201 ✅ |
| R2 | `POST /users` | admin | Try the same email while the first user is still active | 409 | 409 ✅ |
| R3 | `DELETE /users/3` | admin | Delete the first user (soft delete) | 204 | 204 ✅ |
| R4 | `GET /users/3` | admin | The deleted user is hidden | 404 | 404 ✅ |
| R5 | `DELETE /users/3` | admin | Delete the same user again | 404 | 404 ✅ |
| R6 | `POST /users` | admin | Create a new user with the deleted user's email | 201 | 201 ✅ |
| R7 | `POST /users` | admin | A third user with that email (now active again) | 409 | 409 ✅ |
| R8 | `PATCH /users/1` | admin | PATCH another user to that email | 409 | 409 ✅ |
| V1 | `GET /users` | viewer | Viewer lists users | 200 | 200 ✅ |
| V2 | `POST /users` | viewer | Viewer creates a user | 403 | 403 ✅ |
| V3 | `PATCH /users/1` | viewer | Viewer updates a user | 403 | 403 ✅ |
| V4 | `DELETE /users/1` | viewer | Viewer deletes a user | 403 | 403 ✅ |
| V5 | `GET /webhooks` | viewer | Viewer lists webhooks | 403 | 403 ✅ |
| E1 | `POST /auth/login` | none | Log in as editor | 200 | 200 ✅ |
| E2 | `GET /users` | editor | Editor lists users | 200 | 200 ✅ |
| E3 | `POST /users` | editor | Editor creates a user | 201 | 201 ✅ |
| E4 | `PUT /users/5` | editor | Editor replaces a user (PUT) | 200 | 200 ✅ |
| E5 | `PATCH /users/5` | editor | Editor changes one field (PATCH) | 200 | 200 ✅ |
| E6 | `POST /users` | editor | Editor creates a duplicate email | 409 | 409 ✅ |
| E7 | `DELETE /users/5` | editor | Editor deletes a user | 403 | 403 ✅ |
| E8 | `GET /users/5` | editor | The user the editor tried to delete still exists | 200 | 200 ✅ |
| E9 | `POST /webhooks` | editor | Editor registers a webhook | 403 | 403 ✅ |
| E10 | `GET /webhooks` | editor | Editor lists webhooks | 403 | 403 ✅ |
| E11 | `POST /departments` | editor | Editor creates a department | 403 | 403 ✅ |
| E12 | `GET /departments` | editor | Editor reads departments | 200 | 200 ✅ |
| D5 | `GET /departments/1` | admin | Get one department | 200 | 200 ✅ |
| D6 | `PATCH /departments/1` | admin | Rename a department | 200 | 200 ✅ |
| D7 | `DELETE /departments/1` | admin | Delete a department that still has users | 409 | 409 ✅ |
| D8 | `POST /departments` | admin | Create and delete an empty department | 201 | 201 ✅ |
| D9 | `DELETE /departments/2` | admin | Delete the empty department | 204 | 204 ✅ |
| D10 | `GET /departments/2` | admin | Get a department that does not exist | 404 | 404 ✅ |
| W1 | `POST /webhooks` | admin | Register a webhook (public URL) | 201 | 201 ✅ |
| W2 | `GET /webhooks` | admin | List webhooks (the secret is not shown) | 200 | 200 ✅ |
| W3 | `POST /webhooks` | admin | Register with an unknown event | 422 | 422 ✅ |
| W4 | `POST /webhooks` | admin | Register with no events | 422 | 422 ✅ |
| W5 | `POST /webhooks` | admin | Register an ftp:// URL | 422 | 422 ✅ |
| W6 | `GET /webhooks/1/deliveries` | admin | Delivery history of a webhook | 200 | 200 ✅ |
| W7 | `GET /webhooks/9999/deliveries` | admin | Delivery history of a webhook that does not exist | 404 | 404 ✅ |
| W8 | `DELETE /webhooks/1` | admin | Delete the webhook | 204 | 204 ✅ |
| W9 | `DELETE /webhooks/1` | admin | Delete it again | 404 | 404 ✅ |
| W10 | `GET /webhooks` | none | List webhooks without a token | 401 | 401 ✅ |
| S1 | `POST /webhooks` | admin | Loopback IP | 422 | 422 ✅ |
| S2 | `POST /webhooks` | admin | localhost by name | 422 | 422 ✅ |
| S3 | `POST /webhooks` | admin | Private 10.x address | 422 | 422 ✅ |
| S4 | `POST /webhooks` | admin | Private 192.168.x address | 422 | 422 ✅ |
| S5 | `POST /webhooks` | admin | Private 172.16.x address | 422 | 422 ✅ |
| S6 | `POST /webhooks` | admin | Cloud metadata (link-local) | 422 | 422 ✅ |
| S7 | `POST /webhooks` | admin | IPv6 loopback | 422 | 422 ✅ |
| S8 | `POST /webhooks` | admin | IPv4-mapped IPv6 loopback | 422 | 422 ✅ |
| S9 | `POST /webhooks` | admin | Loopback written as one decimal number | 422 | 422 ✅ |
| S10 | `POST /webhooks` | admin | 0.0.0.0 | 422 | 422 ✅ |
| S11 | `POST /webhooks` | admin | Carrier-grade NAT range (100.64.0.0/10) | 422 | 422 ✅ |
| S12 | `POST /webhooks` | admin | Hostname that resolves to a private IP | 422 | 422 ✅ |
| S13 | `POST /webhooks` | admin | Hostname with one public and one private IP | 422 | 422 ✅ |
| S14 | `POST /webhooks` | admin | Hostname that does not resolve | 422 | 422 ✅ |
| S15 | `POST /webhooks` | admin | localhost with ALLOW_LOCAL_WEBHOOKS=true | 201 | 201 ✅ |
| S16 | `POST /webhooks` | admin | Private IP with ALLOW_LOCAL_WEBHOOKS=true | 422 | 422 ✅ |
| S17 | `POST /webhooks` | admin | DNS rebinding, step 1: register a hostname that is public now | 201 | 201 ✅ |
| S18 | `POST /users` | admin | DNS rebinding, step 2: DNS now points at 127.0.0.1; create a user | 201 | 201 ✅ |
| S19 | `GET /webhooks/1/deliveries` | admin | DNS rebinding, step 3: the delivery history | 200 | 200 ✅ |

## 0. Health

### H1. Health check

```bash
curl -i "$BASE/"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/`
- **Token:** none
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {"message": "User Management API is running"}
  ```

- **Why:** `GET /` is the only route with no router and no dependencies, so it answers without a token. Use it to check the server is up.


## 1. Authentication endpoints

### A1. Register a new account

```bash
curl -i -X POST "$BASE/auth/register" \
  -H "Content-Type: application/json" \
  -d '{"email": "viewer@example.com", "password": "ViewerPass123"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/register`
- **Token:** none
- **Request body:** `{"email": "viewer@example.com", "password": "ViewerPass123"}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {"id": 3, "email": "viewer@example.com", "role": "viewer"}
  ```

- **Why:** Valid email and an 8+ character password. `auth_service.register()` hashes the password with Argon2id and stores the account. The response uses `AccountResponse`, which has no password field, so the hash never leaves the server. Every new account is a `viewer`.

### A2. Register with an email that already has an account

```bash
curl -i -X POST "$BASE/auth/register" \
  -H "Content-Type: application/json" \
  -d '{"email": "viewer@example.com", "password": "AnotherPass123"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/register`
- **Token:** none
- **Request body:** `{"email": "viewer@example.com", "password": "AnotherPass123"}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** `account_repository.email_exists()` finds the account from A1, so the service raises `EmailAlreadyExists`, which `main.py` maps to 409.

### A3. Register the same email in different case

```bash
curl -i -X POST "$BASE/auth/register" \
  -H "Content-Type: application/json" \
  -d '{"email": "VIEWER@Example.com", "password": "AnotherPass123"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/register`
- **Token:** none
- **Request body:** `{"email": "VIEWER@Example.com", "password": "AnotherPass123"}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** The `Email` type lowercases the address before the service sees it, and the lookup uses `func.lower(...)`, so `VIEWER@Example.com` is the same account as A1.

### A4. Register with an invalid email and a short password

```bash
curl -i -X POST "$BASE/auth/register" \
  -H "Content-Type: application/json" \
  -d '{"email": "not-an-email", "password": "short"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/register`
- **Token:** none
- **Request body:** `{"email": "not-an-email", "password": "short"}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {"field": "email", "message": "value is not a valid email address: An email address must have an @-sign."},
      {"field": "password", "message": "String should have at least 8 characters"}
    ]
  }
  ```

- **Why:** Pydantic checks the body before the route runs: `EmailStr` rejects the email, `Field(min_length=8)` rejects the password. Both errors are listed in one 422 by `validation_error_handler`.

### A5. Register and try to make yourself an admin

```bash
curl -i -X POST "$BASE/auth/register" \
  -H "Content-Type: application/json" \
  -d '{"email": "sneaky@example.com", "password": "SneakyPass123", "role": "admin"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/register`
- **Token:** none
- **Request body:** `{"email": "sneaky@example.com", "password": "SneakyPass123", "role": "admin"}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {"id": 4, "email": "sneaky@example.com", "role": "viewer"}
  ```

- **Why:** **Privilege-escalation check.** `RegisterRequest` has no `role` field, so the extra `"role": "admin"` is ignored and `register()` always writes `Role.VIEWER`. Admins and editors can only be made with `scripts/create_admin.py`.

### A6. Log in as admin (correct password)

```bash
curl -i -X POST "$BASE/auth/login" \
  -c admin.txt \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@example.com", "password": "AdminPass123"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/login`
- **Token:** none
- **Request body:** `{"email": "admin@example.com", "password": "AdminPass123"}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK
  set-cookie: access_token=<JWT>; HttpOnly; Max-Age=1800; Path=/; SameSite=strict; Secure

  {"id": 1, "email": "admin@example.com", "role": "admin"}
  ```

- **Why:** Correct password: `verify_password()` returns True, `create_access_token()` signs a JWT, and the route puts it in the `access_token` cookie with `HttpOnly`, `Secure`, `SameSite=strict` and `Max-Age=1800` (30 minutes). The token is **not** in the JSON body. `-c admin.txt` makes curl save the cookie.

### A7. Log in with a wrong password

```bash
curl -i -X POST "$BASE/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@example.com", "password": "WrongPass999"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/login`
- **Token:** none
- **Request body:** `{"email": "admin@example.com", "password": "WrongPass999"}`
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid email or password"}
  ```

- **Why:** `verify_password()` returns False, so `InvalidCredentials` becomes 401. Every 401 carries `WWW-Authenticate: Bearer`, as the HTTP spec asks.

### A8. Log in with an email that has no account

```bash
curl -i -X POST "$BASE/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email": "nobody@example.com", "password": "WhateverPass1"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/login`
- **Token:** none
- **Request body:** `{"email": "nobody@example.com", "password": "WhateverPass1"}`
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid email or password"}
  ```

- **Why:** Same status and **same message** as A7, on purpose: different answers would tell an attacker which emails have accounts. `burn_password_check_time()` also makes this take as long as A7.

### A9. Log in without a password

```bash
curl -i -X POST "$BASE/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@example.com"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/login`
- **Token:** none
- **Request body:** `{"email": "admin@example.com"}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "password", "message": "Field required"}]}
  ```

- **Why:** `LoginRequest.password` is required, so Pydantic returns 422 before any database lookup.

### A10. Who am I? (with the cookie)

```bash
curl -i "$BASE/auth/me" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {"id": 1, "email": "admin@example.com", "role": "admin"}
  ```

- **Why:** curl sends the cookie saved at A6. `get_current_account()` reads it, `decode_access_token()` checks it, and the account is loaded from the database by the token's `sub`.

### A11. Who am I? (Bearer header instead of cookie)

```bash
curl -i "$BASE/auth/me" -H "Authorization: Bearer $ADMIN_TOKEN"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {"id": 1, "email": "admin@example.com", "role": "admin"}
  ```

- **Why:** No cookie, but an `Authorization: Bearer` header. `get_current_account()` checks the cookie first, then the header, so scripts and Postman can log in without cookies.

### A12. Who am I? (no token)

```bash
curl -i "$BASE/auth/me"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** none
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Not authenticated"}
  ```

- **Why:** No cookie and no header: `get_current_account()` raises `NotAuthenticated()` before touching the database.

### A13. Who am I? (garbage token)

```bash
curl -i "$BASE/auth/me" -b "access_token=not.a.jwt"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid token"}
  ```

- **Why:** `not.a.jwt` isn't valid base64 JSON, so PyJWT raises `DecodeError` and the service answers `Invalid token`.

### A14. Tampered token (payload changed to the admin's id, old signature kept)

```bash
curl -i "$BASE/auth/me" -b "access_token=$TAMPERED"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid token"}
  ```

- **Why:** The payload was changed (`sub` set to the admin's id, `role` to admin) but the old signature was kept. The HMAC of the new payload doesn't match it, so PyJWT raises `InvalidSignatureError`. Nobody can change a token without `JWT_SECRET`.

### A15. Unsigned token (alg: none)

```bash
curl -i "$BASE/auth/me" -b "access_token=$ALG_NONE"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid token"}
  ```

- **Why:** An unsigned token with `"alg": "none"`. `decode_access_token()` passes `algorithms=["HS256"]`, so PyJWT refuses any other algorithm (`InvalidAlgorithmError`) instead of trusting the token's own header.

### A16. Expired token (correct signature, exp in the past)

```bash
curl -i "$BASE/auth/me" -b "access_token=$EXPIRED"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Token has expired"}
  ```

- **Why:** Signed correctly, but `exp` is in the past, so PyJWT raises `ExpiredSignatureError` and the service answers with its own message: `Token has expired`. The frontend uses this 401 to send the user back to the login page.

### A17. Token without an exp claim (correct signature)

```bash
curl -i "$BASE/auth/me" -b "access_token=$NO_EXP"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/auth/me`
- **Token:** see the curl command
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Invalid token"}
  ```

- **Why:** Signed correctly, but without `exp`. `options={"require": ["sub", "exp", "iat"]}` makes that a `MissingRequiredClaimError`. Without that option, a token with no `exp` would never expire.

### A18. Log out

```bash
curl -i -X POST "$BASE/auth/logout" -b admin.txt
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/logout`
- **Token:** admin
- **Request body:** none
- **Expected status:** `204`
- **Actual response:**

  ```http
  HTTP/1.1 204 No Content
  set-cookie: access_token=""; expires=Mon, 30 Nov 2026 15:33:10 GMT; HttpOnly; Max-Age=0; Path=/; SameSite=strict; Secure
  ```

- **Why:** The server answers with a `Set-Cookie` that empties the cookie with `Max-Age=0`, so the browser deletes it. Only the server can do this, because JavaScript can't touch an `HttpOnly` cookie. The route is public, so logging out works even with an expired token.


## 2. Department endpoints, part 1 (the users below need department 1)

### D1. Create a department (admin)

```bash
curl -i -X POST "$BASE/departments" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Engineering"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/departments`
- **Token:** admin
- **Request body:** `{"name": "Engineering"}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {"id": 1, "name": "Engineering", "created_at": "2026-11-30T15:33:10", "user_count": 0}
  ```

- **Why:** Admin and a valid name: the department is inserted. A new department has `user_count: 0`.

### D2. Create a department with a name that exists (other case)

```bash
curl -i -X POST "$BASE/departments" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "engineering"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/departments`
- **Token:** admin
- **Request body:** `{"name": "engineering"}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "A department with this name already exists"}
  ```

- **Why:** Names are unique **ignoring case**: `department_repository.name_exists()` compares lowercased names, so the service raises `DepartmentNameExists` → 409.

### D3. Create a department with a 1-character name

```bash
curl -i -X POST "$BASE/departments" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "X"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/departments`
- **Token:** admin
- **Request body:** `{"name": "X"}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "name", "message": "String should have at least 2 characters"}]
  }
  ```

- **Why:** `DepartmentName` has `min_length=2`.

### D4. List departments

```bash
curl -i "$BASE/departments" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/departments`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  [{"id": 1, "name": "Engineering", "created_at": "2026-11-30T15:33:10", "user_count": 0}]
  ```

- **Why:** Every role may read departments. `user_count` comes from one `GROUP BY` query (see RELATIONS.md).


## 3. User endpoints (as admin)

### U1. Create a user (admin)

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Ali Raza", "email": "ali.raza@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department_id": 1}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Ali Raza", "email": "ali.raza@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department_id": 1}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 1,
    "name": "Ali Raza",
    "email": "ali.raza@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": {"id": 1, "name": "Engineering"}
  }
  ```

- **Why:** An admin passes `require_role(ADMIN, EDITOR)`, the body is valid, the email is free and department 1 exists, so the user is inserted. 201 Created, and the response shows the department as `{id, name}`. A `user.created` webhook is queued (no webhook is registered yet, so nothing is sent).

### U2. Create a second user

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Sara Khan", "email": "sara.khan@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Sara Khan", "email": "sara.khan@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 2,
    "name": "Sara Khan",
    "email": "sara.khan@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** A user without `department_id` is allowed; `department` is `null`.

### U3. Create a user with several invalid fields

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "A", "email": "not-an-email", "phone": "abc", "company": {"name": ""}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "A", "email": "not-an-email", "phone": "abc", "company": {"name": ""}}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {"field": "name", "message": "String should have at least 2 characters"},
      {"field": "email", "message": "value is not a valid email address: An email address must have an @-sign."},
      {"field": "phone", "message": "Phone number can only contain digits, spaces, + - ( )"},
      {"field": "company.name", "message": "String should have at least 2 characters"}
    ]
  }
  ```

- **Why:** Four fields are wrong at once and all four are reported in one 422: `name` too short, `email` has no `@`, `phone` has letters, `company.name` is empty. Nested fields are shown as `company.name`.

### U4. Create a user with no body fields at all

```bash
curl -i -X POST "$BASE/users" -b admin.txt -H "Content-Type: application/json" -d '{}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {"field": "name", "message": "Field required"},
      {"field": "email", "message": "Field required"},
      {"field": "phone", "message": "Field required"},
      {"field": "company", "message": "Field required"}
    ]
  }
  ```

- **Why:** An empty body: every required field is reported as `Field required`. `city` and `department_id` are optional, so they are not listed.

### U5. Create a user with an email an active user already has

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Ali Copy", "email": "ali.raza@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Ali Copy", "email": "ali.raza@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** `user_repository.email_exists()` finds the active user from U1, so the service raises `EmailAlreadyExists` → 409, before any INSERT.

### U6. Same duplicate email, different case

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Ali Copy", "email": "ALI.RAZA@Example.COM", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Ali Copy", "email": "ALI.RAZA@Example.COM", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** Emails are lowercased by the schema, so `ALI.RAZA@Example.COM` is the same email as U1.

### U7. Create a user in a department that doesn't exist

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Bilal Ahmed", "email": "bilal@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department_id": 99}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Bilal Ahmed", "email": "bilal@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}, "department_id": 99}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "department_id", "message": "Department 99 does not exist"}]
  }
  ```

- **Why:** The body is valid, but department 99 doesn't exist. `_ensure_department_exists()` raises `UnknownDepartment`, which has `field = "department_id"`, so it gets the same 422 shape as a Pydantic error (it's a wrong value in the body, not a missing URL, so not 404).

### U8. List users

```bash
curl -i "$BASE/users" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "items": [
      {
        "id": 1,
        "name": "Ali Raza",
        "email": "ali.raza@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": {"id": 1, "name": "Engineering"}
      },
      {
        "id": 2,
        "name": "Sara Khan",
        "email": "sara.khan@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": null
      }
    ],
    "total": 2,
    "page": 1,
    "limit": 10
  }
  ```

- **Why:** Every role may list users. Default paging is page 1, limit 10; `total` counts all matches.

### U9. Search users

```bash
curl -i "$BASE/users?search=sara&page=1&limit=5" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users?search=sara&page=1&limit=5`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "items": [
      {
        "id": 2,
        "name": "Sara Khan",
        "email": "sara.khan@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": null
      }
    ],
    "total": 1,
    "page": 1,
    "limit": 5
  }
  ```

- **Why:** `search` matches name or email, case-insensitive (`ILIKE`), and the filter runs in SQL.

### U10. List users with limit over 50

```bash
curl -i "$BASE/users?limit=100" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users?limit=100`
- **Token:** admin
- **Request body:** none
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "limit", "message": "Input should be less than or equal to 50"}]
  }
  ```

- **Why:** `limit` is declared as `Query(ge=1, le=50)`, so 100 is rejected before the route runs.

### U11. Filter users by department

```bash
curl -i "$BASE/users?department_id=1" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users?department_id=1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "items": [
      {
        "id": 1,
        "name": "Ali Raza",
        "email": "ali.raza@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": {"id": 1, "name": "Engineering"}
      }
    ],
    "total": 1,
    "page": 1,
    "limit": 10
  }
  ```

- **Why:** `department_id` adds a `WHERE users.department_id = 1` in SQL.

### U12. Get one user

```bash
curl -i "$BASE/users/1" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users/1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 1,
    "name": "Ali Raza",
    "email": "ali.raza@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": {"id": 1, "name": "Engineering"}
  }
  ```

- **Why:** User 1 exists and is not deleted.

### U13. Get a user that does not exist

```bash
curl -i "$BASE/users/9999" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users/9999`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "User not found"}
  ```

- **Why:** No user 9999: `user_service.get_user()` raises `UserNotFound` → 404.

### U14. Get /users/abc (id is not a number)

```bash
curl -i "$BASE/users/abc" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users/abc`
- **Token:** admin
- **Request body:** none
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "user_id", "message": "Input should be a valid integer, unable to parse string as an integer"}]
  }
  ```

- **Why:** The route declares `user_id: int`, so `abc` fails validation (422) before any code runs.

### U15. Replace a user (PUT)

```bash
curl -i -X PUT "$BASE/users/2" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Sara Khan", "email": "sara.khan@example.com", "phone": "0321-1234567", "city": "Karachi", "company": {"name": "Tech Solutions"}}'
```

- **Method:** `PUT`
- **URL:** `http://localhost:8000/users/2`
- **Token:** admin
- **Request body:** `{"name": "Sara Khan", "email": "sara.khan@example.com", "phone": "0321-1234567", "city": "Karachi", "company": {"name": "Tech Solutions"}}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 2,
    "name": "Sara Khan",
    "email": "sara.khan@example.com",
    "phone": "0321-1234567",
    "city": "Karachi",
    "company": {"name": "Tech Solutions"},
    "department": null
  }
  ```

- **Why:** PUT replaces every field. The user keeps its own email: `email_exists(..., exclude_user_id=2)` skips the user being updated, so it's not a duplicate.

### U16. Replace a user that does not exist

```bash
curl -i -X PUT "$BASE/users/9999" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Nobody Here", "email": "nobody@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `PUT`
- **URL:** `http://localhost:8000/users/9999`
- **Token:** admin
- **Request body:** `{"name": "Nobody Here", "email": "nobody@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "User not found"}
  ```

- **Why:** Nothing to replace → 404. The body was valid; the user lookup failed.

### U17. Change one field (PATCH)

```bash
curl -i -X PATCH "$BASE/users/2" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"phone": "+92 300 7654321"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/2`
- **Token:** admin
- **Request body:** `{"phone": "+92 300 7654321"}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 2,
    "name": "Sara Khan",
    "email": "sara.khan@example.com",
    "phone": "+92 300 7654321",
    "city": "Karachi",
    "company": {"name": "Tech Solutions"},
    "department": null
  }
  ```

- **Why:** PATCH uses `model_dump(exclude_unset=True)`, so only `phone` changes; every other field keeps its value.

### U18. PATCH a required field to null

```bash
curl -i -X PATCH "$BASE/users/2" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": null}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/2`
- **Token:** admin
- **Request body:** `{"name": null}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "name", "message": "Field cannot be null; leave it out to keep the current value"}]
  }
  ```

- **Why:** Leaving a field out means "don't change it". Sending `null` for a required field is refused by `reject_explicit_null`, instead of failing later in the database.

### U19. PATCH a user's email to another active user's email

```bash
curl -i -X PATCH "$BASE/users/2" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"email": "ali.raza@example.com"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/2`
- **Token:** admin
- **Request body:** `{"email": "ali.raza@example.com"}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** User 2 may not take user 1's email: the email check excludes only user 2 itself.

### U20. List users without a token

```bash
curl -i "$BASE/users"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users`
- **Token:** none
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Not authenticated"}
  ```

- **Why:** `/users` has a router-level dependency, `get_current_account`, so every route needs a token. No token → 401, even for reading.

### U21. Create a user without a token

```bash
curl -i -X POST "$BASE/users" \
  -H "Content-Type: application/json" \
  -d '{"name": "No Token", "email": "no.token@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** none
- **Request body:** `{"name": "No Token", "email": "no.token@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Not authenticated"}
  ```

- **Why:** 401, not 403: authentication is always checked before the role (`require_role` builds on `get_current_account`).


## 4. Deleted-user email reuse

### R1. Create a user with reuse@example.com

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "First Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "First Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 3,
    "name": "First Owner",
    "email": "reuse@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** `reuse@example.com` is free, so the user is created.

### R2. Try the same email while the first user is still active

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Second Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Second Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** The first owner is still active, so the email is taken.

### R3. Delete the first user (soft delete)

```bash
curl -i -X DELETE "$BASE/users/3" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/users/3`
- **Token:** admin
- **Request body:** none
- **Expected status:** `204`
- **Actual response:**

  ```http
  HTTP/1.1 204 No Content
  ```

- **Why:** **Soft delete:** `delete_user()` sets `is_deleted = True` and `deleted_at`, keeps the row, and returns 204 with no body. A `user.deleted` webhook is queued.

### R4. The deleted user is hidden

```bash
curl -i "$BASE/users/3" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users/3`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "User not found"}
  ```

- **Why:** `get_active_user_by_id()` treats a deleted row as missing, so the API hides it: 404.

### R5. Delete the same user again

```bash
curl -i -X DELETE "$BASE/users/3" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/users/3`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "User not found"}
  ```

- **Why:** Deleting a deleted user is a 404 too, for the same reason.

### R6. Create a new user with the deleted user's email

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Second Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Second Owner", "email": "reuse@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 4,
    "name": "Second Owner",
    "email": "reuse@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** **Deleted-email reuse.** `email_exists()` only looks at rows with `is_deleted = false`, and the database index `uq_users_email_active` is *partial*: it only covers rows `WHERE is_deleted = 0`. The deleted row (id 3) doesn't count, so the email can be used again. The new user gets a new id (4); the old row is still in the table.

### R7. A third user with that email (now active again)

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Third Owner", "email": "REUSE@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Third Owner", "email": "REUSE@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** Now user 4 is an active owner of `reuse@example.com`, so the rule applies again: two **active** users can never share an email (even in different case).

### R8. PATCH another user to that email

```bash
curl -i -X PATCH "$BASE/users/1" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"email": "reuse@example.com"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/1`
- **Token:** admin
- **Request body:** `{"email": "reuse@example.com"}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** The same rule for updates: user 1 can't take the email of active user 4.


## 5. Viewer permissions

### V1. Viewer lists users

```bash
curl -i "$BASE/users" -b viewer.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users`
- **Token:** viewer
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "items": [
      {
        "id": 1,
        "name": "Ali Raza",
        "email": "ali.raza@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": {"id": 1, "name": "Engineering"}
      },
      {
        "id": 2,
        "name": "Sara Khan",
        "email": "sara.khan@example.com",
        "phone": "+92 300 7654321",
        "city": "Karachi",
        "company": {"name": "Tech Solutions"},
        "department": null
      },
      {
        "id": 4,
        "name": "Second Owner",
        "email": "reuse@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": null
      }
    ],
    "total": 3,
    "page": 1,
    "limit": 10
  }
  ```

- **Why:** Viewers may read. Only users 1, 2 and 4 are listed: deleted user 3 is hidden.

### V2. Viewer creates a user

```bash
curl -i -X POST "$BASE/users" \
  -b viewer.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Viewer Try", "email": "viewer.try@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** viewer
- **Request body:** `{"name": "Viewer Try", "email": "viewer.try@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** The viewer is logged in (so not 401) but `require_role(ADMIN, EDITOR)` doesn't allow `viewer`: `PermissionDenied` → 403.

### V3. Viewer updates a user

```bash
curl -i -X PATCH "$BASE/users/1" \
  -b viewer.txt \
  -H "Content-Type: application/json" \
  -d '{"city": "Multan"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/1`
- **Token:** viewer
- **Request body:** `{"city": "Multan"}`
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** PATCH needs admin or editor too.

### V4. Viewer deletes a user

```bash
curl -i -X DELETE "$BASE/users/1" -b viewer.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/users/1`
- **Token:** viewer
- **Request body:** none
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** DELETE needs admin.

### V5. Viewer lists webhooks

```bash
curl -i "$BASE/webhooks" -b viewer.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** viewer
- **Request body:** none
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** All `/webhooks` routes need admin (router-level `require_role(Role.ADMIN)`).


## 6. Editor permissions

### E1. Log in as editor

```bash
curl -i -X POST "$BASE/auth/login" \
  -c editor.txt \
  -H "Content-Type: application/json" \
  -d '{"email": "editor@example.com", "password": "EditorPass123"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/auth/login`
- **Token:** none
- **Request body:** `{"email": "editor@example.com", "password": "EditorPass123"}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK
  set-cookie: access_token=<JWT>; HttpOnly; Max-Age=1800; Path=/; SameSite=strict; Secure

  {"id": 2, "email": "editor@example.com", "role": "editor"}
  ```

- **Why:** The editor account was made with `python -m scripts.create_admin --email editor@example.com --role editor`. Login works the same for every role; the role is in the response.

### E2. Editor lists users

```bash
curl -i "$BASE/users" -b editor.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users`
- **Token:** editor
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "items": [
      {
        "id": 1,
        "name": "Ali Raza",
        "email": "ali.raza@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": {"id": 1, "name": "Engineering"}
      },
      {
        "id": 2,
        "name": "Sara Khan",
        "email": "sara.khan@example.com",
        "phone": "+92 300 7654321",
        "city": "Karachi",
        "company": {"name": "Tech Solutions"},
        "department": null
      },
      {
        "id": 4,
        "name": "Second Owner",
        "email": "reuse@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
        "department": null
      }
    ],
    "total": 3,
    "page": 1,
    "limit": 10
  }
  ```

- **Why:** Editors may read.

### E3. Editor creates a user

```bash
curl -i -X POST "$BASE/users" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Editor Made", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** editor
- **Request body:** `{"name": "Editor Made", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 5,
    "name": "Editor Made",
    "email": "editor.made@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** **Editor may create:** `POST /users` uses `ADMIN_OR_EDITOR`, so the editor passes the role check. The new user is created like an admin would create it.

### E4. Editor replaces a user (PUT)

```bash
curl -i -X PUT "$BASE/users/5" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Editor Made", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Quetta", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `PUT`
- **URL:** `http://localhost:8000/users/5`
- **Token:** editor
- **Request body:** `{"name": "Editor Made", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Quetta", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 5,
    "name": "Editor Made",
    "email": "editor.made@example.com",
    "phone": "0321-1234567",
    "city": "Quetta",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** **Editor may replace (PUT):** same `ADMIN_OR_EDITOR` rule.

### E5. Editor changes one field (PATCH)

```bash
curl -i -X PATCH "$BASE/users/5" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"city": "Peshawar"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/users/5`
- **Token:** editor
- **Request body:** `{"city": "Peshawar"}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 5,
    "name": "Editor Made",
    "email": "editor.made@example.com",
    "phone": "0321-1234567",
    "city": "Peshawar",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** **Editor may update (PATCH).**

### E6. Editor creates a duplicate email

```bash
curl -i -X POST "$BASE/users" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Editor Dup", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** editor
- **Request body:** `{"name": "Editor Dup", "email": "editor.made@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {"detail": "This email already exists"}
  ```

- **Why:** Editors follow the same business rules as admins: a duplicate email is still a 409.

### E7. Editor deletes a user

```bash
curl -i -X DELETE "$BASE/users/5" -b editor.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/users/5`
- **Token:** editor
- **Request body:** none
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** **Editor may not delete:** `DELETE /users/{id}` uses `ADMIN_ONLY`, so `require_role` raises `PermissionDenied` → 403. The check runs before the route, so nothing is changed.

### E8. The user the editor tried to delete still exists

```bash
curl -i "$BASE/users/5" -b editor.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/users/5`
- **Token:** editor
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {
    "id": 5,
    "name": "Editor Made",
    "email": "editor.made@example.com",
    "phone": "0321-1234567",
    "city": "Peshawar",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Why:** Proof that E7 changed nothing: the user is still there and still active.

### E9. Editor registers a webhook

```bash
curl -i -X POST "$BASE/webhooks" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/webhooks", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** editor
- **Request body:** `{"url": "https://example.com/webhooks", "events": ["user.created"]}`
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** **Editor may not manage webhooks:** a webhook sends user data to an outside URL, so only admins decide where it goes.

### E10. Editor lists webhooks

```bash
curl -i "$BASE/webhooks" -b editor.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** editor
- **Request body:** none
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** Even listing webhooks is admin-only (the list shows where data is sent).

### E11. Editor creates a department

```bash
curl -i -X POST "$BASE/departments" \
  -b editor.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Sales"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/departments`
- **Token:** editor
- **Request body:** `{"name": "Sales"}`
- **Expected status:** `403`
- **Actual response:**

  ```http
  HTTP/1.1 403 Forbidden

  {"detail": "You do not have permission to perform this action"}
  ```

- **Why:** Creating, renaming and deleting departments is admin-only.

### E12. Editor reads departments

```bash
curl -i "$BASE/departments" -b editor.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/departments`
- **Token:** editor
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  [{"id": 1, "name": "Engineering", "created_at": "2026-11-30T15:33:10", "user_count": 1}]
  ```

- **Why:** Reading departments is allowed for every role (the user form needs the list).


## 7. Department endpoints, part 2

### D5. Get one department

```bash
curl -i "$BASE/departments/1" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/departments/1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {"id": 1, "name": "Engineering", "created_at": "2026-11-30T15:33:10", "user_count": 1}
  ```

- **Why:** The department exists; `user_count` is 1 because Ali Raza (U1) is in it.

### D6. Rename a department

```bash
curl -i -X PATCH "$BASE/departments/1" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Platform Engineering"}'
```

- **Method:** `PATCH`
- **URL:** `http://localhost:8000/departments/1`
- **Token:** admin
- **Request body:** `{"name": "Platform Engineering"}`
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  {"id": 1, "name": "Platform Engineering", "created_at": "2026-11-30T15:33:10", "user_count": 1}
  ```

- **Why:** PATCH changes only the fields sent; the new name is free, so it is saved.

### D7. Delete a department that still has users

```bash
curl -i -X DELETE "$BASE/departments/1" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/departments/1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `409`
- **Actual response:**

  ```http
  HTTP/1.1 409 Conflict

  {
    "detail": "Cannot delete this department: 1 user(s) are still assigned to it. Move them to another department or remove their department first."
  }
  ```

- **Why:** A department with active users can't be deleted; users are never deleted or moved by it, so `DepartmentHasUsers` → 409 with the number of users.

### D8. Create and delete an empty department

```bash
curl -i -X POST "$BASE/departments" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Temporary"}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/departments`
- **Token:** admin
- **Request body:** `{"name": "Temporary"}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {"id": 2, "name": "Temporary", "created_at": "2026-11-30T15:33:11", "user_count": 0}
  ```

- **Why:** A new empty department, to show a successful delete next.

### D9. Delete the empty department

```bash
curl -i -X DELETE "$BASE/departments/2" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/departments/2`
- **Token:** admin
- **Request body:** none
- **Expected status:** `204`
- **Actual response:**

  ```http
  HTTP/1.1 204 No Content
  ```

- **Why:** No active users, so the delete is allowed: 204 No Content (no body).

### D10. Get a department that does not exist

```bash
curl -i "$BASE/departments/2" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/departments/2`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "Department not found"}
  ```

- **Why:** It was deleted in D9 → `DepartmentNotFound` → 404.


## 8. Webhook endpoints

### W1. Register a webhook (public URL)

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/webhooks", "events": ["user.created", "user.updated", "user.deleted"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://example.com/webhooks", "events": ["user.created", "user.updated", "user.deleted"]}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 1,
    "url": "https://example.com/webhooks",
    "events": ["user.created", "user.updated", "user.deleted"],
    "created_at": "2026-11-30T15:33:11",
    "secret": "whsec_Z9cSDp...(shortened)"
  }
  ```

- **Why:** A public `https` URL with three known events. `example.com` is resolved and every address it resolves to is public, so the subscription is saved. The response includes the signing `secret` (shortened here). **It is shown only this once.**

### W2. List webhooks (the secret is not shown)

```bash
curl -i "$BASE/webhooks" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  [
    {
      "id": 1,
      "url": "https://example.com/webhooks",
      "events": ["user.created", "user.updated", "user.deleted"],
      "created_at": "2026-11-30T15:33:11"
    }
  ]
  ```

- **Why:** `WebhookResponse` has no `secret` field, so the list never shows it, although the database row has it.

### W3. Register with an unknown event

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/webhooks", "events": ["user.exploded"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://example.com/webhooks", "events": ["user.exploded"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "events.0", "message": "Input should be 'user.created', 'user.updated' or 'user.deleted'"}]
  }
  ```

- **Why:** `events` is a list of the `WebhookEvent` enum, so an unknown event is a 422.

### W4. Register with no events

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/webhooks", "events": []}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://example.com/webhooks", "events": []}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "events", "message": "List should have at least 1 item after validation, not 0"}]
  }
  ```

- **Why:** `events` has `min_length=1`: a webhook that listens to nothing is a mistake.

### W5. Register an ftp:// URL

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "ftp://example.com/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "ftp://example.com/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "url", "message": "URL scheme should be 'http' or 'https'"}]
  }
  ```

- **Why:** The URL type is `HttpUrl`, so only `http` and `https` are accepted.

### W6. Delivery history of a webhook

```bash
curl -i "$BASE/webhooks/1/deliveries" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks/1/deliveries`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  []
  ```

- **Why:** No user changed since W1 was registered, so there are no delivery attempts yet: an empty list.

### W7. Delivery history of a webhook that does not exist

```bash
curl -i "$BASE/webhooks/9999/deliveries" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks/9999/deliveries`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "Webhook not found"}
  ```

- **Why:** `list_deliveries()` checks the webhook exists first, so a missing webhook is 404, not an empty list.

### W8. Delete the webhook

```bash
curl -i -X DELETE "$BASE/webhooks/1" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/webhooks/1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `204`
- **Actual response:**

  ```http
  HTTP/1.1 204 No Content
  ```

- **Why:** The subscription is deleted (with its delivery history, through the cascade). 204, no body.

### W9. Delete it again

```bash
curl -i -X DELETE "$BASE/webhooks/1" -b admin.txt
```

- **Method:** `DELETE`
- **URL:** `http://localhost:8000/webhooks/1`
- **Token:** admin
- **Request body:** none
- **Expected status:** `404`
- **Actual response:**

  ```http
  HTTP/1.1 404 Not Found

  {"detail": "Webhook not found"}
  ```

- **Why:** Already deleted → `WebhookNotFound` → 404.

### W10. List webhooks without a token

```bash
curl -i "$BASE/webhooks"
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** none
- **Request body:** none
- **Expected status:** `401`
- **Actual response:**

  ```http
  HTTP/1.1 401 Unauthorized
  www-authenticate: Bearer

  {"detail": "Not authenticated"}
  ```

- **Why:** No token → 401 (checked before the admin role).


## 9. SSRF protection

### S1. Loopback IP

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://127.0.0.1:5432/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://127.0.0.1:5432/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "127.0.0.1 is a loopback address (set ALLOW_LOCAL_WEBHOOKS=true only for local development)"
      }
    ]
  }
  ```

- **Why:** **SSRF.** An admin could point a webhook at a service inside our network (here PostgreSQL's port) and make the API send it requests. `WebhookCreate.reject_internal_host` calls `url_safety.check_host()` with no DNS lookup: `127.0.0.1` is loopback → 422 on the `url` field.

### S2. localhost by name

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://localhost:9000/webhooks", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://localhost:9000/webhooks", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "localhost is not allowed (set ALLOW_LOCAL_WEBHOOKS=true only for local development)"
      }
    ]
  }
  ```

- **Why:** `localhost` is a name, not an IP, but `is_local_hostname()` knows it (and `*.localhost`) always means this machine.

### S3. Private 10.x address

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://10.0.0.5/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://10.0.0.5/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "url", "message": "10.0.0.5 is a private address"}]}
  ```

- **Why:** `10.0.0.0/8` is a private network (`ip.is_private`).

### S4. Private 192.168.x address

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://192.168.1.10/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://192.168.1.10/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "url", "message": "192.168.1.10 is a private address"}]}
  ```

- **Why:** `192.168.0.0/16` is private.

### S5. Private 172.16.x address

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://172.16.0.1/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://172.16.0.1/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "url", "message": "172.16.0.1 is a private address"}]}
  ```

- **Why:** `172.16.0.0/12` is private.

### S6. Cloud metadata (link-local)

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://169.254.169.254/latest/meta-data/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://169.254.169.254/latest/meta-data/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "url", "message": "169.254.169.254 is a link-local address"}]
  }
  ```

- **Why:** `169.254.169.254` is the cloud metadata service (AWS, GCP, Azure), which can hand out the server's credentials. It is link-local, and blocked even when `ALLOW_LOCAL_WEBHOOKS=true`.

### S7. IPv6 loopback

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://[::1]:8000/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://[::1]:8000/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "::1 is a loopback address (set ALLOW_LOCAL_WEBHOOKS=true only for local development)"
      }
    ]
  }
  ```

- **Why:** IPv6 loopback. `parse_ip()` strips the brackets.

### S8. IPv4-mapped IPv6 loopback

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://[::ffff:127.0.0.1]/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://[::ffff:127.0.0.1]/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "127.0.0.1 is a loopback address (set ALLOW_LOCAL_WEBHOOKS=true only for local development)"
      }
    ]
  }
  ```

- **Why:** An IPv4-mapped IPv6 address reaches `127.0.0.1`. `_unwrap_ipv4()` takes the IPv4 address out before checking, so the trick doesn't work.

### S9. Loopback written as one decimal number

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://2130706433/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://2130706433/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "127.0.0.1 is a loopback address (set ALLOW_LOCAL_WEBHOOKS=true only for local development)"
      }
    ]
  }
  ```

- **Why:** `2130706433` is `127.0.0.1` written as one number. Pydantic normalises the host to `127.0.0.1` before our check runs, so it's caught like S1.

### S10. 0.0.0.0

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://0.0.0.0:8000/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://0.0.0.0:8000/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "url", "message": "0.0.0.0 is a private address"}]}
  ```

- **Why:** `0.0.0.0` means "this host" on many systems; Python counts it as private.

### S11. Carrier-grade NAT range (100.64.0.0/10)

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://100.64.0.1/", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://100.64.0.1/", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "url", "message": "100.64.0.1 is not a public internet address"}]
  }
  ```

- **Why:** `100.64.0.0/10` is shared carrier-grade NAT space: not private by Python's rules, but not public either. `not ip.is_global` catches it.

### S12. Hostname that resolves to a private IP

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://internal.corp.test/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://internal.corp.test/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "url", "message": "Webhook URL is not allowed: 10.0.0.5 is a private address"}]
  }
  ```

- **Note:** `internal.corp.test` is a made-up name. In the capture its DNS answer was faked as `10.0.0.5` (like the tests' `fake_dns` fixture). Against a real server, use a real hostname that resolves to a private address.
- **Why:** The URL is a hostname, so the schema check (no DNS) lets it through. `webhook_service.create_subscription()` resolves it with `url_safety.resolve_safe()`: it points at `10.0.0.5`, so `UnsafeWebhookUrl` → 422. That's why the message starts with "Webhook URL is not allowed".

### S13. Hostname with one public and one private IP

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://mixed.corp.test/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://mixed.corp.test/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [{"field": "url", "message": "Webhook URL is not allowed: 192.168.1.20 is a private address"}]
  }
  ```

- **Note:** Made-up name; its DNS answer was faked as `93.184.215.14` **and** `192.168.1.20`.
- **Why:** **Every** address must be safe, not just the first: otherwise the connection could pick the private one.

### S14. Hostname that does not resolve

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "https://does-not-exist.corp.test/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "https://does-not-exist.corp.test/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {
    "detail": "Validation failed",
    "errors": [
      {
        "field": "url",
        "message": "Webhook URL is not allowed: could not resolve host 'does-not-exist.corp.test'"
      }
    ]
  }
  ```

- **Note:** `.test` names never resolve (RFC 2606), so this one is real behaviour.
- **Why:** A host that can't be resolved can't be checked, so it is refused.

### S15. localhost with ALLOW_LOCAL_WEBHOOKS=true

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://localhost:9000/webhooks", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://localhost:9000/webhooks", "events": ["user.created"]}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 1,
    "url": "http://localhost:9000/webhooks",
    "events": ["user.created"],
    "created_at": "2026-11-30T15:33:12",
    "secret": "whsec_fR3gFd...(shortened)"
  }
  ```

- **Note:** Restart the API with `ALLOW_LOCAL_WEBHOOKS=true` in `.env` first (and set it back to `false` after S16).
- **Why:** With the flag on, loopback (`localhost`, `127.0.0.0/8`, `::1`) is allowed, so the demo receiver (`python -m scripts.webhook_receiver` on port 9000) can be used on your own machine.

### S16. Private IP with ALLOW_LOCAL_WEBHOOKS=true

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://192.168.1.10/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://192.168.1.10/hook", "events": ["user.created"]}`
- **Expected status:** `422`
- **Actual response:**

  ```http
  HTTP/1.1 422 Unprocessable Content

  {"detail": "Validation failed", "errors": [{"field": "url", "message": "192.168.1.10 is a private address"}]}
  ```

- **Note:** Still with `ALLOW_LOCAL_WEBHOOKS=true`.
- **Why:** The flag only opens **loopback**. Private and link-local addresses are still refused, even in development.

### S17. DNS rebinding, step 1: register a hostname that is public now

```bash
curl -i -X POST "$BASE/webhooks" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"url": "http://rebind.corp.test:8080/hook", "events": ["user.created"]}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/webhooks`
- **Token:** admin
- **Request body:** `{"url": "http://rebind.corp.test:8080/hook", "events": ["user.created"]}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 1,
    "url": "http://rebind.corp.test:8080/hook",
    "events": ["user.created"],
    "created_at": "2026-11-30T15:33:12",
    "secret": "whsec_c7fbub...(shortened)"
  }
  ```

- **Note:** Made-up name; at this moment its DNS answer was faked as the public IP `93.184.215.14`.
- **Why:** At registration the name points at a public IP, so it passes both registration checks and is saved.

### S18. DNS rebinding, step 2: DNS now points at 127.0.0.1; create a user

```bash
curl -i -X POST "$BASE/users" \
  -b admin.txt \
  -H "Content-Type: application/json" \
  -d '{"name": "Rebind Test", "email": "rebind@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}'
```

- **Method:** `POST`
- **URL:** `http://localhost:8000/users`
- **Token:** admin
- **Request body:** `{"name": "Rebind Test", "email": "rebind@example.com", "phone": "0321-1234567", "city": "Lahore", "company": {"name": "Cloud Pacer"}}`
- **Expected status:** `201`
- **Actual response:**

  ```http
  HTTP/1.1 201 Created

  {
    "id": 6,
    "name": "Rebind Test",
    "email": "rebind@example.com",
    "phone": "0321-1234567",
    "city": "Lahore",
    "company": {"name": "Cloud Pacer"},
    "department": null
  }
  ```

- **Note:** Between S17 and S18 the fake DNS answer for `rebind.corp.test` was changed to `127.0.0.1`: that is what a DNS-rebinding attacker does.
- **Why:** The user is created normally (201): the webhook problem never affects the API response, because delivery runs in a background task after it. In the background, `safe_http.GuardedBackend.connect_tcp()` resolves the host **again**, sees `127.0.0.1`, and refuses before opening any socket.

### S19. DNS rebinding, step 3: the delivery history

```bash
curl -i "$BASE/webhooks/1/deliveries" -b admin.txt
```

- **Method:** `GET`
- **URL:** `http://localhost:8000/webhooks/1/deliveries`
- **Token:** admin
- **Request body:** none
- **Expected status:** `200`
- **Actual response:**

  ```http
  HTTP/1.1 200 OK

  [
    {
      "id": 1,
      "event_id": "6d2e832f-fb25-4ff3-afd9-94e0fd21e851",
      "event": "user.created",
      "attempt": 1,
      "success": false,
      "status_code": null,
      "error": "Blocked: 127.0.0.1 is a loopback address (set ALLOW_LOCAL_WEBHOOKS=true only for local development)",
      "duration_ms": 0,
      "created_at": "2026-11-30T15:33:12"
    }
  ]
  ```

- **Why:** The blocked attempt is saved as a failed delivery with `status_code: null` (no request was ever sent) and an error starting with `Blocked:`. There is only **one** attempt: a blocked destination isn't retried, since the answer would be the same. This is why checking only at registration is not enough.

---

## What the results show

| Area | Tests | Result |
|---|---|---|
| Login, cookie and tokens | A1–A18 | Passwords are hashed and never returned; the token is only in an `HttpOnly; Secure; SameSite=strict` cookie; wrong email and wrong password look the same; tampered, unsigned (`alg: none`), expired and claim-less tokens are all 401 |
| Validation (422) | A4, A9, U3, U4, U7, U10, U14, U18, W3–W5, D3 | Every invalid field is listed at once, in one format, also for errors found by the service (`department_id`, webhook `url`) |
| Conflicts (409) | A2, A3, U5, U6, U19, R2, R7, R8, E6, D2, D7 | Emails are unique among **active** users and accounts, ignoring case; department names likewise; a department with users can't be deleted |
| Deleted-user email reuse | R1–R8 | A soft-deleted user's email is free again (201); the new active owner then blocks it again (409) |
| Roles (401 vs 403) | U20, U21, V1–V5, E1–E12, W10 | No token → 401 first; viewer may only read; editor may create and update but not delete or touch webhooks/departments → 403 |
| SSRF | S1–S19 | Loopback, private, link-local, CGNAT, encoded and IPv6-wrapped addresses are refused at registration; hostnames are resolved and every address checked; a host that later rebinds to 127.0.0.1 is blocked at delivery and not retried |

The automated tests (`pytest`) check the same rules and more; this file shows
them working through the HTTP API, one request at a time.
