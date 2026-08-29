import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import db
from . import security
from .filebrowser_client import fb_mkdir
from .security import User, require_admin

router = APIRouter(prefix="/admin/users", tags=["admin"])

USERNAME_RE = re.compile(security.USERNAME_RE)


class CreateUserBody(BaseModel):
    username: str
    password: str
    role: str


class ResetPasswordBody(BaseModel):
    password: str


def _serialize(row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "created_at": row["created_at"],
    }


@router.get("")
async def list_users(admin: User = Depends(require_admin)):
    rows = await asyncio.to_thread(db.list_users)
    return [_serialize(r) for r in rows]


@router.post("", status_code=201)
async def create_user(body: CreateUserBody, admin: User = Depends(require_admin)):
    username = body.username.strip().lower()
    if not USERNAME_RE.match(username):
        raise HTTPException(400, "username must be 3-32 characters: lowercase letters, numbers, _ or -")
    if body.role not in ("member", "admin"):
        raise HTTPException(400, "role must be 'member' or 'admin'")
    if len(body.password) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if await asyncio.to_thread(db.get_user_by_username, username) is not None:
        raise HTTPException(409, "that username is already taken")

    # Provision the folder BEFORE creating the DB row: if this fails for a
    # real reason (filebrowser unreachable, etc.) we want no account to
    # exist at all, rather than an orphaned user with no folder and a
    # misleading error. A pre-existing folder is not a real failure — see
    # ignore_existing.
    await fb_mkdir(f"{security.USERS_ROOT}/{username}", ignore_existing=True)
    row = await asyncio.to_thread(db.create_user, username, security.hash_password(body.password), body.role)
    return _serialize(row)


@router.post("/{user_id}/reset-password")
async def reset_password(user_id: int, body: ResetPasswordBody, admin: User = Depends(require_admin)):
    if len(body.password) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    target = await asyncio.to_thread(db.get_user_by_id, user_id)
    if target is None:
        raise HTTPException(404, "user not found")

    await asyncio.to_thread(db.update_password, user_id, security.hash_password(body.password))
    # A reset must kick out any live session for that user immediately,
    # not just gate future logins.
    await asyncio.to_thread(db.delete_sessions_for_user, user_id)
    return {"ok": True}


@router.delete("/{user_id}")
async def delete_user(user_id: int, admin: User = Depends(require_admin)):
    target = await asyncio.to_thread(db.get_user_by_id, user_id)
    if target is None:
        raise HTTPException(404, "user not found")
    # Admin accounts are never deletable through this route, full stop —
    # not just "the last one" or "yourself". Reset their password instead.
    if target["role"] == "admin":
        raise HTTPException(400, "admin accounts can't be deleted — reset the password instead")

    # Files intentionally left in place under /<username> — deleting the
    # account shouldn't silently destroy their data. Admin can clean up
    # manually via their own unrestricted storage access if desired.
    await asyncio.to_thread(db.delete_user, user_id)
    return {"ok": True}
