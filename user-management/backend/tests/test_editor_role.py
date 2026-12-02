"""The editor role: between admin and viewer.

| Permission       | Admin | Editor | Viewer |
|------------------|-------|--------|--------|
| Read users       | yes   | yes    | yes    |
| Create users     | yes   | yes    | no     |
| Update users     | yes   | yes    | no     |
| Delete users     | yes   | no     | no     |
| Manage webhooks  | yes   | no     | no     |

The matrix test at the bottom checks every cell for all three roles, so it
also proves that admin and viewer behave exactly as before.
"""

import sys
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models import Account, Role
from app.security import hash_password, verify_password
from app.services import webhook_delivery
from scripts import create_admin
from tests.conftest import RunWorker
from tests.factories import user_payload

FORBIDDEN = "You do not have permission to perform this action"
WEBHOOK_BODY = {"url": "https://receiver.test/webhooks", "events": ["user.created"]}


@pytest.fixture(autouse=True)
def no_real_webhook_http(monkeypatch: pytest.MonkeyPatch) -> list[httpx2.Request]:
    """Some tests register a webhook and then change users: answer those
    deliveries in memory (200) instead of sending them over the network."""
    sent: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    monkeypatch.setattr(
        webhook_delivery,
        "create_http_client",
        lambda: httpx2.Client(transport=httpx2.MockTransport(handle)),
    )
    return sent


# --- The required cases -------------------------------------------------------------


def test_editor_creates_user(editor_client: TestClient) -> None:
    response = editor_client.post("/users", json=user_payload())

    assert response.status_code == 201
    assert response.json()["email"] == "ali.raza@example.com"


def test_editor_changes_send_webhooks_like_admin_changes(
    editor_client: TestClient,
    admin_client: TestClient,
    no_real_webhook_http: list[httpx2.Request],
    run_worker: RunWorker,
) -> None:
    admin_client.post("/webhooks", json={**WEBHOOK_BODY, "events": ["user.created", "user.updated"]})

    user = editor_client.post("/users", json=user_payload()).json()
    editor_client.patch(f"/users/{user['id']}", json={"city": "Quetta"})
    run_worker()

    events = [request.headers["X-Webhook-Event"] for request in no_real_webhook_http]
    assert events == ["user.created", "user.updated"]


def test_editor_updates_user_with_put(editor_client: TestClient, create_user: Any) -> None:
    user = create_user()

    response = editor_client.put(f"/users/{user['id']}", json=user_payload(city="Quetta"))

    assert response.status_code == 200
    assert response.json()["city"] == "Quetta"


def test_editor_updates_user_with_patch(editor_client: TestClient, create_user: Any) -> None:
    user = create_user()

    response = editor_client.patch(f"/users/{user['id']}", json={"name": "Edited Name"})

    assert response.status_code == 200
    assert response.json()["name"] == "Edited Name"


def test_editor_delete_returns_403_and_keeps_the_user(
    editor_client: TestClient, admin_client: TestClient, create_user: Any
) -> None:
    user = create_user()

    response = editor_client.delete(f"/users/{user['id']}")

    assert response.status_code == 403
    assert response.json()["detail"] == FORBIDDEN
    assert admin_client.get(f"/users/{user['id']}").status_code == 200  # still there


def test_editor_cannot_manage_webhooks(editor_client: TestClient, admin_client: TestClient) -> None:
    hook = admin_client.post("/webhooks", json=WEBHOOK_BODY).json()

    assert editor_client.post("/webhooks", json=WEBHOOK_BODY).status_code == 403
    assert editor_client.get("/webhooks").status_code == 403
    assert editor_client.get(f"/webhooks/{hook['id']}/deliveries").status_code == 403
    assert editor_client.delete(f"/webhooks/{hook['id']}").status_code == 403
    # The admin's webhook is untouched, and the editor didn't add one.
    assert [h["id"] for h in admin_client.get("/webhooks").json()] == [hook["id"]]


def test_editor_can_read_users(editor_client: TestClient, create_user: Any) -> None:
    user = create_user()

    assert editor_client.get("/users").json()["total"] == 1
    assert editor_client.get(f"/users/{user['id']}").status_code == 200


def test_editor_changes_still_validate_and_check_duplicates(
    editor_client: TestClient, create_user: Any
) -> None:
    create_user()

    assert editor_client.post("/users", json=user_payload(name="")).status_code == 422
    assert editor_client.post("/users", json=user_payload()).status_code == 409
    assert editor_client.patch("/users/9999", json={"name": "Nobody Here"}).status_code == 404


# --- Logging in as an editor, and the role in the database ---------------------------


def test_editor_can_log_in_with_the_cookie(client: TestClient, db_session: Session) -> None:
    password = "editor password 123"
    db_session.add(Account(email="ed@example.com", hashed_password=hash_password(password), role="editor"))
    db_session.commit()
    browser = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)

    login = browser.post("/auth/login", json={"email": "ed@example.com", "password": password})

    assert login.status_code == 200 and login.json()["role"] == "editor"
    assert browser.get("/auth/me").json()["role"] == "editor"
    assert browser.post("/users", json=user_payload()).status_code == 201
    user_id = browser.get("/users").json()["items"][0]["id"]
    assert browser.delete(f"/users/{user_id}").status_code == 403


