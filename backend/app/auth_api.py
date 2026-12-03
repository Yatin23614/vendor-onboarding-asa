"""Sessions, account recovery and user management.

Login, signup and reset requests are public; a password reset requires its own one-use credential.
"""

import os

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import auth, db, password_reset, run_rows

router = APIRouter(prefix="/api/auth")


class ForgotPasswordBody(BaseModel):
    email: str = Field(min_length=1, max_length=200)


class ResetPasswordBody(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    password: str = Field(min_length=12, max_length=256)


@router.post('/forgot-password')
def forgot_password(body: ForgotPasswordBody, request: Request, response: Response, background: BackgroundTasks):
    """Public recovery entry point; never reveals whether the account exists."""
    response.headers['Cache-Control'] = 'no-store'
    try:
        password_reset.rate_limit(client_ip(request))
        delivery = password_reset.request_reset(body.email)
    except auth.LockedOut as error:
        raise HTTPException(429, str(error), headers={'Retry-After': '3600'}) from error
    if delivery:
        background.add_task(password_reset.deliver, *delivery)
    return {'message': password_reset.MESSAGE}


@router.post('/reset-password')
def reset_password(body: ResetPasswordBody, request: Request, response: Response):
    """Public bearer-token route: the one-use reset credential authorizes the change."""
    response.headers['Cache-Control'] = 'no-store'
    try:
        password_reset.rate_limit(client_ip(request), 'consume')
        password_reset.reset(body.token, body.password)
    except auth.LockedOut as error:
        raise HTTPException(429, str(error), headers={'Retry-After': '3600'}) from error
    except auth.AuthError as error:
        raise HTTPException(422, str(error)) from error
    response.delete_cookie(auth.COOKIE_NAME, path='/')
    return {'ok': True}


class LoginBody(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=256)


def client_ip(request) -> str | None:
    """The address that sign-in and sign-up limits count. It is the connection's address, which uvicorn's proxy
    headers middleware replaces with the X-Forwarded-For address only when the connection comes from an address
    in FORWARDED_ALLOW_IPS (the reverse proxy; 127.0.0.1 by default). Set it to the real proxy's address, never
    "*" while the app can be reached directly, or anyone could pick the address they are counted under."""
    return request.client.host if request.client else None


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
    ip = client_ip(request)
    try:
        token, user = auth.login(body.email, body.password, ip, request.headers.get("user-agent"))
    except auth.LockedOut as error:
        raise HTTPException(429, str(error)) from error
    except auth.AuthError as error:
        raise HTTPException(401, str(error)) from error
    _set_cookie(response, token)
    return {"user": user, "csrf": _session_for(token)["csrf"]}


class SignupBody(BaseModel):
    name: str = Field(max_length=120)
    company_name: str = Field(max_length=120)
    email: str = Field(max_length=200)
    password: str = Field(max_length=256)


@router.post("/signup", status_code=201)
def signup(body: SignupBody, request: Request, response: Response) -> dict:
    """Open to everyone, like login (no CSRF token exists yet). Off with VO_VENDOR_SIGNUP=0."""
    if os.environ.get("VO_VENDOR_SIGNUP") == "0":
        raise HTTPException(404, "Not found")
    ip = client_ip(request)
    try:
        token, user = auth.signup(body.name, body.company_name, body.email, body.password, ip,
                                  request.headers.get("user-agent"))
    except auth.TooManySignups as error:
        raise HTTPException(429, str(error), headers={"Retry-After": str(error.retry_after)}) from error
    except auth.AuthError as error:
        if str(error) == "An account with this email already exists":
            raise HTTPException(409, "An account with this email already exists. Sign in instead.") from error
        raise _unprocessable(error) from error
    _set_cookie(response, token)
    return {"user": user, "csrf": _session_for(token)["csrf"]}


@router.get("/demo")
def demo() -> dict:
    """Open to everyone: tells the sign-in page whether to list the demo accounts and offer sign-up."""
    return {"demo": auth.demo_mode(), "signup": os.environ.get("VO_VENDOR_SIGNUP") != "0"}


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
    return {"user": user, "csrf": request.state.session["csrf"], "demo": auth.demo_mode()}


# ------------------------------------------------------------ user management

users_router = APIRouter(prefix="/api")
_admin = Depends(auth.require_role("admin"))


class NewUser(BaseModel):
    email: str
    name: str
    role: str
    password: str
    company_name: str | None = None


class UserChange(BaseModel):
    name: str | None = None
    role: str | None = None
    active: bool | None = None


class PasswordBody(BaseModel):
    password: str


class OwnPassword(BaseModel):
    current: str
    new: str


def _unprocessable(error: auth.AuthError) -> HTTPException:
    return HTTPException(422, str(error))


@users_router.get("/users")
def list_users(_admin_user: dict = _admin) -> list[dict]:
    return auth.list_users()


@users_router.post("/users", status_code=201)
def create_user(body: NewUser, admin: dict = _admin) -> dict:
    try:
        user = auth.create_user(body.email, body.name, body.role, body.password, actor=admin["email"],
                                must_change=True,  # a temporary password: they choose their own
                                company_name=body.company_name)
    except auth.AuthError as error:
        if str(error) == "An account with this email already exists":
            raise HTTPException(409, str(error)) from error
        raise _unprocessable(error) from error
    return auth.public_user(user["id"])


@users_router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserChange, admin: dict = _admin) -> dict:
    try:
        result = auth.update_user(user_id, body.name, body.role, body.active, actor=admin["email"])
    except auth.LastAdmin as error:
        raise HTTPException(409, str(error)) from error
    except auth.AuthError as error:
        raise _unprocessable(error) from error
    if result is None:
        raise HTTPException(404, "No such user")
    return result[0]


