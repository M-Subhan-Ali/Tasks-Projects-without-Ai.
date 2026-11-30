"""Database access for departments. SQLAlchemy queries live here and nowhere else."""

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Department, User

# Only active users count: soft-deleted users are hidden everywhere else too.
_active_user_in_department = and_(
    User.department_id == Department.id, User.is_deleted.is_(False)
)


def list_with_user_counts(db: Session) -> list[tuple[Department, int]]:
    """Every department with its number of active users, in one query."""
    query = (
        select(Department, func.count(User.id))
        .outerjoin(User, _active_user_in_department)
        .group_by(Department.id)
        .order_by(Department.id)
    )
    return [(department, count) for department, count in db.execute(query).all()]


def get(db: Session, department_id: int) -> Department | None:
    return db.get(Department, department_id)


def count_active_users(db: Session, department_id: int) -> int:
    query = select(func.count(User.id)).where(
        User.department_id == department_id, User.is_deleted.is_(False)
    )
    return db.scalar(query) or 0


def name_exists(db: Session, name: str, exclude_id: int | None = None) -> bool:
    """Case-insensitive: "Engineering" and "engineering" count as the same name."""
    query = select(Department.id).where(func.lower(Department.name) == name.lower())
    if exclude_id is not None:
        query = query.where(Department.id != exclude_id)
    return db.scalars(query).first() is not None


def add(db: Session, department: Department) -> Department:
    db.add(department)
    return _commit_and_refresh(db, department)


def save(db: Session, department: Department) -> Department:
    return _commit_and_refresh(db, department)


def delete_unless_in_use(db: Session, department: Department) -> int:
    """Delete the department if no ACTIVE user is in it; return how many are.

    0 means it was deleted. Users are never deleted with it:
    - soft-deleted users still pointing at it are detached (department_id = NULL);
    - active users are counted AFTER that write, in the same transaction. SQLite
      lets only one transaction write at a time, so no user can be assigned
      between this count and the delete.
    """
    db.execute(
        update(User)
        .where(User.department_id == department.id, User.is_deleted.is_(True))
        .values(department_id=None)
    )
    active = count_active_users(db, department.id)
    if active:
        db.rollback()  # undo the detaching too: nothing changes
        return active

    db.delete(department)
    db.commit()
    return 0


def _commit_and_refresh(db: Session, department: Department) -> Department:
    try:
        db.commit()
    except IntegrityError:
        # The session is unusable after a failed commit until it is rolled back.
        db.rollback()
        raise

    db.refresh(department)
    return department
