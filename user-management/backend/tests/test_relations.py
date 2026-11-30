"""Queries and joins: filtering users by department in SQL, counting users per
department with one GROUP BY, and no N+1 queries on the users list.

The query-count tests listen to every SQL statement the test engine runs (the
same thing echo=True prints) and check that the number does NOT grow with the
number of users or departments. See RELATIONS.md for the before/after numbers.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from app.models import Department, User


class QueryCounter:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def __call__(self, conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        self.statements.append(statement)

    def count_for(self, make_request: Any) -> int:
        """Run one request and return how many SQL statements it executed."""
        self.statements.clear()
        response = make_request()
        assert response.status_code == 200, response.text
        return len(self.statements)


@pytest.fixture
def queries(engine: Engine) -> Iterator[QueryCounter]:
    counter = QueryCounter()
    event.listen(engine, "before_cursor_execute", counter)
    yield counter
    event.remove(engine, "before_cursor_execute", counter)


def add_departments_and_users(db: Session, how_many: int, start: int = 0) -> list[Department]:
    """Each user in its own department: the worst case for N+1."""
    departments = [Department(name=f"Department {n}") for n in range(start, start + how_many)]
    db.add_all(departments)
    db.flush()
    db.add_all(
        User(
            name="Test User",
            email=f"user{n}@example.com",
            phone="0321-1234567",
            company_name="Co",
            department_id=department.id,
        )
        for n, department in zip(range(start, start + how_many), departments)
    )
    db.commit()
    return departments


# --- 1. Filter users by department -------------------------------------------------------


def test_filter_by_department_returns_only_its_users(admin_client: TestClient, db_session: Session) -> None:
    engineering, sales = add_departments_and_users(db_session, 2)
    db_session.add(User(name="Also Sales", email="sales2@example.com", phone="0321-1234567",
                        company_name="Co", department_id=sales.id))
    db_session.add(User(name="No Department", email="none@example.com", phone="0321-1234567", company_name="Co"))
    db_session.commit()

    body = admin_client.get(f"/users?department_id={sales.id}").json()

    assert body["total"] == 2
    assert {user["department"]["id"] for user in body["items"]} == {sales.id}


def test_filter_combines_with_search_and_paging(admin_client: TestClient, db_session: Session) -> None:
    [department] = add_departments_and_users(db_session, 1)
    for n in range(4):
        db_session.add(User(name=f"Sara {n}", email=f"sara{n}@example.com", phone="0321-1234567",
                            company_name="Co", department_id=department.id))
    db_session.add(User(name="Sara Elsewhere", email="sara.x@example.com", phone="0321-1234567", company_name="Co"))
    db_session.commit()

    body = admin_client.get(f"/users?department_id={department.id}&search=sara&page=2&limit=3").json()

    assert body["total"] == 4  # the 4 Saras in this department, not Sara Elsewhere
    assert len(body["items"]) == 1  # page 2 of 3-per-page


def test_filter_skips_deleted_users(admin_client: TestClient, db_session: Session) -> None:
    [department] = add_departments_and_users(db_session, 1)
    user = admin_client.get("/users").json()["items"][0]
    admin_client.delete(f"/users/{user['id']}")

    assert admin_client.get(f"/users?department_id={department.id}").json()["total"] == 0


def test_filter_by_unknown_department_returns_an_empty_page(admin_client: TestClient, db_session: Session) -> None:
    add_departments_and_users(db_session, 1)

    response = admin_client.get("/users?department_id=9999")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "page": 1, "limit": 10}


@pytest.mark.parametrize("bad", ["0", "-1", "abc"])
def test_filter_rejects_malformed_department_id(admin_client: TestClient, bad: str) -> None:
    response = admin_client.get(f"/users?department_id={bad}")

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "department_id"


def test_without_the_filter_every_user_is_listed(admin_client: TestClient, db_session: Session) -> None:
    add_departments_and_users(db_session, 3)

    assert admin_client.get("/users").json()["total"] == 3


def test_filter_runs_in_sql(admin_client: TestClient, db_session: Session, queries: QueryCounter) -> None:
    [department] = add_departments_and_users(db_session, 1)

    queries.count_for(lambda: admin_client.get(f"/users?department_id={department.id}"))

    # Both the COUNT and the page query filter in their WHERE clause.
    filtered = [sql for sql in queries.statements if "users.department_id = ?" in sql]
    assert len(filtered) == 2


# --- 2. Department user count: one GROUP BY query ----------------------------------------------


def test_department_list_is_one_query_however_many_departments(
    admin_client: TestClient, db_session: Session, queries: QueryCounter
) -> None:
    add_departments_and_users(db_session, 1)
    with_one = queries.count_for(lambda: admin_client.get("/departments"))

    add_departments_and_users(db_session, 20, start=1)
    with_twenty_one = queries.count_for(lambda: admin_client.get("/departments"))

    assert with_one == with_twenty_one == 2  # 1 for the login + 1 for the list
    assert sum("GROUP BY" in sql for sql in queries.statements) == 1


def test_department_user_counts_are_correct(admin_client: TestClient, db_session: Session) -> None:
    first, second = add_departments_and_users(db_session, 2)  # one user each
    empty = Department(name="Empty")
    db_session.add(empty)
    db_session.add(User(name="Second Too", email="x@example.com", phone="0321-1234567",
                        company_name="Co", department_id=second.id))
    db_session.add(User(name="Deleted", email="d@example.com", phone="0321-1234567",
                        company_name="Co", department_id=second.id, is_deleted=True))
    db_session.commit()

    counts = {d["id"]: d["user_count"] for d in admin_client.get("/departments").json()}

    # The empty department is listed with 0 (LEFT OUTER JOIN); the deleted user is not counted.
    assert counts == {first.id: 1, second.id: 2, empty.id: 0}


# --- 3. No N+1 on the users list -------------------------------------------------------------


def test_users_list_uses_a_fixed_number_of_queries(
    admin_client: TestClient, db_session: Session, queries: QueryCounter
) -> None:
    add_departments_and_users(db_session, 1)
    with_one_user = queries.count_for(lambda: admin_client.get("/users?limit=50"))

    add_departments_and_users(db_session, 29, start=1)
    with_thirty_users = queries.count_for(lambda: admin_client.get("/users?limit=50"))

    # 1 login + 1 COUNT + 1 page (users LEFT OUTER JOIN departments).
    # With the N+1 problem it would be 3 + 30 = 33.
    assert with_one_user == with_thirty_users == 3
    assert not any(sql.lstrip().startswith("SELECT departments.") for sql in queries.statements)


def test_users_list_still_shows_every_department(admin_client: TestClient, db_session: Session) -> None:
    departments = add_departments_and_users(db_session, 5)

    items = admin_client.get("/users").json()["items"]

    assert [item["department"] for item in items] == [{"id": d.id, "name": d.name} for d in departments]


def test_single_user_is_one_query_with_its_department(
    admin_client: TestClient, db_session: Session, queries: QueryCounter
) -> None:
    add_departments_and_users(db_session, 1)
    user_id = admin_client.get("/users").json()["items"][0]["id"]

    assert queries.count_for(lambda: admin_client.get(f"/users/{user_id}")) == 2  # login + user JOIN department
