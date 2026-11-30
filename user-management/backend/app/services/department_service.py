"""Business rules for departments (no HTTP, no FastAPI).

- Names are unique, ignoring case ("Engineering" = "engineering") → 409.
- A department with active users can't be deleted → 409. Its users are never
  deleted or changed by deleting a department.
"""

import logging
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db_errors import is_unique_violation
from app.exceptions import DepartmentHasUsers, DepartmentNameExists, DepartmentNotFound
from app.models import Department
from app.repositories import department_repository
from app.schemas import DepartmentCreate, DepartmentUpdate

# Log IDs only, like the other services.
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DepartmentWithCount:
    department: Department
    user_count: int  # active users


def list_departments(db: Session) -> list[DepartmentWithCount]:
    return [
        DepartmentWithCount(department, count)
        for department, count in department_repository.list_with_user_counts(db)
    ]


def get_department(db: Session, department_id: int) -> Department:
    department = department_repository.get(db, department_id)
    if department is None:
        raise DepartmentNotFound(department_id)
    return department


def get_department_with_count(db: Session, department_id: int) -> DepartmentWithCount:
    department = get_department(db, department_id)
    return DepartmentWithCount(department, department_repository.count_active_users(db, department_id))


def create_department(db: Session, data: DepartmentCreate) -> DepartmentWithCount:
    _ensure_name_available(db, data.name)

    try:
        department = department_repository.add(db, Department(name=data.name))
    except IntegrityError as error:
        _raise_if_duplicate_name(error, data.name)
        raise

    logger.info("Department created department_id=%s", department.id)
    return DepartmentWithCount(department, 0)


def update_department(db: Session, department_id: int, data: DepartmentUpdate) -> DepartmentWithCount:
    """PATCH: change only the fields the client sent."""
    department = get_department(db, department_id)
    changes = data.model_dump(exclude_unset=True)

    if "name" in changes:
        _ensure_name_available(db, changes["name"], exclude_id=department_id)
        department.name = changes["name"]

    try:
        department = department_repository.save(db, department)
    except IntegrityError as error:
        _raise_if_duplicate_name(error, department.name)
        raise

    logger.info("Department updated department_id=%s fields=%s", department_id, sorted(changes))
    return DepartmentWithCount(department, department_repository.count_active_users(db, department_id))


def delete_department(db: Session, department_id: int) -> None:
    department = get_department(db, department_id)

    remaining = department_repository.delete_unless_in_use(db, department)
    if remaining:
        logger.info(
            "Department delete refused department_id=%s active_users=%d", department_id, remaining
        )
        raise DepartmentHasUsers(remaining)

    logger.info("Department deleted department_id=%s", department_id)


def _ensure_name_available(db: Session, name: str, exclude_id: int | None = None) -> None:
    if department_repository.name_exists(db, name, exclude_id):
        raise DepartmentNameExists(name)


def _raise_if_duplicate_name(error: IntegrityError, name: str) -> None:
    """Two requests passed the name check at once: the UNIQUE constraint caught it."""
    if is_unique_violation(error, "uq_departments_name", "departments.name"):
        logger.warning("Duplicate department name caught by the database (race)")
        raise DepartmentNameExists(name) from error
