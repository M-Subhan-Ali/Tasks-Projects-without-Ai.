# Authentication & Authorization Flow

How the backend knows **who** is calling (authentication) and **what they may do**
(authorization), from registration to an expired token.

- **Authentication** = *who are you?* Email + password once, then a signed JWT in a cookie.
- **Authorization** = *what may you do?* The account's role: `viewer`, `editor` or `admin`.

| Piece | File | Main functions |
|---|---|---|
| Routes | `app/routers/auth.py` | `register()`, `login()`, `logout()`, `me()` |
| Rules | `app/services/auth_service.py` | `register()`, `login()`, `get_account_from_token()` |
| Crypto | `app/security.py` | `hash_password()`, `verify_password()`, `burn_password_check_time()`, `create_access_token()`, `decode_access_token()` |
| Guards | `app/dependencies.py` | `get_current_account()` (401), `require_role()` (403) |
| Settings | `app/config.py` | `JWT_SECRET`, `JWT_EXPIRE_MINUTES`, `JWT_ALGORITHM`, `AUTH_COOKIE_NAME`, `COOKIE_SECURE` |
| Database | `app/models.py`, `app/repositories/account_repository.py` | `Account` (`email`, `hashed_password`, `role`) |
| Frontend | `frontend/src/services/apiClient.ts`, `context/AuthProvider.tsx` | `request()` with `credentials: "include"`, `/auth/me` on page load |

`Account` is separate from `User`: a **User** is data the app manages (name, phone,
company...); an **Account** is someone who can log in and manage users.

---

## 1. User registration

`POST /auth/register` `{"email": "viewer@example.com", "password": "ViewerPass123"}`

```mermaid
sequenceDiagram
    participant B as Browser
    participant R as routers/auth.py register()
    participant S as auth_service.register()
    participant DB as accounts table
    B->>R: POST /auth/register {email, password}
    R->>R: Pydantic RegisterRequest: valid email (lowercased), password 8–128 chars
    alt invalid
        R-->>B: 422 (every bad field listed)
    end
    R->>S: register(db, data)
    S->>DB: account_repository.email_exists() (lower(email) = ?)
    alt email taken
        S-->>B: 409 "This email already exists"
    else new email
        S->>S: hash_password(password) → "$argon2id$v=19$..."
        S->>DB: INSERT accounts (email, hashed_password, role='viewer') + COMMIT
        R-->>B: 201 {"id": 3, "email": "viewer@example.com", "role": "viewer"}
    end
```

- **`RegisterRequest`** (`schemas.py`): `email: Email` (validated by `EmailStr`, then
  lowercased by `_normalize_email`, so `A@x.com` and `a@x.com` are one account) and
  `password: str = Field(min_length=8, max_length=128)`. The **max** length matters
  too: hashing is deliberately slow, so a 10 MB "password" would be a cheap way to
  tie up the server. Passwords are not trimmed: spaces are part of the password.
- **Always a viewer.** `RegisterRequest` has no `role` field, so a client sending
  `"role": "admin"` is ignored, and the service writes `Role.VIEWER.value`. Admins
  and editors only come from the command line:
  `python -m scripts.create_admin --email ... [--role editor]`.
- **Only the hash is stored**, never the password. The response uses
  `AccountResponse` (`id`, `email`, `role`), so the hash never leaves the server.
- **Race:** two requests with the same new email can both pass the
  `email_exists()` check. The database constraint `uq_accounts_email` stops the
  second INSERT with `IntegrityError`; `add_account()` rolls back, and
  `is_unique_violation(error, "uq_accounts_email", "accounts.email")` turns it into
  the same 409.

## 2. Login

`POST /auth/login` `{"email": "admin@example.com", "password": "AdminPass123"}`

```mermaid
sequenceDiagram
    participant B as Browser
    participant R as routers/auth.py login()
    participant S as auth_service.login()
    participant DB as accounts table
    B->>R: POST /auth/login {email, password}
    R->>S: login(db, data)
    S->>DB: account_repository.get_by_email()
    alt no such email
        S->>S: burn_password_check_time(password)  (same ~70 ms as a real check)
        S-->>B: 401 "Invalid email or password"
    else wrong password
        S->>S: verify_password(hash, password) → False
        S-->>B: 401 "Invalid email or password"
    else correct
        S->>S: create_access_token(account.id, account.role)
        S-->>R: LoginResult(account, access_token)
        R->>R: response.set_cookie("access_token", token, HttpOnly, Secure, SameSite=strict, Max-Age=1800)
        R-->>B: 200 {"id": 1, "email": "admin@example.com", "role": "admin"} + Set-Cookie
    end
```

