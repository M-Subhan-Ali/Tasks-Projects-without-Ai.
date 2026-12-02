import re
from datetime import datetime
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    UrlConstraints,
    field_validator,
)

from app import config, url_safety
from app.models import User, WebhookEvent

NAME_PATTERN = r"^[A-Za-z\s.'-]+$"
PHONE_PATTERN = r"^\+?[0-9\s()-]+$"


# --- Reusable field rules -------------------------------------------------
# Defined once and shared by UserCreate (all required) and UserUpdate
# (all optional), so both schemas always validate the same way.


def _check_name(value: str) -> str:
    if not re.fullmatch(NAME_PATTERN, value):
        raise ValueError("Name can only contain letters, spaces, . ' -")
    return value


def _check_city(value: str) -> str:
    if not re.fullmatch(NAME_PATTERN, value):
        raise ValueError("City can only contain letters, spaces, . ' -")
    return value


def _normalize_email(value: str) -> str:
    if len(value) > 100:
        raise ValueError("Email must be at most 100 characters")
    # Lowercase so the database UNIQUE constraint is effectively case-insensitive.
    return value.lower()


def _check_phone(value: str) -> str:
    if not re.fullmatch(PHONE_PATTERN, value):
        raise ValueError("Phone number can only contain digits, spaces, + - ( )")

    digits = re.sub(r"\D", "", value)
    if len(digits) < 7 or len(digits) > 15:
        raise ValueError("Phone number must have 7 to 15 digits")

    return value


Name = Annotated[str, Field(min_length=2, max_length=100), AfterValidator(_check_name)]
City = Annotated[str, Field(min_length=2, max_length=100), AfterValidator(_check_city)]
Email = Annotated[EmailStr, AfterValidator(_normalize_email)]
Phone = Annotated[str, Field(min_length=1, max_length=20), AfterValidator(_check_phone)]
# Whether the department exists is checked by user_service (needs the database).
DepartmentId = Annotated[int, Field(gt=0)]
DepartmentName = Annotated[str, Field(min_length=2, max_length=100)]


# --- Request schemas -------------------------------------------------------


class Company(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)


class UserCreate(BaseModel):
    """Body for POST and PUT: every field is required."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Name
    email: Email
    phone: Phone
    city: City | None = None
    company: Company
    # Optional: a user may have no department. An unknown id is a 422.
    department_id: DepartmentId | None = None


class UserUpdate(BaseModel):
    """Body for PATCH: every field is optional; only the ones sent are changed."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Name | None = None
    email: Email | None = None
    phone: Phone | None = None
    city: City | None = None
    company: Company | None = None
    department_id: DepartmentId | None = None

    # city and department_id are nullable in the database, so {"city": null} or
    # {"department_id": null} is allowed and clears the value.
    @field_validator("name", "email", "phone", "company", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: Any) -> Any:
        # Validators don't run for fields that were left out, so this only
        # fires when the client sends e.g. {"name": null}. Leaving a field out
        # means "don't change it"; null would try to empty a required column.
        if value is None:
            raise ValueError("Field cannot be null; leave it out to keep the current value")
        return value


# --- Response schemas ------------------------------------------------------


class CompanyResponse(BaseModel):
    name: str


class DepartmentSummary(BaseModel):
    """The department as shown inside a user: {"id": 1, "name": "Engineering"}."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class UserResponse(BaseModel):
    id: int
    name: str
    email: str
    phone: str
    city: str | None
    company: CompanyResponse
    department: DepartmentSummary | None  # null when the user has no department

    @classmethod
    def from_model(cls, user: User) -> "UserResponse":
        """Convert the flat database row into the nested API shape."""
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            phone=user.phone,
            city=user.city,
            company=CompanyResponse(name=user.company_name),
            department=(
                DepartmentSummary.model_validate(user.department)
                if user.department is not None
                else None
            ),
        )


class UserListResponse(BaseModel):
    items: list[UserResponse]
    total: int
    page: int
    limit: int


# --- Departments -------------------------------------------------------------


class DepartmentCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: DepartmentName


class DepartmentUpdate(BaseModel):
    """Body for PATCH: only the fields sent are changed."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: DepartmentName | None = None

    @field_validator("name", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: Any) -> Any:
        # Leaving name out means "don't change it"; null would empty a required column.
        if value is None:
            raise ValueError("Field cannot be null; leave it out to keep the current value")
        return value


class DepartmentResponse(BaseModel):
    id: int
    name: str
    created_at: datetime
    # Active (not deleted) users in this department.
    user_count: int


# --- Auth ------------------------------------------------------------------


class RegisterRequest(BaseModel):
    # No str_strip_whitespace here: spaces in a password are part of the password.
    email: Email
    # max_length stops someone sending a huge "password" to make hashing slow (DoS).
    password: str = Field(min_length=8, max_length=128)


class AccountResponse(BaseModel):
    """What the API shows about an account. hashed_password is deliberately absent."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str


class LoginRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=128)


# --- Webhooks --------------------------------------------------------------

# http(s) only, and at most 2048 characters (the column size).
WebhookUrl = Annotated[HttpUrl, UrlConstraints(max_length=2048)]


class WebhookCreate(BaseModel):
    url: WebhookUrl
    # Only the three known events are accepted; anything else is a 422.
    events: list[WebhookEvent] = Field(min_length=1)

    @field_validator("events")
    @classmethod
    def remove_duplicates(cls, events: list[WebhookEvent]) -> list[WebhookEvent]:
        # ["user.created", "user.created"] would otherwise send every event twice.
        return list(dict.fromkeys(events))

    @field_validator("url")
    @classmethod
    def reject_internal_host(cls, url: HttpUrl) -> HttpUrl:
        # SSRF, first check (no DNS): IP literals and localhost names. Pydantic
        # has already normalised the host, so tricks like http://2130706433/ or
        # http://0x7f.1/ arrive here as 127.0.0.1. Hostnames are resolved and
        # checked by webhook_service, and again on every delivery.
        url_safety.check_host(url.host or "", config.ALLOW_LOCAL_WEBHOOKS)
        return url


class WebhookResponse(BaseModel):
    """What GET /webhooks shows. The secret is deliberately absent."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    events: list[WebhookEvent]
    created_at: datetime


class WebhookCreatedResponse(WebhookResponse):
    """Only POST /webhooks returns this: the one and only time the secret is shown."""

    secret: str


class WebhookDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    event: WebhookEvent
    attempt: int
    success: bool
    status_code: int | None
    error: str | None
    duration_ms: int
    created_at: datetime


class WebhookResendResponse(BaseModel):
    """POST .../resend answers 202: the event is back in the outbox, and the
    worker sends it within a few seconds, with the same event_id and body."""

    model_config = ConfigDict(from_attributes=True)

    event_id: str
    event: WebhookEvent
    status: str  # "pending"
    next_attempt_at: datetime