@users_router.post("/users/{user_id}/unlock")
def unlock_user(user_id: int, admin: dict = _admin) -> dict:
    """Let a locked-out account sign in again now (failures before now stop counting). Audited."""
    user = auth.get_user(user_id)
    if user is None or not auth.unlock(user["email"], actor=admin["email"]):
        raise HTTPException(404, "No such user")
    return {"ok": True}


@users_router.post("/users/{user_id}/password")
def set_user_password(user_id: int, body: PasswordBody, request: Request, admin: dict = _admin) -> dict:
    own = user_id == admin["id"]
    keep = request.cookies.get(auth.COOKIE_NAME) if own else None
    try:  # a password set for someone else is temporary; your own is yours
        user = auth.set_password(user_id, body.password, actor=admin["email"], keep=keep, must_change=not own)
    except auth.AuthError as error:
        raise _unprocessable(error) from error
    if user is None:
        raise HTTPException(404, "No such user")
    return {"ok": True}


@users_router.post("/account/password")
def change_password(body: OwnPassword, request: Request, user: dict = Depends(auth.current_user)) -> dict:
    try:
        auth.change_own_password(user, body.current, body.new, request.cookies.get(auth.COOKIE_NAME))
    except auth.AuthError as error:
        if str(error) == "Your current password is wrong":
            raise HTTPException(400, str(error)) from error
        raise _unprocessable(error) from error
    return {"ok": True}


@users_router.get("/account/sign-ins")
def my_sign_ins(user: dict = Depends(auth.current_user)) -> list[dict]:
    return auth.sign_ins(user["email"])


@users_router.get("/me/dashboard")
def my_dashboard(user: dict = Depends(auth.require_role("viewer"))) -> dict:
    queue = []
    if auth.ROLES.index(user["role"]) >= auth.ROLES.index("reviewer"):
        queue = run_rows.run_rows("status = 'pending' AND pending_kind = 'internal_review' AND superseded_by IS NULL",
                                  order="created_at ASC")
    actions = db.conn().execute(
        "SELECT a.at AS at, a.action AS action, a.run_id AS run_id, r.vendor_name AS vendor_name "
        "FROM audit a LEFT JOIN runs r ON r.id = a.run_id WHERE a.actor = ? "
        "ORDER BY a.at DESC, a.id DESC LIMIT 10", (user["email"],)).fetchall()
    return {"review_queue": queue, "my_actions": [dict(a) for a in actions]}
