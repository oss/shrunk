"""Organization membership and concurrent update invariants."""

from concurrent.futures import ThreadPoolExecutor
from bson import ObjectId
import pytest
from shrunk.client.exceptions import LastOrganizationAdmin, GuestMembershipConflict
from shrunk.client.orgs_async import _change_member, add_guest, create_member, create_organization
from shrunk.client.users import user_document
from shrunk.client.orgs import org_visit_pipeline, org_geoip_pipeline
from tests.helpers import run_database_operation

ORG = ObjectId("665200000000000000000201")


def seed(db, members):
    db.db.organizations.insert_one({"_id": ORG, "name": "TestOrg", "deleted": False, "members": members})


@pytest.mark.parametrize("actor", ["user", "guest", "admin", "facstaff", "power"])
def test_rename_management_permissions_and_updated_response(client, db, actor):
    seed(
        db,
        [
            {"netid": "DEV_FACSTAFF", "role": "admin"},
            {"netid": "DEV_USER", "role": "member"},
            {"netid": "DEV_GUEST", "role": "guest"},
        ],
    )
    client.post(f"/api/core/devlogins/{actor}")
    response = client.put(f"/api/core/org/{ORG}/rename/Renamed")
    assert response.status_code == (200 if actor in ["admin", "facstaff"] else 403)
    if response.status_code == 200:
        assert response.json()["name"] == "Renamed"


@pytest.mark.parametrize("role", [None, "member", "guest"])
def test_last_admin_change_never_written(db, role):
    seed(db, [{"netid": "DEV_ADMIN", "role": "admin"}])
    with pytest.raises(LastOrganizationAdmin):
        run_database_operation(db, _change_member, ORG, "DEV_ADMIN", role)
    assert sum(member["role"] == "admin" for member in db.db.organizations.find_one({"_id": ORG})["members"]) == 1


def test_concurrent_admin_removals_leave_one(db):
    seed(db, [{"netid": "one", "role": "admin"}, {"netid": "two", "role": "admin"}])

    def remove(netid):
        try:
            return run_database_operation(db, _change_member, ORG, netid, None)
        except LastOrganizationAdmin:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(remove, ["one", "two"])) == [False, True]
    assert sum(member["role"] == "admin" for member in db.db.organizations.find_one({"_id": ORG})["members"]) == 1


def test_guest_add_by_org_admin_and_removal_preserve_manual_roles(client, db):
    seed(db, [{"netid": "DEV_FACSTAFF", "role": "admin"}])
    db.db.users.insert_one(user_document("DEV_EXISTING", ["guest", "whitelisted"]))
    original = db.db.users.find_one({"netid": "DEV_EXISTING"})["roles"]
    client.post("/api/core/devlogins/facstaff")
    assert client.put(f"/api/core/org/{ORG}/guest/DEV_EXISTING").status_code == 204
    assert db.db.users.find_one({"netid": "DEV_EXISTING"})["roles"] == original
    assert client.put(f"/api/core/org/{ORG}/member/DEV_EXISTING").status_code == 204
    assert client.delete(f"/api/core/org/{ORG}/member/DEV_EXISTING").status_code == 204
    # The guest role was granted independently of this organization, so removal must not revoke it.
    assert db.db.users.find_one({"netid": "DEV_EXISTING"})["roles"] == original


def test_concurrent_guest_adds_allow_one_org(db):
    seed(db, [{"netid": "manager", "role": "admin"}])
    other = ObjectId("665200000000000000000203")
    db.db.organizations.insert_one({"_id": other, "name": "Other", "deleted": False, "members": []})

    def add(org):
        try:
            return run_database_operation(db, add_guest, org, "DEV_NEW_GUEST", "manager")
        except GuestMembershipConflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(add, [ORG, other])) == [False, True]
    assert db.db.organizations.count_documents({"members.netid": "DEV_NEW_GUEST"}) == 1
    assert [role["role"] for role in db.db.users.find_one({"netid": "DEV_NEW_GUEST"})["roles"]] == ["guest"]


def test_empty_patch_is_noop(client, db):
    seed(db, [{"netid": "DEV_ADMIN", "role": "admin"}])
    client.post("/api/core/devlogins/admin")
    assert client.patch(f"/api/core/org/{ORG}/member/DEV_ADMIN", json={}).status_code == 204
    assert sum(member["role"] == "admin" for member in db.db.organizations.find_one({"_id": ORG})["members"]) == 1


def test_org_analytics_match_modern_and_legacy_member_ownership(db):
    seed(db, [{"netid": "member", "role": "member"}])
    ids = [ObjectId(f"66520000000000000000021{i}") for i in range(4)]
    db.db.urls.insert_many(
        [
            {"_id": ids[0], "owner": {"type": "netid", "_id": "member"}, "visits": 4, "unique_visits": 2},
            {"_id": ids[1], "netid": "member", "visits": 3, "unique_visits": 1},
            {"_id": ids[2], "netid": "member", "owner": {"type": "netid", "_id": "someoneelse"}, "visits": 99},
            {"_id": ids[3], "owner": {"type": "org", "_id": ORG}, "netid": "member", "visits": 99},
        ]
    )
    db.db.visits.insert_many(
        [
            {"link_id": ids[0], "country_code": "US", "state_code": "NJ"},
            {"link_id": ids[1], "country_code": "CA"},
            {"link_id": ids[2], "country_code": "XX"},
        ]
    )
    assert list(db.db.organizations.aggregate(org_visit_pipeline(ORG))) == [
        {"netid": "member", "total_visits": 7, "unique_visits": 3}
    ]
    geoip = list(db.db.organizations.aggregate(org_geoip_pipeline(ORG)))[0]
    assert geoip["us"] == [{"code": "NJ", "value": 1}]
    assert sorted(geoip["world"], key=lambda row: row["code"]) == [
        {"code": "CA", "value": 1},
        {"code": "US", "value": 1},
    ]


