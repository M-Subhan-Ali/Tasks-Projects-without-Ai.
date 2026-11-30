"""app/db_errors.py: telling which unique rule failed, on SQLite and PostgreSQL.

The SQLite cases use real errors from the test database. The PostgreSQL cases
build an IntegrityError shaped like psycopg's (an `orig` with
`diag.constraint_name`), because the tests run on SQLite only.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db_errors import is_unique_violation
from app.models import Account, Department


def postgres_error(constraint_name: str) -> IntegrityError:
    orig = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint_name))
    return IntegrityError("INSERT ...", {}, orig)  # type: ignore[arg-type]


def sqlite_error(db_session: Session, *rows: object) -> IntegrityError:
    db_session.add_all(rows)
    with pytest.raises(IntegrityError) as caught:
        db_session.commit()
    db_session.rollback()
    return caught.value


# --- PostgreSQL: by constraint name ------------------------------------------------


@pytest.mark.parametrize(
    ("constraint", "columns"),
    [
        ("uq_users_email_active", "users.email"),
        ("uq_accounts_email", "accounts.email"),
        ("uq_departments_name", "departments.name"),
    ],
)
def test_postgres_violation_is_matched_by_constraint_name(constraint: str, columns: str) -> None:
    assert is_unique_violation(postgres_error(constraint), constraint, columns)


def test_postgres_other_constraint_is_not_a_match() -> None:
    error = postgres_error("fk_users_department_id")
    assert not is_unique_violation(error, "uq_users_email_active", "users.email")


# --- SQLite: by the "UNIQUE constraint failed" message ---------------------------------


def test_sqlite_violation_is_matched_by_columns(db_session: Session) -> None:
    error = sqlite_error(
        db_session,
        Account(email="same@example.com", hashed_password="x", role="viewer"),
        Account(email="same@example.com", hashed_password="x", role="viewer"),
    )

    assert is_unique_violation(error, "uq_accounts_email", "accounts.email")
    assert not is_unique_violation(error, "uq_departments_name", "departments.name")


def test_sqlite_department_name_violation(db_session: Session) -> None:
    error = sqlite_error(db_session, Department(name="Sales"), Department(name="Sales"))

    assert is_unique_violation(error, "uq_departments_name", "departments.name")


def test_sqlite_other_integrity_error_is_not_a_match(db_session: Session) -> None:
    error = sqlite_error(db_session, Account(email="x@example.com", hashed_password="x", role="superuser"))

    assert not is_unique_violation(error, "uq_accounts_email", "accounts.email")
