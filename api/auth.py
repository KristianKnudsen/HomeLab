import asyncio

from fastapi import APIRouter, Cookie, Depends, Response
from pydantic import BaseModel

from . import db
from . import security
from .security import User, get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str
    password: str


@router.post("/login")
async def login(body: LoginBody, response: Response):
    await security.check_login_lockout(body.username)

    row = await asyncio.to_thread(db.get_user_by_username, body.username)
    # Same error for "no such user" and "wrong password" — don't let a
    # login attempt reveal which usernames exist.
    if row is None or not security.verify_password(body.password, row["password_hash"]):
        await security.record_failed_login(body.username)
        response.status_code = 401
        return {"detail": "invalid username or password"}

    await security.clear_login_failures(body.username)
    await security.start_session(response, row["id"])
    return {"username": row["username"], "role": row["role"]}


@router.post("/logout")
async def logout(response: Response, session: str | None = Cookie(default=None, alias=security.SESSION_COOKIE)):
    await security.end_session(response, session)
    return {"ok": True}


@router.get("/me")
async def me(user: User | None = Depends(get_current_user)):
    if user is None:
        return {"authenticated": False}
    return {"authenticated": True, "username": user.username, "role": user.role}