- **One answer for both failures.** Unknown email and wrong password both raise
  `InvalidCredentials` → 401 `Invalid email or password`. Two different messages
  would let anyone test which emails have accounts. The server log does say which
  case it was (`Login failed: unknown email` / `wrong password account_id=4`), never
  the email itself, so many failures in a row can be spotted.
- **Same timing for both failures.** See section 3.
- The **token is not in the JSON body**, only in the `Set-Cookie` header (sections 4–5).

## 3. Password verification

`security.py` uses **Argon2id** through `argon2-cffi` (`PasswordHasher()` with the
library defaults, which follow RFC 9106). A stored hash looks like this:

```
$argon2id$v=19$m=65536,t=3,p=4$g8QT/+0DUzAJ5W678icmEA$gjQDFJvHGZ/R5T9PWnise0DtddcOpYhKr+R48xR1Q7Q
 └ algo ─┘ └ver┘ └ 64 MiB, 3 passes, 4 lanes ┘└──── salt ──────┘└──────────── hash ─────────────────┘
```

- **One-way:** you can't get the password back from the hash; you can only hash a
  guess and compare.
- **Salted:** a random salt is made for each hash and stored inside it. Two
  accounts with the same password get different hashes, so precomputed
  (rainbow) tables don't work.
- **Slow and memory-hard:** each check costs ~70–90 ms and 64 MiB on this machine.
  That's nothing for one login, but very expensive for someone trying billions of
  guesses against a stolen database, on GPUs too.

```python
def verify_password(hashed_password: str, password: str) -> bool:
    try:
        return _password_hasher.verify(hashed_password, password)
    except (VerificationError, InvalidHashError):
        return False
```

`verify()` reads the parameters and salt **from the stored hash**, hashes the
password the same way, and compares the results in constant time. A mismatch
raises `VerifyMismatchError` (a `VerificationError`); a broken stored hash raises
`InvalidHashError`. Both become `False`, so the caller only ever sees True/False.

**Timing.** If the email doesn't exist, there is no hash to check, so a naive login
would answer in ~0 ms instead of ~70 ms, and the response time alone would tell an
attacker the email has no account. `burn_password_check_time(password)` verifies
the password against `_DUMMY_HASH` (a hash made once at startup) and throws the
result away, so both failures take the same time. See `CODE_WALKTHROUGH.md` §1.

## 4. JWT generation

```python
def create_access_token(account_id: int, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(account_id),                               # who: the account id (a string, per the spec)
        "role": role,                                         # for the frontend's display only
        "iat": now,                                           # issued at
        "exp": now + timedelta(minutes=JWT_EXPIRE_MINUTES),   # expires (30 min by default)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")
```

A JWT is three base64url parts joined by dots: `header.payload.signature`.
Example (made with a throwaway secret):

```
eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9                       header
.eyJzdWIiOiIxIiwicm9sZSI6ImFkbWluIiwiaWF0IjoxNzk2MDUzMTMzLCJleHAiOjE3OTYwNTQ5MzN9   payload
.7PeDnSnlks4sxQkvrKLMAcEe1ByDs57_AKFARow6yA0               signature
```

```
header     {"alg":"HS256","typ":"JWT"}
payload    {"sub":"1","role":"admin","iat":1796053133,"exp":1796054933}
signature  HMAC-SHA256(key = JWT_SECRET, message = "<header>.<payload>")
```

- The payload is **encoded, not encrypted**: anyone holding the token can read it.
  Never put secrets in it.
- The **signature** proves two things: the server made this token, and nobody
  changed the header or payload since. Changing one character of the payload
  makes the signature wrong, and only someone with `JWT_SECRET` can make a new one.
- `JWT_SECRET` is checked at startup by `config._read_jwt_secret()`: the app
  refuses to start if it is missing, shorter than 32 characters, or still the
  `change-me...` placeholder.