def test_registration_still_creates_viewers(client: TestClient) -> None:
    response = client.post(
        "/auth/register", json={"email": "new@example.com", "password": "long enough", "role": "editor"}
    )
    assert response.json()["role"] == "viewer"


def test_editor_demoted_to_viewer_loses_write_access(
    editor_client: TestClient, create_user: Any, db_session: Session
) -> None:
    """The role is read from the database on every request, not from the token."""
    user = create_user()
    editor = db_session.scalars(select(Account).where(Account.role == "editor")).one()
    editor.role = Role.VIEWER.value
    db_session.commit()

    assert editor_client.patch(f"/users/{user['id']}", json={"city": "Quetta"}).status_code == 403


def test_database_accepts_editor_and_still_rejects_unknown_roles(db_session: Session) -> None:
    db_session.add(Account(email="ok@example.com", hashed_password="x", role="editor"))
    db_session.commit()

    db_session.add(Account(email="bad@example.com", hashed_password="x", role="superuser"))
    with pytest.raises(IntegrityError, match="ck_accounts_role"):
        db_session.commit()


# --- Every permission, for every role ----------------------------------------------

ALLOWED = {
    # operation:        admin, editor, viewer
    "read list": (200, 200, 200),
    "read one": (200, 200, 200),
    "create": (201, 201, 403),
    "replace (PUT)": (200, 200, 403),
    "update (PATCH)": (200, 200, 403),
    "delete": (204, 403, 403),
    "create webhook": (201, 403, 403),
    "list webhooks": (200, 403, 403),
    "webhook deliveries": (200, 403, 403),
    "delete webhook": (204, 403, 403),
}
ROLES = ["admin", "editor", "viewer"]


def call(client: TestClient, operation: str, role: str, user_id: int, hook_id: int) -> int:
    requests: dict[str, tuple[str, str, Any]] = {
        "read list": ("get", "/users", None),
        "read one": ("get", f"/users/{user_id}", None),
        "create": ("post", "/users", user_payload(email=f"{role}.new@example.com")),
        "replace (PUT)": ("put", f"/users/{user_id}", user_payload()),
        "update (PATCH)": ("patch", f"/users/{user_id}", {"city": "Quetta"}),
        "delete": ("delete", f"/users/{user_id}", None),
        "create webhook": ("post", "/webhooks", WEBHOOK_BODY),
        "list webhooks": ("get", "/webhooks", None),
        "webhook deliveries": ("get", f"/webhooks/{hook_id}/deliveries", None),
        "delete webhook": ("delete", f"/webhooks/{hook_id}", None),
    }
    method, path, body = requests[operation]
    return client.request(method, path, json=body).status_code


@pytest.mark.parametrize("operation", list(ALLOWED))
@pytest.mark.parametrize("role", ROLES)
def test_permission_matrix(
    request: pytest.FixtureRequest,
    admin_client: TestClient,
    create_user: Any,
    role: str,
    operation: str,
) -> None:
    user = create_user()
    hook = admin_client.post("/webhooks", json=WEBHOOK_BODY).json()
    client: TestClient = request.getfixturevalue(f"{role}_client")

    expected = ALLOWED[operation][ROLES.index(role)]
    assert call(client, operation, role, user["id"], hook["id"]) == expected


# --- scripts/create_admin.py ----------------------------------------------------------


@pytest.fixture
def run_script(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Run create_admin.main() against the test database with the given arguments."""
    monkeypatch.setattr(create_admin, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setenv("ADMIN_PASSWORD", "script password 1")
    monkeypatch.delenv("ADMIN_ROLE", raising=False)

    def _run(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["create_admin", *args])
        create_admin.main()

    return _run


def account_role(db_session: Session, email: str) -> str:
    db_session.expire_all()
    return db_session.scalars(select(Account.role).where(Account.email == email)).one()


def test_script_still_creates_an_admin_by_default(run_script: Any, db_session: Session) -> None:
    run_script("--email", "boss@example.com")

    account = db_session.scalars(select(Account).where(Account.email == "boss@example.com")).one()
    assert account.role == "admin"
    assert verify_password(account.hashed_password, "script password 1")


def test_script_creates_an_editor(run_script: Any, db_session: Session) -> None:
    run_script("--email", "ed@example.com", "--role", "editor")

    assert account_role(db_session, "ed@example.com") == "editor"


def test_script_changes_an_existing_accounts_role(run_script: Any, db_session: Session) -> None:
    db_session.add(Account(email="v@example.com", hashed_password="keep-me", role="viewer"))
    db_session.commit()

    run_script("--email", "v@example.com", "--role", "editor")
    assert account_role(db_session, "v@example.com") == "editor"

    run_script("--email", "v@example.com")  # default: admin, as before
    assert account_role(db_session, "v@example.com") == "admin"
    hashed = db_session.scalars(select(Account.hashed_password).where(Account.email == "v@example.com")).one()
    assert hashed == "keep-me"  # the password is never touched


@pytest.mark.parametrize("args", [("--role", "viewer"), ("--role", "superuser")])
def test_script_refuses_other_roles(run_script: Any, args: tuple[str, str]) -> None:
    with pytest.raises(SystemExit):
        run_script("--email", "x@example.com", *args)


def test_script_refuses_a_bad_role_from_the_environment(
    run_script: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMIN_ROLE", "superuser")
    with pytest.raises(SystemExit):
        run_script("--email", "x@example.com")
