"""Missing-token errors and idempotent revocation metadata on both clients."""

from bson import ObjectId
from tests.helpers import run_database_operation
import pytest

from shrunk.client.access_tokens_async import delete_token
from shrunk.client.exceptions import NoSuchObjectException


def revoke(db, identifier, actor):
    run_database_operation(db, delete_token, identifier, actor)


def test_missing_token_is_an_explicit_domain_failure(db):
    with pytest.raises(NoSuchObjectException):
        revoke(db, ObjectId(), "admin")


def test_repeated_revocation_retains_first_deletion_metadata(db):
    identifier = db.db.access_tokens.insert_one({"deleted": False}).inserted_id
    revoke(db, identifier, "first-admin")
    original = db.db.access_tokens.find_one({"_id": identifier})
    assert original["deleted"] is True
    assert original["deleted_by"] == "first-admin"
    revoke(db, identifier, "second-admin")
    assert db.db.access_tokens.find_one({"_id": identifier}) == original
