"""Recognise which unique rule a failed INSERT/UPDATE broke, on SQLite and PostgreSQL.

The services catch IntegrityError for one case: two requests passed the
"is this email/name free?" check at the same moment, and the database's unique
rule stopped the second one. That should be a 409, not a 500. To tell it apart
from other integrity errors, we need to know WHICH rule failed, and the two
databases report it differently:

- PostgreSQL (psycopg) names the constraint or index:
  error.orig.diag.constraint_name == "uq_users_email_active"
- SQLite only has a message naming the columns:
  "UNIQUE constraint failed: users.email"

Checking only the SQLite text (as the code did before) turned these races into
500s on PostgreSQL.
"""

from sqlalchemy.exc import IntegrityError


def is_unique_violation(error: IntegrityError, constraint: str, sqlite_columns: str) -> bool:
    """True if `error` broke the unique rule called `constraint` (PostgreSQL)
    or on `sqlite_columns`, e.g. "users.email" (SQLite)."""
    diag = getattr(error.orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name:
        return constraint_name == constraint

    return f"UNIQUE constraint failed: {sqlite_columns}" in str(error.orig)
