"""D08 correction: safe parsing retains the existing public authentication envelope."""

import pytest
from shrunk.auth import bearer_token


@pytest.mark.parametrize(
    ("header", "token"),
    [
        ("Bearer valid", "valid"),
        ("Bearer   valid", "valid"),
        ("Bearer ", None),
        ("Bearer   ", None),
        ("Bearer valid extra", None),
        ("Bearer", None),
        ("bearer valid", None),
        ("Basic valid", None),
    ],
)
def test_bearer_parser(header, token):
    assert bearer_token(header) == token


@pytest.mark.parametrize(
    ("header", "code"),
    [
        (None, "MISSING_AUTHORIZATION"),
        ("", "MISSING_AUTHORIZATION"),
        (" ", "INVALID_AUTHORIZATION_FORMAT"),
        ("Bearer", "INVALID_AUTHORIZATION_FORMAT"),
        ("Basic invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("bearer invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("Bearer ", "INVALID_TOKEN"),
        ("Bearer   ", "INVALID_TOKEN"),
        ("Bearer invalid", "INVALID_TOKEN"),
        ("Bearer invalid extra", "INVALID_TOKEN"),
    ],
)
def test_public_token_errors(client, header, code):
    reply = client.get("/api/v1/users", headers={} if header is None else {"Authorization": header})
    assert reply.status_code == 401
    assert reply.json()["error"]["code"] == code
    assert "details" in reply.json()["error"]


def test_native_verification_keeps_hash_work_off_event_loop(db, monkeypatch):
    import asyncio
    import threading
    from argon2 import PasswordHasher
    from pymongo import AsyncMongoClient
    from shrunk.settings import get_settings
    from shrunk.client.access_tokens_async import verify_token

    db.db.access_tokens.insert_one({"lookup_key": "thread-test", "deleted": False, "hashed_token": "test-hash"})
    loop_thread = threading.get_ident()
    workers = []

    def verify(_self, hashed, secret):
        assert (hashed, secret) == ("test-hash", "secret")
        workers.append(threading.get_ident())
        return True

    monkeypatch.setattr(PasswordHasher, "verify", verify)

    async def check():
        client = AsyncMongoClient(**get_settings().mongo_options())
        try:
            assert await verify_token(client[db.db.name], "thread-test.secret") is not None
        finally:
            await client.close()

    asyncio.run(check())
    assert workers
    assert all(worker != loop_thread for worker in workers)