- **Stateless:** the server stores no session. Everything it needs to identify the
  caller is in the signed token (plus one database lookup, section 7).

## 5. Cookie creation

`routers/auth.py` → `login()`:

```python
response.set_cookie(
    key=AUTH_COOKIE_NAME,            # "access_token"
    value=result.access_token,
    max_age=JWT_EXPIRE_MINUTES * 60, # 1800 s: the browser drops it when the token expires
    httponly=True,                   # JavaScript can't read it (document.cookie)
    secure=COOKIE_SECURE,            # only sent over HTTPS (localhost counts as secure)
    samesite="strict",               # never sent on requests started by another site (CSRF)
    path="/",                        # sent to every path of the API
)
```

The header the browser receives (real response, token replaced):

```
Set-Cookie: access_token=<JWT>; HttpOnly; Max-Age=1800; Path=/; SameSite=strict; Secure
```

| Flag | Protects against |
|---|---|
| `HttpOnly` | **XSS token theft.** Injected JavaScript can't read the token, so it can't send it to an attacker |
| `Secure` | **Sniffing.** The cookie never travels over plain HTTP, where anyone on the network could read it |
| `SameSite=strict` | **CSRF.** A page on another site can't make the browser send our cookie |
| `Max-Age=1800` | A cookie outliving its token. Browser and token expire together |

Why a cookie, and not the JSON body + `localStorage`? Anything in `localStorage` can
be read by any script on the page, so a single XSS bug would leak every user's token.
An `HttpOnly` cookie can't be read by any script. (Details: `CODE_WALKTHROUGH.md` §3.)

## 6. Cookie storage in the browser

1. The browser receives `Set-Cookie` on the login response and saves the cookie in
   its **cookie jar** for the host `localhost`, with an expiry 1,800 s from now.
   You can see it in DevTools → Application → Cookies → `http://localhost:8000`
   (the `HttpOnly` and `Secure` columns are ticked). `document.cookie` in the
   console does **not** show it.
2. The frontend **never touches the token**. `AuthProvider.login()` only keeps the
   `{id, email, role}` from the response body to show the right UI.
3. On every later API call, `apiClient.request()` calls
   `fetch(url, { credentials: "include" })`. Without that option the browser would
   leave cookies out of cross-origin requests (5173 → 8000 is a different
   **origin**, because the port differs).
4. The browser adds `Cookie: access_token=<JWT>` itself, if the cookie's rules
   allow it:
   - `Secure`: the API is `https`, or `http://localhost` (treated as secure);
   - `SameSite=strict`: the request comes from the **same site**. `localhost:5173`
     and `localhost:8000` are the same site (a site ignores the port), so it's sent;
   - not expired.
5. The backend must also allow credentials in CORS: `CORSMiddleware` has
   `allow_credentials=True` with an explicit `allow_origins=[FRONTEND_URL]`
   (credentials are never allowed with `"*"`). Otherwise the browser would send the
   cookie but hide the response from the frontend.
6. **Page reload:** React state is lost, but the cookie isn't. `AuthProvider` starts
   in status `checking` and calls `GET /auth/me`. 200 → logged in again; 401 → the
   login page. The app can't just "look" for the cookie, because it's `HttpOnly`.

## 7. Protected requests

Every `/users`, `/departments` and `/webhooks` route is protected by a
**router-level dependency**, so no route can forget it:

```python
router = APIRouter(prefix="/users", dependencies=[Depends(get_current_account)])
```

```mermaid
sequenceDiagram
    participant B as Browser
    participant D as dependencies.get_current_account()
    participant S as auth_service.get_account_from_token()
    participant DB as accounts table
    participant RR as require_role(...) check_role()
    participant U as route function
    B->>D: DELETE /users/5   Cookie: access_token=JWT
    D->>D: token = cookie, else "Authorization: Bearer" header
    alt no token
        D-->>B: 401 "Not authenticated"
    end
    D->>S: get_account_from_token(db, token)
    S->>S: decode_access_token(token)  (section 8)
    S->>DB: get_by_id(int(sub))
    alt token bad / expired / account gone
        S-->>B: 401 "Invalid token" / "Token has expired"
    end
    S-->>D: Account
    D-->>RR: account
    alt role not allowed
        RR-->>B: 403 "You do not have permission to perform this action"
    end
    RR->>U: run the route
    U-->>B: 204
```

