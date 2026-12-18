"""Browser sign-in for administrator-provisioned accounts."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import IntegrityError

from ..account_context import hosted_mode
from ..account_lifecycle import LinkInvalid, redeem, revoke_sessions, self_signup_enabled, sign_up
from ..browser_sessions import COOKIE, SESSION_AGE, csrf_token, sign_in, sign_out

router = APIRouter()


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class LinkPassword(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


def _start_session(response: Response, account, token: str) -> dict:
    response.set_cookie(COOKIE, token, max_age=int(SESSION_AGE.total_seconds()), secure=True, httponly=True,
                        samesite="strict", path="/")
    return {"hosted": True, "account": {"id": account.id, "username": account.username}, "csrfToken": csrf_token(token),
            "signupEnabled": self_signup_enabled()}


@router.get("/api/session")
def browser_session(request: Request) -> dict:
    account = getattr(request.state, "account", None)
    return {
        "hosted": hosted_mode(),
        "account": {"id": account.id, "username": account.username} if account else None,
        "csrfToken": csrf_token(request.cookies[COOKIE]) if account else None,
        "signupEnabled": hosted_mode() and self_signup_enabled(),
    }


@router.post("/api/session/redeem")
def redeem_link(request: Request, body: LinkPassword, response: Response) -> dict:
    """Set a password from an operator's invite or reset link and sign in; the link works once."""
    if not hosted_mode():
        raise HTTPException(404, "Browser sign-in is unavailable in local mode.")
    try:
        account, token = redeem(body.token, body.password)
    except LinkInvalid as error:
        raise HTTPException(400, "This link is invalid, expired or already used. Ask the operator for a new one.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    sign_out(request.cookies.get(COOKIE))
    return _start_session(response, account, token)


@router.post("/api/session/signup")
def signup(request: Request, response: Response, body: Annotated[dict | None, Body()] = None) -> dict:
    """Self-service registration, off unless MANIM_STUDIO_SELF_SIGNUP is set; the beta is invite-only.

    The flag is checked before the body, so a disabled route looks the same as a missing one.
    """
    if not hosted_mode() or not self_signup_enabled():
        raise HTTPException(404, "Not Found")
    try:
        credentials = Credentials.model_validate(body or {})
    except ValidationError as error:
        raise HTTPException(422, "Enter a username and a password.") from error
    try:
        account, token = sign_up(credentials.username, credentials.password)
    except IntegrityError as error:
        raise HTTPException(409, "That username is taken.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    sign_out(request.cookies.get(COOKIE))
    return _start_session(response, account, token)


@router.post("/api/session/logout-everywhere", status_code=204)
def logout_everywhere(request: Request, response: Response) -> None:
    """Sign out every browser signed in to this account, including this one."""
    account = getattr(request.state, "account", None)
    if account is None:
        raise HTTPException(404, "Browser sign-in is unavailable in local mode.")
    revoke_sessions(account.id)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")


@router.post("/api/session/login")
def login(request: Request, credentials: Credentials, response: Response) -> dict:
    if not hosted_mode():
        raise HTTPException(404, "Browser sign-in is unavailable in local mode.")
    result = sign_in(credentials.username, credentials.password)
    if result is None:
        raise HTTPException(401, "The username or password is incorrect.")
    account, token = result
    sign_out(request.cookies.get(COOKIE))
    return _start_session(response, account, token)


@router.post("/api/session/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    sign_out(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
