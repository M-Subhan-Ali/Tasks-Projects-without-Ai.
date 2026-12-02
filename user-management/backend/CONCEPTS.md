# Security concepts, with examples from our app

## SSRF (Server-Side Request Forgery)

The attacker can't reach our internal network, but our **server** can. So they ask the server to make the request for them.
In our app, the risk is the webhook URL. An admin registers `http://169.254.169.254/latest/meta-data/` or `http://db:5432`, and every user change makes the API POST to that internal address.
We block it in three places:
- `schemas.py` rejects IP literals and `localhost`.
- `webhook_service.py` resolves the hostname at registration.
- `safe_http.py` checks the IP again on **every** connection and connects to that exact IP, which defeats DNS rebinding. It also never follows redirects.

`0.0.0.0` (it reaches this machine) and `100.64.0.0/10` (carrier-grade NAT) are blocked by name in `url_safety.check_ip`.

## XSS (Cross-Site Scripting)

The attacker gets **their JavaScript to run in another user's browser** on our site. Usually they do it by saving text like `<script>…</script>` that the page later shows as HTML.
In our app, that would be a user named `<img src=x onerror=alert(1)>`. React escapes everything it renders with `{user.name}`, so that name shows as text, and we never use `dangerouslySetInnerHTML`.
Even if a script did run, our login token is in an **HttpOnly** cookie (`routers/auth.py`), so `document.cookie` can't read or steal it.

## SSRF vs XSS

| | SSRF | XSS |
|---|---|---|
| Who is tricked | our **server** | another user's **browser** |
| What runs | an HTTP request the server makes | JavaScript the attacker wrote |
| Target | internal systems (DB, cloud metadata, admin panels) | the victim's session, data and actions on our site |
| Entry point in our app | webhook URL (`POST /webhooks`) | any text a user can save (name, city, company) that is later displayed |
| Our defence | IP checks at registration + on every connection, no redirects (`url_safety.py`, `safe_http.py`) | React escaping, no `dangerouslySetInnerHTML`, HttpOnly cookie |
| Where it's fixed | backend | mostly frontend (plus the cookie flag from the backend) |

## CSRF (Cross-Site Request Forgery) and SameSite

The browser **adds cookies automatically**. A page on `evil.com` could submit a form to `http://localhost:8000/users/5` with `DELETE`, and the victim's login cookie would ride along with it.
We set the cookie with `samesite="strict"` (`routers/auth.py`), so the browser **never** sends it on a request that another site started. The forged request arrives without a token and gets 401.
CORS adds a second barrier: `allow_origins=[FRONTEND_URL]` only, so another site's JavaScript can't read our responses, and it can't send a `DELETE` or a JSON `POST` with credentials without a preflight, which fails.

## Replay attacks (the webhook timestamp)

An attacker who **captured one real webhook request** sends it again later. The signature is still valid, because it is the same bytes.
We sign `"<X-Webhook-Timestamp>.<body>"`, not only the body (`webhook_delivery.sign`). The receiver (`scripts/webhook_receiver.py`) refuses a timestamp more than **300 seconds** away from its clock.
An old capture is therefore too old. Changing the timestamp breaks the HMAC, because the attacker doesn't know the secret.
Within those 5 minutes, the receiver also remembers each `event_id` and ignores a repeat. The worker's retries and a manual resend keep the same `event_id` for exactly this reason.

## Timing attacks (`burn_password_check_time`, `compare_digest`)

The attacker learns secrets **from how long the server takes to answer**, not from what it says.
- **Login:** checking an Argon2 hash takes about 70 ms. Without care, "unknown email" would answer in about 1 ms and "wrong password" in about 70 ms, which tells the attacker which emails have accounts. `security.burn_password_check_time()` runs a full Argon2 check against a dummy hash for unknown emails, so both cases take the same time and return the same message.
- **Signatures:** `a == b` stops at the first different character, so a guess with more correct leading characters takes slightly longer, and a signature could be found one character at a time. `hmac.compare_digest()` (in the receiver) always compares every byte.
