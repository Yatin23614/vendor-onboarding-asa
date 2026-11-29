"""Sign in, sign out and "who am I". Only login skips the CSRF check (nobody has a token yet)."""

import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from app import auth

router = APIRouter(prefix="/api/auth")


class LoginBody(BaseModel):
    email: str
    password: str


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME, token, max_age=int(auth.SESSION_LIMIT.total_seconds()), httponly=True,
        samesite="lax", secure=os.environ.get("VO_COOKIE_SECURE") != "0", path="/",
    )


def _session_for(token: str) -> dict:
    found = auth.session_user(token)
    return found[1]


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response) -> dict:
    ip = request.client.host if request.client else None
    try:
        token, user = auth.login(body.email, body.password, ip, request.headers.get("user-agent"))
    except auth.LockedOut as error:
        raise HTTPException(429, str(error)) from error
    except auth.AuthError as error:
        raise HTTPException(401, str(error)) from error
    _set_cookie(response, token)
    return {"user": user, "csrf": _session_for(token)["csrf"]}


@router.post("/logout")
def logout(request: Request, response: Response, _user: dict = Depends(auth.current_user)) -> dict:
    auth.end_session(request.cookies.get(auth.COOKIE_NAME))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/logout-all")
def logout_all(response: Response, user: dict = Depends(auth.current_user)) -> dict:
    auth.end_all_sessions(user["id"])
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, user: dict = Depends(auth.current_user)) -> dict:
    return {"user": user, "csrf": request.state.session["csrf"],
            "demo": os.environ.get("VO_DEMO_USERS") == "1"}
