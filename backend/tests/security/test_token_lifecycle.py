"""Token use ends on expiry, disablement, revocation, or lost owner authority."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bson import ObjectId
import pytest
from starlette.requests import Request
from shrunk.api.dependencies import current_token
from shrunk.api_errors import ApiProblem
from shrunk.client.access_tokens_async import verify_token


@pytest.mark.parametrize(
    ("expiry", "valid"),
    [
        (None, True),
        (datetime.now(timezone.utc) + timedelta(days=1), True),
        (datetime.now(timezone.utc) - timedelta(seconds=1), False),
        ("invalid", False),
    ],
)
def test_expiry_checked_before_token_use(monkeypatch, expiry, valid):
    from argon2 import PasswordHasher

    monkeypatch.setattr(PasswordHasher, "verify", lambda *_args: True)
    record = {"_id": ObjectId(), "hashed_token": "hash", "expires_at": expiry}
    collection = SimpleNamespace(find_one=AsyncMock(return_value=record))
    result = asyncio.run(verify_token(SimpleNamespace(access_tokens=collection), "key.secret"))
    assert (result is not None) is valid
    assert collection.find_one.call_args_list[0].args[0] == {
        "lookup_key": "key",
        "deleted": False,
        "disabled": {"$ne": True},
    }


@pytest.mark.parametrize("transition", ["revoked", "disabled", "rotated", "expired"])
def test_token_changes_during_hash_verification_are_rechecked(monkeypatch, transition):
    from shrunk.client import access_tokens_async

    record = {"_id": ObjectId(), "hashed_token": "hash", "expires_at": datetime.now(timezone.utc) + timedelta(days=1)}
    current = (
        {**record, "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)} if transition == "expired" else None
    )
    collection = SimpleNamespace(find_one=AsyncMock(side_effect=[record, current]))
    monkeypatch.setattr(access_tokens_async, "run_in_threadpool", AsyncMock(return_value=True))
    result = asyncio.run(verify_token(SimpleNamespace(access_tokens=collection), "key.secret"))
    assert result is None
    assert collection.find_one.call_args.args[0] == {
        "_id": record["_id"],
        "lookup_key": "key",
        "hashed_token": "hash",
        "deleted": False,
        "disabled": {"$ne": True},
    }


@pytest.mark.parametrize(
    "change",
    [
        {"deleted": True},
        {"disabled": True},
        {"hashed_token": "rotated"},
        {"expires_at": datetime(2000, 1, 1, tzinfo=timezone.utc)},
    ],
)
def test_token_transition_during_hash_is_rejected_by_database(db, monkeypatch, change):
    from pymongo import AsyncMongoClient
    from shrunk.client import access_tokens_async

    identifier = db.db.access_tokens.insert_one(
        {"lookup_key": "race", "hashed_token": "hash", "deleted": False}
    ).inserted_id

    async def exercise():
        async with AsyncMongoClient(**db.settings.mongo_options()) as client:
            native = client[db.db.name]

            async def verify_while_changed(*_args):
                await native.access_tokens.update_one({"_id": identifier}, {"$set": change})
                return True

            monkeypatch.setattr(access_tokens_async, "run_in_threadpool", verify_while_changed)
            assert await verify_token(native, "race.secret") is None

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("kind", "active"), [("org", True), ("org", False), ("netid", True), ("netid", False), ("other", False)]
)
def test_owner_authority_is_checked_on_every_request(monkeypatch, kind, active):
    from shrunk.api import dependencies

    owner = {"type": kind, "_id": ObjectId() if kind == "org" else "admin"}
    monkeypatch.setattr(
        dependencies,
        "verify_token",
        AsyncMock(return_value={"owner": owner, "created_by": "admin", "permissions": ["read:links"]}),
    )
    db = SimpleNamespace(
        organizations=SimpleNamespace(find_one=AsyncMock(return_value={} if active else None)),
        users=SimpleNamespace(find_one=AsyncMock(return_value={} if active else None)),
    )
    req = Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=SimpleNamespace(db=db)),
            "method": "GET",
            "path": "/api/v1/links",
            "headers": [(b"authorization", b"Bearer key.secret")],
            "query_string": b"",
        }
    )
    if active:
        assert asyncio.run(current_token(req, "read:links")) == owner
    else:
        with pytest.raises(ApiProblem) as error:
            asyncio.run(current_token(req, "read:links"))
        assert error.value.status_code == 401


@pytest.mark.parametrize("days", [1, 90])
def test_token_creation_uses_configured_lifetime(days):
    from unittest.mock import Mock
    from shrunk.client.access_token import create_token_document

    _, document = create_token_document(
        {"type": "org", "_id": ObjectId()}, "Token", "Description", "admin", ["read:links"], Mock(), days
    )
    assert document["expires_at"] - document["created_date"] == timedelta(days=days)