The order is always **token → account → role → body fields → route**.
Authentication (401) is checked before authorization (403), and a request without a
token gets 401 even if its body is also invalid.

`get_current_account` runs only once per request even when the router dependency
*and* `check_role` both need it: FastAPI caches a dependency's result for the
whole request.

**The role comes from the database**, not from the token's `role` claim.
`get_account_from_token()` loads the `Account` row on every request, so:

- an admin who is demoted loses admin rights on their **next request**, not when the
  token expires;
- a deleted account's token stops working at once (401 `Invalid token`).

## 8. JWT validation

```python
def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        JWT_SECRET,
        algorithms=[JWT_ALGORITHM],                    # only "HS256"
        options={"require": ["sub", "exp", "iat"]},
    )
```

What PyJWT checks, in order, and what each failure becomes in
`get_account_from_token()`:

| Check | Fails when | Exception | Response |
|---|---|---|---|
| Three base64url parts, valid JSON | `not.a.jwt`, a truncated token | `DecodeError` | 401 `Invalid token` |
| `alg` in the header is in `algorithms` | `alg: none`, `RS256`, ... | `InvalidAlgorithmError` | 401 `Invalid token` |
| Signature = HMAC-SHA256(`JWT_SECRET`, header.payload) | payload edited, other secret | `InvalidSignatureError` | 401 `Invalid token` |
| Required claims present | no `exp`, `iat` or `sub` | `MissingRequiredClaimError` | 401 `Invalid token` |
| `exp` is in the future | token older than 30 min | `ExpiredSignatureError` | 401 `Token has expired` |
| `sub` is a number (`int(payload["sub"])`) | `"sub": "abc"` | `ValueError` | 401 `Invalid token` |
| Account `sub` exists | deleted after login | (None from the DB) | 401 `Invalid token` |

- **Pinned algorithm:** the server decides the algorithm, never the token. If it
  trusted the token's header, `"alg": "none"` would mean "no signature needed" and
  anyone could write their own token. (`CODE_WALKTHROUGH.md` §2.)
- **Required claims:** PyJWT only checks `exp` if it is *present*. Without
  `require`, a signed token without `exp` would be valid forever.
- `ExpiredSignatureError` is caught **first** because it is a subclass of
  `InvalidTokenError`; that's how it gets its own message.
- Bad tokens are logged as `WARNING Token rejected: invalid (InvalidSignatureError)`
  (they can mean tampering); expired ones only as `INFO` (normal). The token itself
  is never logged.
- Every 401 has the header `WWW-Authenticate: Bearer` (added by `app_error_handler`).

These were all tested through the API: see `API_TESTS.md` A12–A17.

## 9. Expired tokens

A token expires `JWT_EXPIRE_MINUTES` (30) minutes after login. There is **no
refresh token**: after 30 minutes, the user logs in again.

What happens at expiry:

1. **In a browser**, the cookie has `Max-Age=1800`, the same lifetime as the
   token. The browser deletes the cookie at the moment the token expires, so the
   next request simply has **no cookie** → `get_current_account()` → 401
   `Not authenticated`.
2. **Non-browser clients** (Postman, scripts) that keep the token send it after
   `exp` → PyJWT raises `ExpiredSignatureError` → 401 `Token has expired`. (PyJWT
   allows no leeway by default: one second late is expired.)
3. **Frontend:** every 401 goes through `apiClient.request()`, which calls the
   handler `AuthProvider` registered. If the user **was logged in**, `AuthProvider`
   clears the account, sets status `anonymous`, and `ProtectedRoute` redirects to
   `/login` with the message *"Session expired, please log in again."* A 401 from a
   wrong password, or from the first `/auth/me` check on page load, is not treated
   as an expiry.

Why only 30 minutes? JWTs are stateless: the server can't cancel one token. If one
were copied out of a browser, it would work until it expired. A short lifetime keeps
that window small. (Deleting or demoting the **account** works immediately,
section 7.)

## 10. Viewer vs editor vs admin

`Role` in `models.py` is a `StrEnum`: `admin`, `editor`, `viewer`. The database
also refuses any other value: `CHECK (role IN ('admin', 'editor', 'viewer'))`
(`ck_accounts_role`, migrations 0003 and 0006).

