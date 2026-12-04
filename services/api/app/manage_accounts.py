"""Operator-only account CLI. Self-service signup is off unless MANIM_STUDIO_SELF_SIGNUP is set.

  invite <username>           create an account and print a single-use link (7 days) where the person sets a password
  reset <username>            print a single-use password-reset link (24 hours); using it signs out every session
  revoke-sessions <username>  sign the account out of every browser
  disable / enable <username> block or restore sign-in; disabling also signs out every session
  delete <username>           permanently delete the account and everything it owns
  create <username>           set a password directly (prompted); prefer invite
  assign-legacy <username>    give the pre-account workspace to one account
"""
from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime
from getpass import getpass
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .account_lifecycle import (
    INVITE,
    RESET,
    account_by_username,
    delete_account,
    invite,
    issue_reset,
    link_for,
    revoke_sessions,
)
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
from .rendering import RenderStillActive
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
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("invite", "reset", "revoke-sessions", "disable", "enable", "delete", "create",
                                           "assign-legacy"))
    parser.add_argument("username")
    args = parser.parse_args()
    try:
        if args.action == "invite":
            _, token = invite(args.username)
            print(f"Invite created for {args.username}. Send this link privately; it works once within 7 days:")
            print(link_for(token, INVITE))
        elif args.action == "reset":
            token = issue_reset(args.username)
            print(f"Reset link for {args.username}. Send it privately; it works once within 24 hours and signs out every session:")
            print(link_for(token, RESET))
        elif args.action == "revoke-sessions":
            print(f"Signed out {revoke_sessions(account_by_username(args.username).id)} session(s).")
        elif args.action == "enable":
            with session_scope() as session:
                _find_account(session, args.username).disabled = False
            print("Account enabled.")
        elif args.action == "delete":
            if input(f"Type {args.username} to permanently delete the account and all of its data: ") != args.username:
                raise ValueError("Deletion cancelled.")
            delete_account(account_by_username(args.username).id)
            print("Account and its data deleted.")
        elif args.action == "create":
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
    except (ValueError, RenderStillActive) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
