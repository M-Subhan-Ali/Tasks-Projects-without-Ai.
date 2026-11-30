"""Create an admin (or editor) account, or give an existing account that role.

Run from the backend folder:
    python -m scripts.create_admin --email admin@example.com
    python -m scripts.create_admin --email editor@example.com --role editor

--role defaults to admin, so the first command works as it always has.

The password is asked for interactively (hidden input). For automation, set
ADMIN_EMAIL / ADMIN_PASSWORD (and ADMIN_ROLE) environment variables instead.

There is no --password option on purpose: command-line arguments are saved in
shell history and visible to other users in the process list.

The public /auth/register endpoint always creates viewers, so this script is
the only way to get an admin or an editor.
"""

import argparse
import getpass
import os
import sys

from pydantic import ValidationError

from app.database import SessionLocal
from app.models import Account, Role
from app.repositories import account_repository
from app.schemas import RegisterRequest
from app.security import hash_password

# Viewers come from /auth/register, so the script only hands out these two.
ROLE_CHOICES = [Role.ADMIN.value, Role.EDITOR.value]


def read_password() -> str:
    password = os.getenv("ADMIN_PASSWORD")
    if password:
        return password

    password = getpass.getpass("Password (min 8 characters): ")
    if getpass.getpass("Repeat password: ") != password:
        sys.exit("Passwords do not match.")
    return password


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--email", default=os.getenv("ADMIN_EMAIL"), help="or set ADMIN_EMAIL")
    parser.add_argument(
        "--role",
        choices=ROLE_CHOICES,
        default=os.getenv("ADMIN_ROLE", Role.ADMIN.value),
        help="admin (default) or editor; or set ADMIN_ROLE",
    )
    args = parser.parse_args()

    if not args.email:
        parser.error("give --email or set ADMIN_EMAIL")
    # argparse only checks `choices` for values typed on the command line, not defaults.
    if args.role not in ROLE_CHOICES:
        parser.error(f"--role / ADMIN_ROLE must be one of: {', '.join(ROLE_CHOICES)}")

    with SessionLocal() as db:
        existing = account_repository.get_by_email(db, args.email)

        if existing is not None:
            if existing.role == args.role:
                print(f"{existing.email} is already an {args.role}. Nothing changed.")
                return
            previous = existing.role
            existing.role = args.role
            db.commit()
            print(f"Changed {existing.email} from {previous} to {args.role} (password unchanged).")
            return

        # Reuse the API's rules, so these accounts follow the same email/password policy.
        try:
            data = RegisterRequest(email=args.email, password=read_password())
        except ValidationError as error:
            problems = "; ".join(f"{e['loc'][0]}: {e['msg']}" for e in error.errors())
            sys.exit(f"Invalid input: {problems}")

        account = Account(
            email=data.email,
            hashed_password=hash_password(data.password),
            role=args.role,
        )
        account_repository.add_account(db, account)
        print(f"Created {args.role} {account.email} (id {account.id}).")


if __name__ == "__main__":
    main()
