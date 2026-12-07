from tests.helpers import run_database_operation
from shrunk.client.links_async import resolve_access_request

"""D12: failed rendering/writes cannot grant or resolve a request partially."""

from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from jinja2 import TemplateNotFound
from pymongo.errors import OperationFailure
import pytest
from shrunk.client.exceptions import NoSuchObjectException
from tests.helpers import ACCESS_REQUEST_TOKEN as TOKEN, pending_access


@pytest.mark.parametrize("action", ["accept", "deny"])
def test_render_failure_leaves_request_unmodified(client, db, monkeypatch, action):
    identifier = pending_access(db)
    db.db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    from shrunk.api import requests as module

    def unavailable_template(*_args, **_kwargs):
        raise TemplateNotFound("access_request_resolved.html")

    monkeypatch.setattr(module, "access_request_page", unavailable_template)
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    before_link = db.db.urls.find_one({"_id": identifier})
    assert client.post("/api/core/devlogins/admin").status_code == 200
    path = f"/api/core/access_request/{TOKEN.hex()}/{action}"
    confirmation = client.get(path)
    assert confirmation.status_code == 200
    from re import search

    csrf = search(r'name="csrf" value="([^"]+)"', confirmation.text).group(1)
    response = client.post(path, data={"csrf": csrf})
    assert response.status_code == 500
    after = db.db.access_requests.find_one({"token": TOKEN})
    assert after == before_request
    assert db.db.urls.find_one({"_id": identifier}) == before_link


def test_resolution_write_failure_does_not_leave_granted_access(app, db):
    identifier = pending_access(db)
    before_link = db.db.urls.find_one({"_id": identifier})
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    db.db.command({"collMod": "access_requests", "validator": {"state": "pending"}})
    try:
        with pytest.raises(OperationFailure):
            run_database_operation(db, resolve_access_request, TOKEN, True)
        assert db.db.access_requests.find_one({"token": TOKEN}) == before_request
        after = db.db.urls.find_one({"_id": identifier})
        assert after == before_link
    finally:
        db.db.command({"collMod": "access_requests", "validator": {}})


def test_acl_write_failure_rolls_back_resolution(app, db):
    identifier = pending_access(db)
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    before_link = db.db.urls.find_one({"_id": identifier})
    db.db.command({"collMod": "urls", "validator": {"editors": {"$size": 0}}})
    try:
        with pytest.raises(OperationFailure):
            run_database_operation(db, resolve_access_request, TOKEN, True)
        assert db.db.access_requests.find_one({"token": TOKEN}) == before_request
        assert db.db.urls.find_one({"_id": identifier}) == before_link
    finally:
        db.db.command({"collMod": "urls", "validator": {}})


def test_missing_link_is_not_accepted(app, db):
    identifier = pending_access(db)
    db.db.urls.delete_one({"_id": identifier})
    before = db.db.access_requests.find_one({"token": TOKEN})
    with pytest.raises(NoSuchObjectException):
        run_database_operation(db, resolve_access_request, TOKEN, True)
    assert db.db.access_requests.find_one({"token": TOKEN}) == before


@pytest.mark.parametrize("state", ["accepted", "denied", "expired"])
def test_resolved_requests_remain_unchanged(app, db, state):
    identifier = pending_access(db)
    db.db.access_requests.update_one({"token": TOKEN}, {"$set": {"state": state}})
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    before_link = db.db.urls.find_one({"_id": identifier})
    run_database_operation(db, resolve_access_request, TOKEN, True)
    run_database_operation(db, resolve_access_request, TOKEN, False)
    assert db.db.access_requests.find_one({"token": TOKEN}) == before_request
    assert db.db.urls.find_one({"_id": identifier}) == before_link


def test_concurrent_accept_and_deny_keep_acl_and_state_consistent(app, db):
    identifier = pending_access(db)
    barrier = Barrier(2)

    def resolve(accepted):
        barrier.wait(timeout=10)
        if accepted:
            run_database_operation(db, resolve_access_request, TOKEN, True)
        else:
            run_database_operation(db, resolve_access_request, TOKEN, False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(resolve, [True, False]))
    row = db.db.access_requests.find_one({"token": TOKEN})
    link = db.db.urls.find_one({"_id": identifier})
    assert row["state"] in ("accepted", "denied")
    assert isinstance(row["resolved_at"], datetime)
    expected = [{"type": "netid", "_id": "DEV_REQUESTER"}] if row["state"] == "accepted" else []
    assert link["viewers"] == expected
    assert link["editors"] == expected


def test_resolution_template_is_complete_and_escapes_message():
    from shrunk.util.pages import access_request_page

    page = access_request_page("<script>bad</script>", False)
    assert "<!DOCTYPE html>" in page
    assert "&lt;script&gt;bad&lt;/script&gt;" in page
    assert "<script>" not in page
    assert "Return to Go" in page
    assert "development instance" not in page
    assert "development instance" in access_request_page("Resolved", True)


def test_confirmation_page_posts_and_escapes_token():
    from shrunk.util.pages import access_request_confirmation_page

    page = access_request_confirmation_page(False, '"><script>x</script>')
    assert '<form method="post">' in page
    assert "<script>" not in page
    assert 'value="&quot;&gt;&lt;script&gt;x&lt;/script&gt;"' in page
    assert "Deny access" in page
    assert "Grant access" in access_request_confirmation_page(True, "t")


def test_existing_acl_identity_is_not_added_twice(app, db):
    identifier = pending_access(db)
    entry = {"type": "netid", "_id": "DEV_REQUESTER", "metadata": "retain"}
    db.db.urls.update_one({"_id": identifier}, {"$set": {"editors": [entry], "viewers": [entry]}})
    run_database_operation(db, resolve_access_request, TOKEN, True)
    link = db.db.urls.find_one({"_id": identifier})
    assert link["editors"][0] == entry
    assert link["viewers"][0] == entry
    assert len(link["editors"]) == 1
    assert len(link["viewers"]) == 1
