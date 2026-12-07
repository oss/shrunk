"""Guest access is scoped to the organization that granted it and never erases independent roles."""

import pytest
from bson import ObjectId

from shrunk.client.orgs_async import _change_member, add_guest, delete_organization
from shrunk.client.users import user_document
from tests.helpers import run_database_operation

ORG = ObjectId("665200000000000000000301")


def seed(db, netid="newguest", roles=None):
    db.db.organizations.insert_one(
        {"_id": ORG, "name": "Scoped", "deleted": False, "members": [{"netid": "alice", "role": "admin"}]}
    )
    if roles is not None:
        db.db.users.insert_one({"netid": netid, "roles": roles})


def roles_of(db, netid="newguest"):
    return db.db.users.find_one({"netid": netid})["roles"]


def test_new_guest_grant_records_issuing_organization(db):
    seed(db)
    assert run_database_operation(db, add_guest, ORG, "newguest", "alice")
    (grant,) = roles_of(db)
    assert (grant["role"], grant["organization_id"], grant["granted_by"]) == ("guest", ORG, "alice")


@pytest.mark.parametrize("delete_org", [False, True])
def test_removal_revokes_only_the_scoped_grant(db, delete_org):
    seed(db)
    run_database_operation(db, add_guest, ORG, "newguest", "alice")
    db.db.users.update_one({"netid": "newguest"}, {"$push": {"roles": {"role": "whitelisted", "granted_by": "system"}}})
    if delete_org:
        assert run_database_operation(db, delete_organization, ORG, "alice")
    else:
        assert run_database_operation(db, _change_member, ORG, "newguest", None)
    assert [role["role"] for role in roles_of(db)] == ["whitelisted"]


def test_removal_preserves_unscoped_guest_and_other_roles(db):
    seed(db, "victim", user_document("victim", ["admin", "blacklisted", "guest"])["roles"])
    unscoped = roles_of(db, "victim")
    run_database_operation(db, add_guest, ORG, "victim", "alice")
    assert roles_of(db, "victim") == unscoped
    assert run_database_operation(db, _change_member, ORG, "victim", None)
    assert roles_of(db, "victim") == unscoped


def test_org_deletion_revokes_scoped_grant_after_member_role_change(db):
    seed(db)
    run_database_operation(db, add_guest, ORG, "newguest", "alice")
    assert run_database_operation(db, _change_member, ORG, "newguest", "member")
    assert roles_of(db) == []
    assert run_database_operation(db, delete_organization, ORG, "alice")
    assert roles_of(db) == []
