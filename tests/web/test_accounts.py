"""Accounts: sign-up / sign-in, and each user's watchlist and holdings kept apart."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport

from archiver.storage.db import Database
from archiver.web import create_app
from archiver.web.auth import hash_password, normalize_email, verify_password

SITE = {"X-Hub-Token": "secret"}


def as_user(user_id: int) -> dict[str, str]:
    return {**SITE, "X-User-Id": str(user_id)}


@pytest.fixture
async def client(db: Database, monkeypatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("FINNHUB_API_KEY", "")
    monkeypatch.setenv("HUB_WRITE_TOKEN", "secret")
    monkeypatch.setenv("PORTFOLIO_CURRENCY", "USD")
    from archiver.config import settings as settings_mod

    settings_mod.get_settings.cache_clear()
    transport = ASGITransport(app=create_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _signup(client: httpx.AsyncClient, email: str, password: str = "hunter2hunter2") -> int:
    resp = await client.post(
        "/api/auth/signup", headers=SITE, json={"email": email, "password": password}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_password_hashing():
    stored = hash_password("correct horse")
    assert stored.startswith("scrypt$") and "correct horse" not in stored
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong horse", stored)
    assert not verify_password("anything", "not-a-hash")
    assert hash_password("same") != hash_password("same")  # salted


def test_normalize_email():
    assert normalize_email("  Me@Example.COM ") == "me@example.com"
    for bad in ("", "nope", "a@b", "two@@example.com", "sp ace@example.com"):
        with pytest.raises(ValueError):
            normalize_email(bad)


async def test_signup_and_login(client: httpx.AsyncClient):
    uid = await _signup(client, "Ann@Example.com")

    dup = await client.post(
        "/api/auth/signup",
        headers=SITE,
        json={"email": "ann@example.com", "password": "another-password"},
    )
    assert dup.status_code == 409

    short = await client.post(
        "/api/auth/signup", headers=SITE, json={"email": "b@example.com", "password": "short"}
    )
    assert short.status_code == 422

    ok = await client.post(
        "/api/auth/login",
        headers=SITE,
        json={"email": "ANN@example.com", "password": "hunter2hunter2"},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "id": uid,
        "email": "ann@example.com",
        "name": None,
        "is_admin": False,
    }

    for body in (
        {"email": "ann@example.com", "password": "wrong-password"},
        {"email": "nobody@example.com", "password": "hunter2hunter2"},
    ):
        resp = await client.post("/api/auth/login", headers=SITE, json=body)
        assert resp.status_code == 401
        assert resp.json()["detail"] == "wrong email or password"

    me = await client.get("/api/auth/me", headers=as_user(uid))
    assert me.json()["email"] == "ann@example.com"


async def test_auth_endpoints_need_the_site_token(client: httpx.AsyncClient):
    body = {"email": "c@example.com", "password": "hunter2hunter2"}
    assert (await client.post("/api/auth/signup", json=body)).status_code == 401
    assert (await client.post("/api/auth/login", json=body)).status_code == 401


async def test_each_user_sees_only_their_own_portfolio(client: httpx.AsyncClient):
    ann = await _signup(client, "ann@example.com")
    bob = await _signup(client, "bob@example.com")

    # Both may watch the same ticker.
    for uid in (ann, bob):
        resp = await client.post(
            "/api/hub/watchlist", headers=as_user(uid), json={"ticker": "AAPL"}
        )
        assert resp.status_code == 201
    await client.post("/api/hub/watchlist", headers=as_user(ann), json={"ticker": "MSFT"})
    lot = (
        await client.post(
            "/api/hub/holdings",
            headers=as_user(ann),
            json={"ticker": "MSFT", "shares": 3, "avg_cost": 100},
        )
    ).json()

    def tickers(resp: httpx.Response) -> list[str]:
        return [i["ticker"] for i in resp.json()["items"]]

    assert tickers(await client.get("/api/hub/watchlist", headers=as_user(ann))) == ["AAPL", "MSFT"]
    assert tickers(await client.get("/api/hub/watchlist", headers=as_user(bob))) == ["AAPL"]
    assert tickers(await client.get("/api/hub/holdings", headers=as_user(bob))) == []
    assert (await client.get("/api/hub/tracked", headers=as_user(bob))).json() == {
        "watchlist": ["AAPL"],
        "holdings": [],
    }
    sec = (await client.get("/api/hub/securities/MSFT", headers=as_user(bob))).json()
    assert sec["watched"] is False and sec["shares_held"] == 0
    sec = (await client.get("/api/hub/securities/MSFT", headers=as_user(ann))).json()
    assert sec["watched"] is True and sec["shares_held"] == 3

    # Bob can neither edit nor delete Ann's lot, nor unwatch her tickers.
    path = f"/api/hub/holdings/{lot['id']}"
    assert (await client.patch(path, headers=as_user(bob), json={"shares": 1})).status_code == 404
    assert (await client.delete(path, headers=as_user(bob))).status_code == 404
    assert (await client.delete("/api/hub/watchlist/MSFT", headers=as_user(bob))).status_code == 404
    assert (await client.delete("/api/hub/watchlist/AAPL", headers=as_user(bob))).status_code == 200
    assert tickers(await client.get("/api/hub/watchlist", headers=as_user(ann))) == ["AAPL", "MSFT"]
    assert tickers(await client.get("/api/hub/holdings", headers=as_user(ann))) == ["MSFT"]

    # The single-user portfolio (no X-User-Id) is a third, separate one.
    assert tickers(await client.get("/api/hub/watchlist", headers=SITE)) == []


async def test_user_id_is_trusted_only_with_the_site_token(client: httpx.AsyncClient):
    ann = await _signup(client, "ann@example.com")
    await client.post("/api/hub/watchlist", headers=as_user(ann), json={"ticker": "AAPL"})

    forged = {"X-User-Id": str(ann)}
    assert (await client.get("/api/hub/watchlist", headers=forged)).status_code == 401
    assert (await client.get("/api/hub/portfolio", headers=forged)).status_code == 401
    assert (await client.get("/api/hub/tracked", headers=forged)).json()["watchlist"] == []

    assert (await client.get("/api/hub/watchlist", headers=as_user(99999))).status_code == 401
    bad = {**SITE, "X-User-Id": "ann"}
    assert (await client.get("/api/hub/watchlist", headers=bad)).status_code == 401


async def _make_admin(db: Database, user_id: int) -> None:
    from archiver.storage.models import User

    async with db.session() as session, session.begin():
        (await session.get(User, user_id)).is_admin = True


async def test_account_endpoint(client: httpx.AsyncClient):
    uid = await _signup(client, "ann@example.com")
    me = await client.get("/api/account", headers=as_user(uid))
    assert me.status_code == 200
    assert me.json()["email"] == "ann@example.com" and me.json()["is_admin"] is False
    assert (await client.get("/api/account", headers=SITE)).status_code == 401
    assert (await client.get("/api/account", headers={"X-User-Id": str(uid)})).status_code == 401


async def test_admin_lists_and_deletes_users(client: httpx.AsyncClient, db: Database):
    admin = await _signup(client, "admin@example.com")
    bob = await _signup(client, "bob@example.com")
    await _make_admin(db, admin)
    await client.post("/api/hub/watchlist", headers=as_user(bob), json={"ticker": "AAPL"})
    await client.post(
        "/api/hub/holdings",
        headers=as_user(bob),
        json={"ticker": "AAPL", "shares": 1, "avg_cost": 1},
    )

    # Only admins may look or delete.
    assert (await client.get("/api/admin/users", headers=as_user(bob))).status_code == 403
    assert (
        await client.delete(f"/api/admin/users/{admin}", headers=as_user(bob))
    ).status_code == 403
    assert (await client.get("/api/admin/users", headers=SITE)).status_code == 401

    users = (await client.get("/api/admin/users", headers=as_user(admin))).json()["items"]
    assert [u["email"] for u in users] == ["admin@example.com", "bob@example.com"]
    assert users[0]["is_admin"] is True
    assert (users[1]["watchlist"], users[1]["holdings"]) == (1, 1)
    assert "password_hash" not in users[1]

    # Not themselves, and a missing account is a 404.
    assert (
        await client.delete(f"/api/admin/users/{admin}", headers=as_user(admin))
    ).status_code == 400
    assert (
        await client.delete("/api/admin/users/99999", headers=as_user(admin))
    ).status_code == 404

    assert (
        await client.delete(f"/api/admin/users/{bob}", headers=as_user(admin))
    ).status_code == 200
    users = (await client.get("/api/admin/users", headers=as_user(admin))).json()["items"]
    assert [u["email"] for u in users] == ["admin@example.com"]
    # Bob's rows went with him, and his session no longer works.
    from sqlalchemy import func, select

    from archiver.storage.models import Holding, WatchlistItem

    async with db.session() as session:
        assert await session.scalar(select(func.count()).select_from(WatchlistItem)) == 0
        assert await session.scalar(select(func.count()).select_from(Holding)) == 0
    assert (await client.get("/api/hub/watchlist", headers=as_user(bob))).status_code == 401
