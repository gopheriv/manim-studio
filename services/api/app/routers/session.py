"""Browser sign-in for administrator-provisioned accounts."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..account_context import hosted_mode
from ..browser_sessions import COOKIE, SESSION_AGE, csrf_token, sign_in, sign_out

router = APIRouter()


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


@router.get("/api/session")
def browser_session(request: Request) -> dict:
    account = getattr(request.state, "account", None)
    return {
        "hosted": hosted_mode(),
        "account": {"id": account.id, "username": account.username} if account else None,
        "csrfToken": csrf_token(request.cookies[COOKIE]) if account else None,
    }


@router.post("/api/session/login")
def login(request: Request, credentials: Credentials, response: Response) -> dict:
    if not hosted_mode():
        raise HTTPException(404, "Browser sign-in is unavailable in local mode.")
    result = sign_in(credentials.username, credentials.password)
    if result is None:
        raise HTTPException(401, "The username or password is incorrect.")
    account, token = result
    sign_out(request.cookies.get(COOKIE))
    response.set_cookie(COOKIE, token, max_age=int(SESSION_AGE.total_seconds()), secure=True, httponly=True,
                        samesite="strict", path="/")
    return {"hosted": True, "account": {"id": account.id, "username": account.username}, "csrfToken": csrf_token(token)}


@router.post("/api/session/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    sign_out(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
