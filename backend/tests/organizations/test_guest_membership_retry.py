"""Native guest membership retries duplicate-key transaction conflicts."""

import asyncio
from types import SimpleNamespace

import pymongo.errors
import pytest
from bson import ObjectId

from shrunk.client.orgs_async import add_guest


def test_guest_membership_retries_duplicate_key_conflicts():
    class Session:
        def __init__(self, always_duplicate=False):
            self.calls = 0
            self.always_duplicate = always_duplicate

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def with_transaction(self, *_args, **_kwargs):
            self.calls += 1
            if self.always_duplicate or self.calls == 1:
                raise pymongo.errors.DuplicateKeyError("concurrent upsert")
            return True

    session = Session()
    database = SimpleNamespace(client=SimpleNamespace(start_session=lambda: session))
    assert asyncio.run(add_guest(database, ObjectId(), "DEV_GUEST", "manager"))
    assert session.calls == 2

    session = Session(always_duplicate=True)
    database.client.start_session = lambda: session
    with pytest.raises(pymongo.errors.DuplicateKeyError):
        asyncio.run(add_guest(database, ObjectId(), "DEV_GUEST", "manager"))
    assert session.calls == 3
