"""HTTP layer for /departments: receive the request, call the service, return a response.

Access:
- every route needs a valid token (router-level dependency): every role can read;
- create, update and delete need the admin role (editors and viewers get 403).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_account, require_role
from app.models import Role
from app.schemas import DepartmentCreate, DepartmentResponse, DepartmentUpdate
from app.services import department_service
from app.services.department_service import DepartmentWithCount

router = APIRouter(
    prefix="/departments",
    tags=["Departments"],
    dependencies=[Depends(get_current_account)],
)

DbSession = Annotated[Session, Depends(get_db)]
ADMIN_ONLY = [Depends(require_role(Role.ADMIN))]


def _to_response(item: DepartmentWithCount) -> DepartmentResponse:
    return DepartmentResponse(
        id=item.department.id,
        name=item.department.name,
        created_at=item.department.created_at,
        user_count=item.user_count,
    )


@router.get("", response_model=list[DepartmentResponse])
def list_departments(db: DbSession) -> list[DepartmentResponse]:
    return [_to_response(item) for item in department_service.list_departments(db)]


@router.post(
    "",
    response_model=DepartmentResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=ADMIN_ONLY,
)
def create_department(data: DepartmentCreate, db: DbSession) -> DepartmentResponse:
    return _to_response(department_service.create_department(db, data))


@router.get("/{department_id}", response_model=DepartmentResponse)
def get_department(department_id: int, db: DbSession) -> DepartmentResponse:
    return _to_response(department_service.get_department_with_count(db, department_id))


@router.patch("/{department_id}", response_model=DepartmentResponse, dependencies=ADMIN_ONLY)
def update_department(department_id: int, data: DepartmentUpdate, db: DbSession) -> DepartmentResponse:
    return _to_response(department_service.update_department(db, department_id, data))


@router.delete(
    "/{department_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=ADMIN_ONLY,
)
def delete_department(department_id: int, db: DbSession) -> Response:
    """409 while active users are still assigned. Users are never deleted with it."""
    department_service.delete_department(db, department_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
