"""Operator-only CLI. There is no public signup route."""
from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime
from getpass import getpass
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .browser_sessions import normalize_username, password_hash
from .db import session_scope
from .models import (
    AccountRecord,
    BrowserSessionRecord,
    ProjectRecord,
    ProjectRevisionRecord,
    ProposalRunRecord,
    RenderJobRecord,
    SavedComponentRecord,
)
from .storage import import_legacy_projects


def create_account(username: str, password: str) -> str:
    username = normalize_username(username)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.@+-]{2,79}", username):
        raise ValueError("Enter a 3–80 character username using letters, numbers, or _.@+-.")
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password of 12–256 characters.")
    with session_scope() as session:
        record = AccountRecord(id=str(uuid4()), username=username, password_hash=password_hash(password),
                               created_at=datetime.now(UTC), disabled=False)
        session.add(record)
    return record.id


def _find_account(session, username: str) -> AccountRecord:
    account = session.scalar(select(AccountRecord).where(AccountRecord.username == normalize_username(username)))
    if account is None:
        raise ValueError("Account not found.")
    return account


def assign_legacy(username: str) -> dict[str, int]:
    import_legacy_projects(administrator=True)
    counts: dict[str, int] = {}
    with session_scope() as session:
        account = _find_account(session, username)
        if account.disabled:
            raise ValueError("Assign data to an active account.")
        # Do not transfer child records from a previously assigned project.
        for model in (ProjectRevisionRecord, RenderJobRecord):
            foreign_projects = select(ProjectRecord.id).where(ProjectRecord.owner_id.is_not(None),
                                                            ProjectRecord.owner_id != account.id)
            result = session.execute(update(model).where(model.owner_id.is_(None),
                model.project_id.is_(None) | model.project_id.not_in(foreign_projects)).values(owner_id=account.id))
            counts[model.__tablename__] = result.rowcount
        for model in (ProjectRecord, SavedComponentRecord, ProposalRunRecord):
            result = session.execute(update(model).where(model.owner_id.is_(None)).values(owner_id=account.id))
            counts[model.__tablename__] = result.rowcount
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "disable", "assign-legacy"))
    parser.add_argument("username")
    args = parser.parse_args()
    try:
        if args.action == "create":
            password = getpass("Password: ")
            if password != getpass("Repeat password: "):
                raise ValueError("Passwords do not match.")
            create_account(args.username, password)
            print("Account created.")
        elif args.action == "disable":
            with session_scope() as session:
                account = _find_account(session, args.username)
                account.disabled = True
                session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == account.id))
            print("Account disabled and sessions revoked.")
        else:
            if input(f"Type {args.username} to assign the legacy workspace to that account: ") != args.username:
                raise ValueError("Assignment cancelled.")
            print(assign_legacy(args.username))
    except IntegrityError:
        parser.exit(1, "Could not create the account. The username may already be in use.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
