"""add editor role to accounts

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-28 12:00:00.000000

The role column is a plain string guarded by the CHECK constraint
ck_accounts_role (migration 0003). That constraint only allowed 'admin' and
'viewer', so it is replaced with one that also allows 'editor'.

No rows are changed: existing admins and viewers keep their role. SQLite can't
alter a constraint in place, so batch mode copies the table (every row, as it
is) with the new constraint and swaps the copy in.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT_NAME = "ck_accounts_role"
OLD_RULE = "role IN ('admin', 'viewer')"
NEW_RULE = "role IN ('admin', 'editor', 'viewer')"


def _replace_role_check(rule: str) -> None:
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_constraint(CONSTRAINT_NAME, type_="check")
        batch_op.create_check_constraint(CONSTRAINT_NAME, rule)


def upgrade() -> None:
    """Allow 'editor' as a role."""
    _replace_role_check(NEW_RULE)


def downgrade() -> None:
    """Allow only 'admin' and 'viewer' again.

    Refused while any account is an editor: the old rule can't hold for that
    data, and quietly turning editors into viewers (or admins) would change
    what people may do. Change those accounts' roles first.

    The check runs BEFORE any change, like in 0005.
    """
    editors = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM accounts WHERE role = 'editor'")
    ).scalar_one()
    if editors:
        # The count only, never the emails (personal data in logs).
        raise RuntimeError(
            f"Cannot downgrade: {editors} account(s) have the editor role. "
            "Change them to admin or viewer first."
        )

    _replace_role_check(OLD_RULE)
