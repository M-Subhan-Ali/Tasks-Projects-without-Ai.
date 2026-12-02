"""Database access for users. SQLAlchemy queries live here and nowhere else."""

import logging

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import User

logger = logging.getLogger(__name__)

# Every user response shows the user's department. Without this, SQLAlchemy
# loads it lazily: one extra SELECT per user on the page (the N+1 problem, see
# RELATIONS.md). joinedload fetches it in the same query with a LEFT OUTER JOIN.
# A JOIN suits a many-to-one link: each user still comes back as one row.
WITH_DEPARTMENT = joinedload(User.department)


def search_active_users(
    db: Session,
    search: str | None,
    department_id: int | None,
    offset: int,
    limit: int,
) -> tuple[list[User], int]:
    """Return one page of matching users plus the total number of matches.

    Filtering (search text and department), counting and paging all happen in
    SQL, so only `limit` rows are ever loaded into Python. Always 2 queries,
    however many users are on the page: COUNT, then the page with departments.
    """
    filters = _active_user_filters(search, department_id)

    total = db.scalar(select(func.count()).select_from(User).where(*filters)) or 0

    page_query = (
        select(User)
        .options(WITH_DEPARTMENT)
        .where(*filters)
        .order_by(User.id)
        .offset(offset)
        .limit(limit)
    )
    users = list(db.scalars(page_query).all())

    # DEBUG only (LOG_LEVEL=DEBUG): helps check paging maths while developing.
    logger.debug(
        "Searched users search=%r department_id=%s offset=%d limit=%d -> %d of %d",
        search,
        department_id,
        offset,
        limit,
        len(users),
        total,
    )
    return users, total


def get_active_user_by_id(db: Session, user_id: int) -> User | None:
    user = db.get(User, user_id, options=[WITH_DEPARTMENT])

    if user is None or user.is_deleted:
        return None

    return user


def email_exists(db: Session, email: str, exclude_user_id: int | None = None) -> bool:
    """True if an ACTIVE user has this email. Deleted users' emails are free to reuse,
    matching the partial unique index uq_users_email_active."""
    query = select(User.id).where(
        func.lower(User.email) == email.lower(),
        User.is_deleted.is_(False),
    )

    if exclude_user_id is not None:
        query = query.where(User.id != exclude_user_id)

    return db.scalars(query).first() is not None


def add_user(db: Session, user: User) -> User:
    """INSERT now (flush), but do NOT commit: the caller adds the webhook outbox
    rows to the same transaction and then calls commit(). A duplicate email
    already fails here, with IntegrityError."""
    db.add(user)
    db.flush()
    return user


def save_user(db: Session, user: User) -> User:
    """UPDATE now (flush), but do NOT commit (see add_user)."""
    db.flush()
    # Changing department_id doesn't update an already-loaded `department`;
    # expire it so the webhook payload and the response read the new one.
    db.expire(user, ["department"])
    return user


def commit(db: Session, user: User) -> User:
    """Commit everything in the session (the user change and its outbox rows).

    On ANY error, roll back and re-raise: after a failed flush or commit the
    session is unusable until it is rolled back, and nothing may be half-saved.
    """
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(user)
    return user


def rollback(db: Session) -> None:
    db.rollback()


def _active_user_filters(
    search: str | None, department_id: int | None
) -> list[ColumnElement[bool]]:
    filters: list[ColumnElement[bool]] = [User.is_deleted.is_(False)]

    if department_id is not None:
        # A WHERE clause in SQL (uses ix_users_department_id), not a Python filter.
        filters.append(User.department_id == department_id)

    if search:
        pattern = f"%{_escape_like(search)}%"
        filters.append(
            or_(
                User.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
            )
        )

    return filters


def _escape_like(text: str) -> str:
    """Make % and _ in the search text match literally instead of as wildcards."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
