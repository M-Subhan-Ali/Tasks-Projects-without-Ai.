"""create departments and users.department_id

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30 12:00:00.000000

One department has many users; a user belongs to at most one department.

- New table `departments` (id, name unique, created_at).
- New column `users.department_id`, a foreign key to departments.id. It is
  NULLABLE, so every existing user stays valid with no department (NULL).

No existing row is changed. SQLite can't add a foreign key to an existing
table in place, so batch mode copies `users` (every row, as it is) with the
new column and constraint, and swaps the copy in. The partial unique index on
email (0005) is part of the table definition and is copied with it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('departments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name', name='uq_departments_name')
    )

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('department_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_users_department_id', ['department_id'], unique=False)
        batch_op.create_foreign_key('fk_users_department_id', 'departments', ['department_id'], ['id'])


def downgrade() -> None:
    """Downgrade schema: remove users.department_id and the departments table.

    Refused while any department exists: dropping the table would lose those
    departments and every user's link to them. Delete the departments first
    (the API refuses while active users are still in one). The check runs
    BEFORE any change, like in 0005 and 0006.
    """
    departments = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM departments")).scalar_one()
    if departments:
        raise RuntimeError(
            f"Cannot downgrade: {departments} department(s) exist. "
            "Delete them first so no department data is lost."
        )

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint('fk_users_department_id', type_='foreignkey')
        batch_op.drop_index('ix_users_department_id')
        batch_op.drop_column('department_id')

    op.drop_table('departments')
