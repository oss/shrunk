"""Security review state changes preserve their transaction guarantees."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pymongo.errors import OperationFailure
import pytest
from shrunk.client.security_async import promote_link, reject_link, review_link
from tests.helpers import run_database_operation
from shrunk.http import registered_route_paths
from pymongo.asynchronous.collection import AsyncCollection
from shrunk.client.exceptions import InvalidStateChange, NoSuchObjectException
from tests.helpers import pending_security_link as pending


def test_missing_during_review_is_not_success(db, monkeypatch):
    identifier, _before = pending(db)
    collection_type = AsyncCollection
    update = collection_type.update_one

    async def delete_then_update(collection, query, *args, **kwargs):
        if collection.name == "unsafe_links" and query.get("_id") == identifier:
            await collection.delete_one({"_id": identifier})
        return await update(collection, query, *args, **kwargs)

    monkeypatch.setattr(collection_type, "update_one", delete_then_update)
    with pytest.raises(NoSuchObjectException):
        run_database_operation(db, review_link, identifier, "DEV_ADMIN", "denied")


@pytest.mark.parametrize("second", ["promote", "reject"])
def test_concurrent_review_has_one_winner(app, db, second):
    identifier, _before = pending(db)
    barrier = Barrier(2)

    def review(action):
        barrier.wait(timeout=10)
        try:
            if action == "promote":
                run_database_operation(
                    db,
                    promote_link,
                    "DEV_ADMIN",
                    identifier,
                    db.settings,
                    app.state.logger,
                    route_paths=registered_route_paths(app),
                )
            else:
                run_database_operation(db, reject_link, "DEV_ADMIN", identifier)
            return action
        except InvalidStateChange:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(review, ["promote", second]))
    assert results.count("conflict") == 1
    row = db.db.unsafe_links.find_one({"_id": identifier})
    assert row["status"] in ("approved", "denied")
    assert len(row["security_update_history"]) == 1
    assert db.db.urls.count_documents({}) == (row["status"] == "approved")
