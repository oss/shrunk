"""POST /api/v1/organizations goes through the route and creates the org with its first admin."""

from bson import ObjectId

from shrunk.client.access_tokens_async import create_token
from shrunk.client.users import user_document
from tests.helpers import run_database_operation


def test_super_token_creates_organization_with_admin_and_rejects_duplicate(client, db):
    db.db.users.insert_one(user_document("DEV_OWNER", "facstaff"))
    db.db.users.insert_one(user_document("DEV_ADMIN", "admin"))
    token = run_database_operation(
        db, create_token, {"type": "netid", "_id": "DEV_ADMIN"}, "t", "d", "DEV_ADMIN", ["create:organizations"]
    )
    headers = {"Authorization": f"Bearer {token}"}
    body = {"name": "Route Org", "owner_netid": "DEV_OWNER"}

    created = client.post("/api/v1/organizations", json=body, headers=headers)
    assert created.status_code == 201, created.text
    org = db.db.organizations.find_one({"_id": ObjectId(created.json()["organization"]["_id"])})
    assert [(member["netid"], member["role"]) for member in org["members"]] == [("DEV_OWNER", "admin")]

    # No preliminary lookup: the duplicate reaches the unique index, as a concurrent creation would.
    duplicate = client.post("/api/v1/organizations", json=body, headers=headers)
    assert duplicate.status_code == 409, duplicate.text
    assert "INVALID_NAME" in duplicate.text
    assert db.db.organizations.count_documents({"name": "Route Org"}) == 1
