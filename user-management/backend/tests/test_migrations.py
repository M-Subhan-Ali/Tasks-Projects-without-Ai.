"""Migrations 0005 (unique email for active users only), 0006 (editor role),
0007 (departments) and 0008 (webhook outbox), run on a real SQLite file.

The other tests build the schema straight from the models. These run the
actual Alembic scripts against a temporary database file that already holds
users, to prove that the upgrade keeps every row as it was and that the
constraint really changes. The real users.db is never touched.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[1]
COLUMNS = "id, name, email, phone, city, company_name, is_deleted, deleted_at"

# One active user and one soft-deleted user, as they would exist before 0005.
EXISTING_USERS = [
    (1, "Ali Raza", "ali@example.com", "0321-1234567", "Lahore", "Cloud Pacer", 0, None),
    (2, "Sara Khan", "sara@example.com", "0300-7654321", None, "Tech Life", 1, "2026-11-20 10:00:00"),
]


@pytest.fixture
def db_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "migration_test.db"
    # alembic/env.py reads DATABASE_URL; load_dotenv does not override it.
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path.as_posix()}")
    return path


@pytest.fixture
def alembic_config(db_file: Path) -> Config:
    # Built in code, without alembic.ini, so env.py skips fileConfig(): that
    # would reconfigure logging for the whole test run and break test_logging.
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


@pytest.fixture
def connect(db_file: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(db_file)
    yield connection
    connection.close()


def insert_user(connection: sqlite3.Connection, email: str, is_deleted: int) -> None:
    try:
        connection.execute(
            "INSERT INTO users (name, email, phone, company_name, is_deleted) VALUES (?, ?, ?, ?, ?)",
            ("New User", email, "0321-1234567", "Co", is_deleted),
        )
        connection.commit()
    except sqlite3.IntegrityError:
        # Close the failed transaction, or its lock would block Alembic's next step.
        connection.rollback()
        raise


def all_users(connection: sqlite3.Connection) -> list[tuple]:
    return connection.execute(f"SELECT {COLUMNS} FROM users ORDER BY id").fetchall()


def revision(connection: sqlite3.Connection) -> str:
    return connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def index_sql(connection: sqlite3.Connection) -> str | None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'uq_users_email_active'"
    ).fetchone()
    return row[0] if row else None


def test_upgrade_keeps_existing_rows_and_allows_reuse(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0004")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()
    # Before 0005, the deleted user's email is still reserved.
    with pytest.raises(sqlite3.IntegrityError):
        insert_user(connect, "sara@example.com", is_deleted=0)

    command.upgrade(alembic_config, "0005")

    assert revision(connect) == "0005"
    # Every row is still there, unchanged.
    assert all_users(connect) == EXISTING_USERS
    # The new rule is a PARTIAL unique index.
    sql = index_sql(connect)
    assert sql is not None and "UNIQUE" in sql.upper() and "is_deleted = 0" in sql
    # The deleted user's email can be reused...
    insert_user(connect, "sara@example.com", is_deleted=0)
    # ...but an active user's email still can't.
    with pytest.raises(sqlite3.IntegrityError, match="users.email"):
        insert_user(connect, "ali@example.com", is_deleted=0)


def test_downgrade_restores_unique_email_for_every_row(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0005")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()

    command.downgrade(alembic_config, "0004")

    assert revision(connect) == "0004"
    assert all_users(connect) == EXISTING_USERS
    assert index_sql(connect) is None
    # Back to the old rule: the deleted user's email is reserved again.
    with pytest.raises(sqlite3.IntegrityError):
        insert_user(connect, "sara@example.com", is_deleted=0)


def test_downgrade_is_refused_when_an_email_was_reused(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0005")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()
    insert_user(connect, "sara@example.com", is_deleted=0)  # reuse the deleted user's email
    before = all_users(connect)

    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(alembic_config, "0004")

    # Nothing changed: same revision, same rows, partial index still in place.
    assert revision(connect) == "0005"
    assert all_users(connect) == before
    assert index_sql(connect) is not None


# --- 0006: editor role ----------------------------------------------------------------

ACCOUNT_COLUMNS = "id, email, hashed_password, role, created_at"
# An admin and a viewer, as they would exist before 0006.
EXISTING_ACCOUNTS = [
    (1, "admin@example.com", "$argon2id$admin-hash", "admin", "2026-11-20 10:00:00"),
    (2, "viewer@example.com", "$argon2id$viewer-hash", "viewer", "2026-11-21 10:00:00"),
]


def all_accounts(connection: sqlite3.Connection) -> list[tuple]:
    return connection.execute(f"SELECT {ACCOUNT_COLUMNS} FROM accounts ORDER BY id").fetchall()


def insert_account(connection: sqlite3.Connection, email: str, role: str) -> None:
    try:
        connection.execute(
            "INSERT INTO accounts (email, hashed_password, role) VALUES (?, ?, ?)", (email, "x", role)
        )
        connection.commit()
    except sqlite3.IntegrityError:
        connection.rollback()  # release the lock before Alembic's next step
        raise


def add_existing_accounts(alembic_config: Config, connect: sqlite3.Connection) -> None:
    command.upgrade(alembic_config, "0005")
    connect.executemany(
        f"INSERT INTO accounts ({ACCOUNT_COLUMNS}) VALUES (?, ?, ?, ?, ?)", EXISTING_ACCOUNTS
    )
    connect.commit()


def test_0006_keeps_existing_accounts_and_allows_editor(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    add_existing_accounts(alembic_config, connect)
    # Before 0006, the database refuses an editor.
    with pytest.raises(sqlite3.IntegrityError, match="ck_accounts_role"):
        insert_account(connect, "early.editor@example.com", "editor")

    command.upgrade(alembic_config, "0006")

    assert revision(connect) == "0006"
    # Existing admins and viewers are unchanged (role, hash, created_at, id).
    assert all_accounts(connect) == EXISTING_ACCOUNTS
    insert_account(connect, "editor@example.com", "editor")
    # The role rule still exists, and so does the unique email.
    with pytest.raises(sqlite3.IntegrityError, match="ck_accounts_role"):
        insert_account(connect, "bad@example.com", "superuser")
    with pytest.raises(sqlite3.IntegrityError, match="accounts.email"):
        insert_account(connect, "admin@example.com", "viewer")


def test_0006_downgrade_restores_the_old_roles(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    add_existing_accounts(alembic_config, connect)
    command.upgrade(alembic_config, "0006")

    command.downgrade(alembic_config, "0005")

    assert revision(connect) == "0005"
    assert all_accounts(connect) == EXISTING_ACCOUNTS
    with pytest.raises(sqlite3.IntegrityError, match="ck_accounts_role"):
        insert_account(connect, "editor@example.com", "editor")


def test_0006_downgrade_is_refused_while_editors_exist(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    add_existing_accounts(alembic_config, connect)
    command.upgrade(alembic_config, "0006")
    insert_account(connect, "editor@example.com", "editor")
    before = all_accounts(connect)

    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(alembic_config, "0005")

    # Nothing changed: same revision, same accounts, editors still allowed.
    assert revision(connect) == "0006"
    assert all_accounts(connect) == before
    insert_account(connect, "second.editor@example.com", "editor")


# --- 0007: departments -----------------------------------------------------------------


def user_columns(connection: sqlite3.Connection) -> list[str]:
    return [row[1] for row in connection.execute("PRAGMA table_info(users)")]


def test_0007_keeps_existing_users_with_no_department(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0006")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()

    command.upgrade(alembic_config, "0007")

    assert revision(connect) == "0007"
    # Every user is still there, unchanged, with no department.
    assert all_users(connect) == EXISTING_USERS
    assert connect.execute("SELECT department_id FROM users").fetchall() == [(None,), (None,)]
    # The foreign key exists and points at departments.id.
    [foreign_key] = connect.execute("PRAGMA foreign_key_list(users)").fetchall()
    assert (foreign_key[2], foreign_key[3], foreign_key[4]) == ("departments", "department_id", "id")
    # The partial unique email index from 0005 survived the table copy.
    sql = index_sql(connect)
    assert sql is not None and "is_deleted = 0" in sql
    # Department names are unique.
    connect.execute("INSERT INTO departments (name) VALUES ('Engineering')")
    with pytest.raises(sqlite3.IntegrityError, match="departments.name"):
        connect.execute("INSERT INTO departments (name) VALUES ('Engineering')")
    connect.rollback()


def test_0007_downgrade_removes_departments(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0006")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()
    command.upgrade(alembic_config, "head")

    command.downgrade(alembic_config, "0006")

    assert revision(connect) == "0006"
    assert all_users(connect) == EXISTING_USERS
    assert "department_id" not in user_columns(connect)
    tables = [row[0] for row in connect.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    assert "departments" not in tables


def test_0007_downgrade_is_refused_while_departments_exist(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "head")
    connect.execute("INSERT INTO departments (name) VALUES ('Engineering')")
    connect.commit()

    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(alembic_config, "0006")

    assert revision(connect) == "0007"
    assert "department_id" in user_columns(connect)
    assert connect.execute("SELECT name FROM departments").fetchall() == [("Engineering",)]


# --- 0008: webhook_outbox --------------------------------------------------------------


def insert_outbox_row(connection: sqlite3.Connection, status: str) -> None:
    connection.execute(
        "INSERT INTO webhook_subscriptions (id, url, events, secret) "
        "VALUES (1, 'https://receiver.test/hook', '[\"user.created\"]', 'whsec_x')"
    )
    connection.execute(
        "INSERT INTO webhook_outbox (subscription_id, event_id, event, payload, status, next_attempt_at) "
        "VALUES (1, 'evt-1', 'user.created', '{}', ?, '2026-12-02 12:00:00')",
        (status,),
    )
    connection.commit()


def test_0008_adds_the_outbox_and_keeps_existing_users(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "0006")
    connect.executemany(f"INSERT INTO users ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXISTING_USERS)
    connect.commit()

    command.upgrade(alembic_config, "head")

    assert revision(connect) == "0008"
    assert all_users(connect) == EXISTING_USERS
    insert_outbox_row(connect, "pending")
    [(status, attempts)] = connect.execute("SELECT status, attempts FROM webhook_outbox").fetchall()
    assert (status, attempts) == ("pending", 0)  # the server defaults
    # The CHECK constraint refuses an unknown status.
    with pytest.raises(sqlite3.IntegrityError, match="ck_webhook_outbox_status"):
        connect.execute("UPDATE webhook_outbox SET status = 'lost'")
    connect.rollback()


def test_0008_downgrade_is_refused_while_events_are_pending(
    alembic_config: Config, connect: sqlite3.Connection
) -> None:
    command.upgrade(alembic_config, "head")
    insert_outbox_row(connect, "pending")

    with pytest.raises(RuntimeError, match="still pending"):
        command.downgrade(alembic_config, "0007")
    assert revision(connect) == "0008"

    connect.execute("UPDATE webhook_outbox SET status = 'sent'")
    connect.commit()
    command.downgrade(alembic_config, "0007")
    assert revision(connect) == "0007"
    tables = {row[0] for row in connect.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "webhook_outbox" not in tables
