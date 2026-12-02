"""Departments: one department has many users, a user has at most one.

Covers the /departments endpoints, who may use them, the "409 if it still has
users" delete rule, and department_id on the users API.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Department, User
from tests.factories import user_payload


@pytest.fixture
def create_department(admin_client: TestClient) -> Any:
    """Create a department through the API (as an admin) and return the response JSON."""

    def _create(name: str = "Engineering") -> dict[str, Any]:
        response = admin_client.post("/departments", json={"name": name})
        assert response.status_code == 201, response.text
        return response.json()

    return _create


# --- CRUD ---------------------------------------------------------------------------


def test_create_department_returns_201(admin_client: TestClient) -> None:
    response = admin_client.post("/departments", json={"name": "  Engineering  "})

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Engineering"  # surrounding spaces are trimmed
    assert body["user_count"] == 0
    assert isinstance(body["id"], int) and body["created_at"]


def test_list_departments(admin_client: TestClient, create_department: Any) -> None:
    create_department("Engineering")
    create_department("Sales")

    response = admin_client.get("/departments")

    assert response.status_code == 200
    assert [d["name"] for d in response.json()] == ["Engineering", "Sales"]


def test_get_department_details(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    admin_client.post("/users", json=user_payload(department_id=department["id"]))

    response = admin_client.get(f"/departments/{department['id']}")

    assert response.status_code == 200
    assert response.json() == {**department, "user_count": 1}


def test_get_missing_department_returns_404(admin_client: TestClient) -> None:
    response = admin_client.get("/departments/9999")

    assert response.status_code == 404
    assert response.json()["detail"] == "Department not found"


def test_patch_renames_department(admin_client: TestClient, create_department: Any) -> None:
    department = create_department("Enginering")

    response = admin_client.patch(f"/departments/{department['id']}", json={"name": "Engineering"})

    assert response.status_code == 200
    assert response.json()["name"] == "Engineering"


def test_patch_with_nothing_changes_nothing(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()

    response = admin_client.patch(f"/departments/{department['id']}", json={})

    assert response.status_code == 200
    assert response.json() == department


def test_patch_missing_department_returns_404(admin_client: TestClient) -> None:
    assert admin_client.patch("/departments/9999", json={"name": "Nope"}).status_code == 404


def test_delete_empty_department_returns_204(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()

    assert admin_client.delete(f"/departments/{department['id']}").status_code == 204
    assert admin_client.get(f"/departments/{department['id']}").status_code == 404


def test_delete_missing_department_returns_404(admin_client: TestClient) -> None:
    assert admin_client.delete("/departments/9999").status_code == 404


# --- Validation and unique names ----------------------------------------------------


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "A"}, {"name": "x" * 101}, {"name": None}])
def test_create_rejects_invalid_names(admin_client: TestClient, body: dict[str, Any]) -> None:
    response = admin_client.post("/departments", json=body)

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "name"


def test_patch_rejects_null_name(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()

    assert admin_client.patch(f"/departments/{department['id']}", json={"name": None}).status_code == 422


def test_duplicate_name_returns_409_ignoring_case(admin_client: TestClient, create_department: Any) -> None:
    create_department("Engineering")

    response = admin_client.post("/departments", json={"name": "ENGINEERING"})

    assert response.status_code == 409
    assert response.json()["detail"] == "A department with this name already exists"


def test_rename_to_an_existing_name_returns_409(admin_client: TestClient, create_department: Any) -> None:
    create_department("Engineering")
    sales = create_department("Sales")

    response = admin_client.patch(f"/departments/{sales['id']}", json={"name": "engineering"})

    assert response.status_code == 409


def test_renaming_to_its_own_name_is_allowed(admin_client: TestClient, create_department: Any) -> None:
    department = create_department("Engineering")

    response = admin_client.patch(f"/departments/{department['id']}", json={"name": "ENGINEERING"})

    assert response.status_code == 200
    assert response.json()["name"] == "ENGINEERING"


# --- The delete rule: never orphan or delete users -------------------------------------


def test_delete_department_with_users_returns_409(
    admin_client: TestClient, create_department: Any, db_session: Session
) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()

    response = admin_client.delete(f"/departments/{department['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Cannot delete this department: 1 user(s) are still assigned to it. "
        "Move them to another department or remove their department first."
    )
    # Nothing was deleted or changed.
    assert admin_client.get(f"/departments/{department['id']}").json()["user_count"] == 1
    assert admin_client.get(f"/users/{user['id']}").json()["department"]["id"] == department["id"]


def test_delete_works_once_users_are_moved_out(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()
    admin_client.patch(f"/users/{user['id']}", json={"department_id": None})

    assert admin_client.delete(f"/departments/{department['id']}").status_code == 204
    assert admin_client.get(f"/users/{user['id']}").status_code == 200  # the user is still there


def test_soft_deleted_users_do_not_block_delete_and_are_kept(
    admin_client: TestClient, create_department: Any, db_session: Session
) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()
    admin_client.delete(f"/users/{user['id']}")  # soft delete

    assert admin_client.get(f"/departments/{department['id']}").json()["user_count"] == 0
    assert admin_client.delete(f"/departments/{department['id']}").status_code == 204

    # The deleted user's row still exists, just without the department.
    row = db_session.scalars(select(User).where(User.id == user["id"])).one()
    db_session.refresh(row)
    assert row.is_deleted is True
    assert row.department_id is None


def test_refused_delete_changes_nothing_for_deleted_users_either(
    admin_client: TestClient, create_department: Any, db_session: Session
) -> None:
    department = create_department()
    gone = admin_client.post("/users", json=user_payload(email="gone@example.com", department_id=department["id"])).json()
    admin_client.delete(f"/users/{gone['id']}")
    admin_client.post("/users", json=user_payload(department_id=department["id"]))  # active

    assert admin_client.delete(f"/departments/{department['id']}").status_code == 409

    row = db_session.scalars(select(User).where(User.id == gone["id"])).one()
    db_session.refresh(row)
    assert row.department_id == department["id"]  # rolled back, untouched


def test_user_count_ignores_deleted_users(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    for index in range(3):
        admin_client.post("/users", json=user_payload(email=f"u{index}@example.com", department_id=department["id"]))
    first = admin_client.get("/users").json()["items"][0]
    admin_client.delete(f"/users/{first['id']}")

    [listed] = admin_client.get("/departments").json()
    assert listed["user_count"] == 2


def test_every_user_count_ignores_deleted_users(admin_client: TestClient, create_department: Any) -> None:
    """The list, the details and a PATCH response all count active users only,
    and deleting the LAST active user brings the count down to 0."""
    department = create_department()
    ids = [
        admin_client.post("/users", json=user_payload(email=f"c{index}@example.com", department_id=department["id"])).json()["id"]
        for index in range(2)
    ]
    for user_id in ids:
        assert admin_client.delete(f"/users/{user_id}").status_code == 204

    url = f"/departments/{department['id']}"
    assert admin_client.get(url).json()["user_count"] == 0
    assert admin_client.patch(url, json={"name": "Renamed"}).json()["user_count"] == 0
    [listed] = admin_client.get("/departments").json()
    assert listed["user_count"] == 0


# --- Permissions ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "editor", "viewer"])
def test_every_role_can_read_departments(
    request: pytest.FixtureRequest, create_department: Any, role: str
) -> None:
    department = create_department()
    client: TestClient = request.getfixturevalue(f"{role}_client")

    assert client.get("/departments").status_code == 200
    assert client.get(f"/departments/{department['id']}").status_code == 200


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_only_admins_can_change_departments(
    request: pytest.FixtureRequest, admin_client: TestClient, create_department: Any, role: str
) -> None:
    department = create_department()
    client: TestClient = request.getfixturevalue(f"{role}_client")

    assert client.post("/departments", json={"name": "Sales"}).status_code == 403
    assert client.patch(f"/departments/{department['id']}", json={"name": "Renamed"}).status_code == 403
    assert client.delete(f"/departments/{department['id']}").status_code == 403
    # Nothing changed.
    assert [d["name"] for d in admin_client.get("/departments").json()] == ["Engineering"]


def test_departments_need_a_login(client: TestClient) -> None:
    assert client.get("/departments").status_code == 401
    assert client.post("/departments", json={"name": "Sales"}).status_code == 401


# --- department_id on the users API -------------------------------------------------------


def test_user_without_department_shows_null(admin_client: TestClient) -> None:
    response = admin_client.post("/users", json=user_payload())

    assert response.status_code == 201
    assert response.json()["department"] is None


def test_create_user_with_department(admin_client: TestClient, create_department: Any) -> None:
    department = create_department("Engineering")

    response = admin_client.post("/users", json=user_payload(department_id=department["id"]))

    assert response.status_code == 201
    assert response.json()["department"] == {"id": department["id"], "name": "Engineering"}


def test_department_shows_in_get_and_list(admin_client: TestClient, create_department: Any) -> None:
    department = create_department("Engineering")
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()
    expected = {"id": department["id"], "name": "Engineering"}

    assert admin_client.get(f"/users/{user['id']}").json()["department"] == expected
    assert admin_client.get("/users").json()["items"][0]["department"] == expected


def test_renamed_department_shows_in_users(admin_client: TestClient, create_department: Any) -> None:
    department = create_department("Enginering")
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()

    admin_client.patch(f"/departments/{department['id']}", json={"name": "Engineering"})

    assert admin_client.get(f"/users/{user['id']}").json()["department"]["name"] == "Engineering"


def test_patch_moves_user_to_another_department(admin_client: TestClient, create_department: Any) -> None:
    engineering = create_department("Engineering")
    sales = create_department("Sales")
    user = admin_client.post("/users", json=user_payload(department_id=engineering["id"])).json()

    response = admin_client.patch(f"/users/{user['id']}", json={"department_id": sales["id"]})

    assert response.status_code == 200
    assert response.json()["department"] == {"id": sales["id"], "name": "Sales"}


def test_patch_null_removes_the_department(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()

    response = admin_client.patch(f"/users/{user['id']}", json={"department_id": None})

    assert response.status_code == 200
    assert response.json()["department"] is None


def test_patch_without_department_id_keeps_it(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload(department_id=department["id"])).json()

    response = admin_client.patch(f"/users/{user['id']}", json={"city": "Quetta"})

    assert response.json()["department"]["id"] == department["id"]


def test_put_sets_the_department(admin_client: TestClient, create_department: Any) -> None:
    department = create_department()
    user = admin_client.post("/users", json=user_payload()).json()

    response = admin_client.put(f"/users/{user['id']}", json=user_payload(department_id=department["id"]))

    assert response.status_code == 200
    assert response.json()["department"]["id"] == department["id"]


def test_editor_can_set_a_users_department(
    editor_client: TestClient, create_department: Any
) -> None:
    department = create_department()

    response = editor_client.post("/users", json=user_payload(department_id=department["id"]))

    assert response.status_code == 201
    assert response.json()["department"]["id"] == department["id"]


@pytest.mark.parametrize("method", ["post", "put", "patch"])
def test_unknown_department_id_returns_422(admin_client: TestClient, create_user: Any, method: str) -> None:
    user = create_user(email="existing@example.com")
    path = "/users" if method == "post" else f"/users/{user['id']}"
    body = {"department_id": 9999} if method == "patch" else user_payload(department_id=9999)

    response = admin_client.request(method, path, json=body)

    assert response.status_code == 422
    assert response.json() == {
        "detail": "Validation failed",
        "errors": [{"field": "department_id", "message": "Department 9999 does not exist"}],
    }


@pytest.mark.parametrize("bad_id", [0, -1, "abc"])
def test_malformed_department_id_returns_422(admin_client: TestClient, bad_id: Any) -> None:
    response = admin_client.post("/users", json=user_payload(department_id=bad_id))

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "department_id"


def test_refused_user_change_saves_nothing(admin_client: TestClient, db_session: Session) -> None:
    admin_client.post("/users", json=user_payload(department_id=9999))

    assert db_session.scalars(select(User)).all() == []
    assert db_session.scalars(select(Department)).all() == []
