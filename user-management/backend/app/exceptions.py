class AppError(Exception):
    """Base class for errors raised by the application's business logic.

    Services raise these instead of HTTPException, so they stay independent of
    FastAPI. main.py turns them into HTTP responses in one place.

    A subclass that sets `field` is reported in the 422 validation format,
    {"detail": "Validation failed", "errors": [{"field": ..., "message": ...}]}.
    """

    field: str | None = None

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UserNotFound(AppError):
    def __init__(self, user_id: int) -> None:
        super().__init__("User not found")
        self.user_id = user_id


class WebhookNotFound(AppError):
    def __init__(self, webhook_id: int) -> None:
        super().__init__("Webhook not found")
        self.webhook_id = webhook_id


class DepartmentNotFound(AppError):
    def __init__(self, department_id: int) -> None:
        super().__init__("Department not found")
        self.department_id = department_id


class UnknownDepartment(AppError):
    """A user was given a department_id that doesn't exist (422 on that field).

    Not DepartmentNotFound (404): the URL (/users/...) was found; it is a value
    in the request body that is wrong, so it is reported like a validation error.
    """

    field = "department_id"

    def __init__(self, department_id: int) -> None:
        super().__init__(f"Department {department_id} does not exist")
        self.department_id = department_id


class DepartmentNameExists(AppError):
    def __init__(self, name: str) -> None:
        super().__init__("A department with this name already exists")
        self.name = name


class DepartmentHasUsers(AppError):
    """Deleting a department that still has users would orphan them (409)."""

    def __init__(self, user_count: int) -> None:
        super().__init__(
            f"Cannot delete this department: {user_count} user(s) are still assigned to it. "
            "Move them to another department or remove their department first."
        )
        self.user_count = user_count


class UnsafeWebhookUrl(AppError):
    """The webhook URL's host resolves to an address webhooks may not go to.

    Reported like a validation error (422 with the field), because it is one;
    the service raises it because the check needs a DNS lookup.
    """

    field = "url"

    def __init__(self, reason: str) -> None:
        super().__init__(f"Webhook URL is not allowed: {reason}")


class EmailAlreadyExists(AppError):
    def __init__(self, email: str) -> None:
        super().__init__("This email already exists")
        self.email = email


class InvalidCredentials(AppError):
    """Wrong email OR wrong password. One message for both, on purpose:
    a different message would tell an attacker which emails have accounts."""

    def __init__(self) -> None:
        super().__init__("Invalid email or password")


class NotAuthenticated(AppError):
    """Missing, invalid or expired token, or the account no longer exists."""

    def __init__(self, message: str = "Not authenticated") -> None:
        super().__init__(message)


class PermissionDenied(AppError):
    """Logged in, but the account's role is not allowed to do this (403)."""

    def __init__(self) -> None:
        super().__init__("You do not have permission to perform this action")


class DeliveryNotFound(AppError):
    """No delivery with this id for this webhook (404)."""

    def __init__(self, delivery_id: int) -> None:
        super().__init__("Delivery not found")
        self.delivery_id = delivery_id


class DeliveryAlreadySucceeded(AppError):
    """Resending an event the receiver already accepted would only duplicate it (409)."""

    def __init__(self) -> None:
        super().__init__("This event was already delivered successfully; there is nothing to resend")


class DeliveryNotResendable(AppError):
    """The event's body is not stored (it was sent before the outbox existed), so
    it can't be rebuilt with the same event_id and data (409)."""

    def __init__(self) -> None:
        super().__init__("This delivery cannot be resent: it was sent before the outbox existed")