def test_concurrent_member_admission_and_guest_grant_keep_guest_exclusive(db):
    """Ordinary admission reads the guest role; a concurrent guest grant elsewhere must not slip past it."""
    seed(db, [{"netid": "manager", "role": "admin"}])
    other = ObjectId("665200000000000000000204")
    db.db.organizations.insert_one({"_id": other, "name": "Other", "deleted": False, "members": []})
    db.db.users.insert_one(user_document("DEV_RACE", []))

    def admit():
        return run_database_operation(db, create_member, ORG, "DEV_RACE")

    def grant():
        try:
            return run_database_operation(db, add_guest, other, "DEV_RACE", "manager")
        except GuestMembershipConflict:
            return False

    for _ in range(10):
        db.db.organizations.update_many({}, {"$pull": {"members": {"netid": "DEV_RACE"}}})
        db.db.users.update_one({"netid": "DEV_RACE"}, {"$pull": {"roles": {"role": "guest"}}})
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(admit), pool.submit(grant)]
            for future in futures:
                try:
                    future.result()
                except GuestMembershipConflict:
                    pass
        memberships = db.db.organizations.count_documents({"members.netid": "DEV_RACE", "deleted": False})
        is_guest = db.db.users.count_documents({"netid": "DEV_RACE", "roles.role": "guest"}) == 1
        assert memberships <= 1 or not is_guest


def test_org_creation_includes_first_admin_in_one_write(db):
    org_id = run_database_operation(db, create_organization, "Atomic", "DEV_OWNER")
    members = db.db.organizations.find_one({"_id": org_id})["members"]
    assert [(member["netid"], member["role"]) for member in members] == [("DEV_OWNER", "admin")]


def _active_orgs(db, netid):
    return db.db.organizations.count_documents({"members.netid": netid, "deleted": False})


@pytest.mark.parametrize("roles", [["guest"], ["guest", "facstaff"]])
def test_org_creation_enforces_guest_exclusivity_except_facstaff(db, roles):
    seed(db, [{"netid": "DEV_MIXED", "role": "guest"}])
    db.db.users.insert_one(user_document("DEV_MIXED", roles))
    if "facstaff" in roles:
        run_database_operation(db, create_organization, "Second", "DEV_MIXED")
        assert _active_orgs(db, "DEV_MIXED") == 2
    else:
        with pytest.raises(GuestMembershipConflict):
            run_database_operation(db, create_organization, "Second", "DEV_MIXED")
        assert db.db.organizations.count_documents({"name": "Second"}) == 0


def test_concurrent_org_creation_by_guest_only_admin_allows_one(db):
    db.db.users.insert_one(user_document("DEV_GUEST_ADMIN", ["guest"]))

    def create(name):
        try:
            return run_database_operation(db, create_organization, name, "DEV_GUEST_ADMIN")
        except GuestMembershipConflict:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        created = [org for org in pool.map(create, [f"Race{i}" for i in range(4)]) if org]
    assert len(created) == 1
    assert _active_orgs(db, "DEV_GUEST_ADMIN") == 1


@pytest.mark.parametrize("roles", [["guest"], ["guest", "facstaff"]])
def test_member_and_guest_writers_exempt_only_facstaff(db, roles):
    seed(db, [{"netid": "manager", "role": "admin"}, {"netid": "DEV_MIXED", "role": "member"}])
    other = ObjectId("665200000000000000000205")
    db.db.organizations.insert_one({"_id": other, "name": "Other", "deleted": False, "members": []})
    db.db.users.insert_one(user_document("DEV_MIXED", roles))
    if "facstaff" in roles:
        assert run_database_operation(db, create_member, other, "DEV_MIXED")
        member = db.db.organizations.find_one({"_id": other})["members"][0]
        assert member["role"] == "member"
        third = ObjectId("665200000000000000000206")
        db.db.organizations.insert_one({"_id": third, "name": "Third", "deleted": False, "members": []})
        assert run_database_operation(db, add_guest, third, "DEV_MIXED", "manager")
        assert _active_orgs(db, "DEV_MIXED") == 3
    else:
        with pytest.raises(GuestMembershipConflict):
            run_database_operation(db, create_member, other, "DEV_MIXED")
        with pytest.raises(GuestMembershipConflict):
            run_database_operation(db, add_guest, other, "DEV_MIXED", "manager")
        assert _active_orgs(db, "DEV_MIXED") == 1


@pytest.mark.parametrize(("roles", "status"), [([], 409), (["facstaff"], 204)])
def test_site_admin_guest_grant_enforces_exclusivity_except_facstaff(client, db, roles, status):
    seed(db, [{"netid": "DEV_TWO_ORGS", "role": "member"}])
    db.db.organizations.insert_one(
        {"name": "Second", "deleted": False, "members": [{"netid": "DEV_TWO_ORGS", "role": "member"}]}
    )
    db.db.users.insert_one(user_document("DEV_TWO_ORGS", roles))
    client.post("/api/core/devlogins/admin")
    response = client.patch("/api/core/user/roles", json={"netid": "DEV_TWO_ORGS", "role": "guest"})
    assert response.status_code == status, response.text
    has_guest = db.db.users.count_documents({"netid": "DEV_TWO_ORGS", "roles.role": "guest"}) == 1
    assert has_guest is (status == 204)
    if status == 409:
        assert response.json()["error"]["code"] == "GUEST_MEMBERSHIP_CONFLICT"
