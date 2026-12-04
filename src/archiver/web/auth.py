"""Accounts: who is making a request, and the email + password sign-up / sign-in endpoints.

The Next.js site owns the browser session. It signs a cookie with its own
secret and, on every request it forwards here, sends the signed-in account's id
in ``X-User-Id`` next to the shared ``X-Hub-Token``. This API trusts that id only
when the token matches, so nobody can claim to be a user by calling the API
directly: the token never leaves the site's server.

Without ``X-User-Id`` a trusted request acts on the single-user portfolio (rows
whose ``user_id`` is NULL): the local, no-sign-in setup this app started as.

The ``/api/auth`` endpoints are called only by the site's server (the site's
public ``/api`` proxy refuses to forward them), so they require the token too.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from archiver.config.settings import get_settings
from archiver.storage.db import Database
from archiver.storage.models import Holding, User, WatchlistItem, utcnow

# ── passwords ────────────────────────────────────────────────────────────────
# scrypt from the standard library: memory-hard, no extra dependency.
_N, _R, _P, _DKLEN = 2**14, 8, 1, 32
MIN_PASSWORD = 8
MAX_PASSWORD = 256


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    b64 = base64.b64encode
    return f"scrypt${_N}${_R}${_P}${b64(salt).decode()}${b64(key).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(key)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Compared against when the email is unknown, so a miss costs as long as a hit
# and response time does not reveal which emails have accounts.
_DUMMY_HASH = hash_password(secrets.token_hex(16))

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if len(email) > 320 or not _EMAIL.match(email):
        raise ValueError("enter a valid email address")
    return email


def user_dict(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "is_admin": user.is_admin,
    }


# ── who is asking ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Viewer:
    """``trusted``: the request came through the site (valid X-Hub-Token, or no
    token configured). ``user_id``: the signed-in account, or None for the
    single-user portfolio. Untrusted requests never see or change positions."""

    trusted: bool
    user_id: int | None = None
    is_admin: bool = False


def build_viewer_dependency(db: Database) -> Any:
    async def viewer(
        x_hub_token: str | None = Header(None),
        x_user_id: str | None = Header(None),
    ) -> Viewer:
        expected = get_settings().hub_write_token
        trusted = not expected or hmac.compare_digest(x_hub_token or "", expected)
        if not trusted:
            return Viewer(trusted=False)
        if not x_user_id:
            return Viewer(trusted=True)
        try:
            user_id = int(x_user_id)
        except ValueError as exc:
            raise HTTPException(401, "invalid X-User-Id") from exc
        async with db.session() as session:
            user = await session.get(User, user_id)
            if user is None:
                # A session cookie for a deleted account: make the site sign in again.
                raise HTTPException(401, "account not found")
            return Viewer(trusted=True, user_id=user_id, is_admin=user.is_admin)

    return viewer


# ── request bodies ───────────────────────────────────────────────────────────
class _EmailBody(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return normalize_email(value)


class SignupIn(_EmailBody):
    password: str = Field(min_length=MIN_PASSWORD, max_length=MAX_PASSWORD)
    name: str | None = Field(None, max_length=200)


class LoginIn(_EmailBody):
    password: str = Field(max_length=MAX_PASSWORD)


def build_auth_router(db: Database) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])
    viewer_dep = build_viewer_dependency(db)

    def require_site(x_hub_token: str | None = Header(None)) -> None:
        expected = get_settings().hub_write_token
        if expected and not hmac.compare_digest(x_hub_token or "", expected):
            raise HTTPException(401, "missing or invalid X-Hub-Token")

    site = [Depends(require_site)]

    @router.post("/signup", status_code=201, dependencies=site)
    async def signup(body: SignupIn) -> dict[str, Any]:
        hashed = await asyncio.to_thread(hash_password, body.password)
        name = (body.name or "").strip() or None
        try:
            async with db.session() as session, session.begin():
                user = User(email=body.email, name=name, password_hash=hashed)
                user.last_login_at = utcnow()
                session.add(user)
                await session.flush()
                return user_dict(user)
        except IntegrityError as exc:
            raise HTTPException(409, "an account with this email already exists") from exc

    @router.post("/login", dependencies=site)
    async def login(body: LoginIn) -> dict[str, Any]:
        async with db.session() as session, session.begin():
            user = await session.scalar(select(User).where(User.email == body.email))
            stored = user.password_hash if user else _DUMMY_HASH
            ok = await asyncio.to_thread(verify_password, body.password, stored)
            if user is None or not ok:
                raise HTTPException(401, "wrong email or password")
            user.last_login_at = utcnow()
            return user_dict(user)

    @router.get("/me")
    async def me(viewer: Viewer = Depends(viewer_dep)) -> dict[str, Any]:
        if not viewer.trusted or viewer.user_id is None:
            raise HTTPException(401, "not signed in")
        async with db.session() as session:
            user = await session.get(User, viewer.user_id)
            if user is None:
                raise HTTPException(401, "account not found")
            return user_dict(user)

    return router


def build_account_router(db: Database) -> APIRouter:
    """The signed-in user's own account, and admin-only account management.

    These go through the site's public /api proxy, so the user id they act on is
    the one from the visitor's signed session cookie, never one they choose.
    """
    router = APIRouter(prefix="/api", tags=["account"])
    viewer_dep = build_viewer_dependency(db)

    def signed_in(viewer: Viewer = Depends(viewer_dep)) -> Viewer:
        if not viewer.trusted or viewer.user_id is None:
            raise HTTPException(401, "not signed in")
        return viewer

    def admin(viewer: Viewer = Depends(signed_in)) -> Viewer:
        if not viewer.is_admin:
            raise HTTPException(403, "admins only")
        return viewer

    @router.get("/account")
    async def account(viewer: Viewer = Depends(signed_in)) -> dict[str, Any]:
        async with db.session() as session:
            user = await session.get(User, viewer.user_id)
            if user is None:
                raise HTTPException(401, "account not found")
            return user_dict(user)

    @router.get("/admin/users", dependencies=[Depends(admin)])
    async def list_users() -> dict[str, Any]:
        watch = (
            select(WatchlistItem.user_id, func.count().label("n"))
            .group_by(WatchlistItem.user_id)
            .subquery()
        )
        lots = select(Holding.user_id, func.count().label("n")).group_by(Holding.user_id).subquery()
        stmt = (
            select(User, func.coalesce(watch.c.n, 0), func.coalesce(lots.c.n, 0))
            .outerjoin(watch, watch.c.user_id == User.id)
            .outerjoin(lots, lots.c.user_id == User.id)
            .order_by(User.created_at)
        )
        async with db.session() as session:
            rows = (await session.execute(stmt)).all()
        return {
            "items": [
                {
                    **user_dict(user),
                    "created_at": user.created_at.isoformat(),
                    "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
                    "watchlist": watched,
                    "holdings": held,
                }
                for user, watched, held in rows
            ]
        }

    @router.delete("/admin/users/{user_id}")
    async def delete_user(user_id: int, viewer: Viewer = Depends(admin)) -> dict[str, Any]:
        if user_id == viewer.user_id:
            raise HTTPException(400, "you can't delete your own account here")
        async with db.session() as session, session.begin():
            user = await session.get(User, user_id)
            if user is None:
                raise HTTPException(404, "account not found")
            # Explicit rather than relying on ON DELETE CASCADE, which SQLite
            # enforces only when foreign keys are switched on.
            await session.execute(delete(WatchlistItem).where(WatchlistItem.user_id == user_id))
            await session.execute(delete(Holding).where(Holding.user_id == user_id))
            await session.delete(user)
        return {"deleted": user_id}

    return router