| How the account is made | Role |
|---|---|
| `POST /auth/register` | always `viewer` |
| `python -m scripts.create_admin --email x@y.com` | `admin` |
| `python -m scripts.create_admin --email x@y.com --role editor` | `editor` |
| Same command for an existing email | changes its role, keeps its password |

The rules live in the routers, with `require_role()`:

```python
# routers/users.py
ADMIN_ONLY      = [Depends(require_role(Role.ADMIN))]
ADMIN_OR_EDITOR = [Depends(require_role(Role.ADMIN, Role.EDITOR))]
# POST/PUT/PATCH use ADMIN_OR_EDITOR; DELETE uses ADMIN_ONLY; GETs need only a token.

# routers/webhooks.py: the whole router is admin-only
router = APIRouter(prefix="/webhooks", dependencies=[Depends(require_role(Role.ADMIN))])
```

| Route | No token | Viewer | Editor | Admin |
|---|---|---|---|---|
| `GET /`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout` | public | ✅ | ✅ | ✅ |
| `GET /auth/me` | 401 | ✅ | ✅ | ✅ |
| `GET /users`, `GET /users/{id}` | 401 | ✅ | ✅ | ✅ |
| `POST /users`, `PUT /users/{id}`, `PATCH /users/{id}` | 401 | **403** | ✅ | ✅ |
| `DELETE /users/{id}` | 401 | **403** | **403** | ✅ |
| `GET /departments`, `GET /departments/{id}` | 401 | ✅ | ✅ | ✅ |
| `POST`, `PATCH`, `DELETE /departments...` | 401 | **403** | **403** | ✅ |
| `/webhooks...` (all four routes) | 401 | **403** | **403** | ✅ |

Why these lines:

- **Viewer**: read-only. For people who need to look up users but not change them.
- **Editor**: maintains the data (create, replace, update) but can't **delete**,
  which removes data from view, and can't manage **webhooks**, which decide where
  user data is sent outside the system. Departments are structure, so admin-only too.
- **Admin**: everything. Only made from the command line, so nobody can promote
  themselves through the API.

A 403 is logged as
`WARNING Permission denied account_id=2 role=editor required=['admin']`.
The frontend hides buttons a role can't use (viewers see no Add/Edit, editors see
no Delete), but that is only for a nicer UI: **the backend is what enforces it**.
A request made by hand still gets 403 (`API_TESTS.md` V2–V5, E7, E9–E11).

## 11. Logout

`POST /auth/logout` → `logout()` answers 204 with:

```
Set-Cookie: access_token=""; expires=<now>; HttpOnly; Max-Age=0; Path=/; SameSite=strict; Secure
```

`Max-Age=0` tells the browser to delete the cookie now. Only the server can do this,
because JavaScript can't touch an `HttpOnly` cookie. The route is **public**, so
logging out works even with an expired token. The flags must match the ones used at
login, or the browser would treat it as a different cookie.

The token itself isn't cancelled (there is no server-side session). That is why the
lifetime is short.

## 12. Non-browser clients

`get_current_account()` reads the cookie first, then an
`Authorization: Bearer <token>` header (`HTTPBearer(auto_error=False)`, so a
missing header gives our own 401, not FastAPI's). Postman, curl, scripts and the
pytest suite use the header; Swagger UI (`/docs`) also has an **Authorize** button
for it. After `POST /auth/login` in Swagger the cookie works too, because Swagger
is served by the API itself (same origin).

## 13. Every rejection in one table

| Status | `detail` | Cause |
|---|---|---|
| 401 | `Invalid email or password` | login: unknown email **or** wrong password |
| 401 | `Not authenticated` | no cookie and no Bearer header (also: the browser already dropped an expired cookie) |
| 401 | `Invalid token` | malformed, bad signature, edited payload, `alg` not HS256, missing `sub`/`exp`/`iat`, non-numeric `sub`, account deleted |
| 401 | `Token has expired` | correct token, `exp` in the past |
| 403 | `You do not have permission to perform this action` | logged in, role not in `require_role(...)` |
| 409 | `This email already exists` | register with an email that has an account (any case) |
| 422 | `Validation failed` + `errors` | bad email, password < 8 or > 128 chars, missing field |
