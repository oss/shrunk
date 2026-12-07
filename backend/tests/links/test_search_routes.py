"""Complete search operations characterized before native migration."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, LINK  # noqa: F401
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

PATH = "/api/core/search"
IDS = {
    name: ObjectId(f"6653000000000000000000{i:02d}")
    for i, name in enumerate(
        [
            "own",
            "shared",
            "private",
            "org-owned",
            "org-shared",
            "deleted-membership",
            "who",
            "pixel",
            "expired",
            "deleted",
        ],
        1,
    )
}
DELETED_ORG = ObjectId("665200000000000000000303")


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def query(**changes):
    return {
        "set": [{"set": "user"}],
        "show_expired_links": False,
        "show_deleted_links": False,
        "sort": {"key": "created_time", "order": "ascending"},
        "show_type": "links",
        **changes,
    }


def seed_search(subjects):
    seed_orgs(subjects)
    for name, identifier in IDS.items():
        changes = {
            "_id": identifier,
            "alias": name + "-link",
            "title": name.title(),
            "timeCreated": datetime(2026, 1, 1 if name == "own" else 2),
        }
        if name == "own":
            changes["title"] = "Alpha"
        if name in ("shared", "private", "org-shared", "deleted-membership", "who"):
            changes["owner"] = {"type": "netid", "_id": "DEV_OTHER"}
        if name == "shared":
            changes.update(title="Beta", visits=10, viewers=[{"type": "netid", "_id": "DEV_USER"}])
        if name == "org-owned":
            changes["owner"] = {"type": "org", "_id": ORG}
        if name in ("org-shared", "deleted-membership"):
            changes["viewers"] = [{"type": "org", "_id": ORG if name == "org-shared" else DELETED_ORG}]
        if name == "who":
            changes["viewers"] = [{"type": "netid", "_id": "DEV_USER"}]
        if name == "pixel":
            changes["is_tracking_pixel_link"] = True
        if name == "expired":
            changes["expiration_time"] = datetime(2020, 1, 1)
        if name == "deleted":
            changes.update(deleted=True, deleted_by="DEV_USER", deleted_time=datetime(2026, 2, 1))
        seed_link(subjects, **changes)


def result_ids(reply):
    return [row["_id"] for row in reply.json()["results"]]


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_link_search_permissions_and_guest_scope(subjects, actor):
    seed_search(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    reply = send(subjects, "POST", PATH, status, json=query())[0]
    if status == 200:
        expected = ["own"] if actor == "user" else ["org-owned", "org-shared"] if actor == "guest" else []
        assert set(result_ids(reply)) == {str(IDS[name]) for name in expected}
        assert reply.json()["count"] == len(expected)


@pytest.mark.parametrize(
    ("sets", "expected"),
    [
        ([{"set": "shared"}], ["shared", "org-shared"]),
        ([{"set": "user"}, {"set": "shared"}], ["own", "shared", "org-shared"]),
        ([{"set": "org", "org": str(ORG)}], ["org-owned", "org-shared"]),
        (
            [{"set": "user"}, {"set": "shared"}, {"set": "org", "org": str(ORG)}],
            ["own", "shared", "org-owned", "org-shared"],
        ),
        ([{"set": "user"}, {"set": "user"}, {"set": "shared"}], ["own", "shared", "org-shared"]),
    ],
)
def test_link_search_selected_sets_and_no_duplicate_results(subjects, sets, expected):
    seed_search(subjects)
    authenticate(subjects, "user")
    reply = send(subjects, "POST", PATH, 200, json=query(set=sets))[0]
    assert set(result_ids(reply)) == {str(IDS[name]) for name in expected}
    assert len(result_ids(reply)) == reply.json()["count"] == len(expected)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"title": "Alpha"}, ["own"]),
        ({"title": "Beta"}, ["shared"]),
        ({"alias": "shared-link"}, ["shared", "org-shared"]),
        ({"url": "no-match"}, []),
        ({"title": "no-match"}, []),
        ({"owner": "DEV_OTHER"}, ["shared", "org-shared"]),
        ({"begin_time": "2026-01-02T00:00:00Z"}, ["shared", "org-shared"]),
        ({"end_time": "2026-01-01"}, ["own"]),
        ({"begin_time": "2026-01-03", "end_time": "2026-01-01"}, []),
        ({"query": "ignored-legacy-field"}, ["own", "shared", "org-shared"]),
        ({"title": "Alpha", "url": "example.com", "alias": "own"}, ["own"]),
    ],
)
def test_link_search_common_filters_apply_to_every_set(subjects, changes, expected):
    seed_search(subjects)
    authenticate(subjects, "user")
    reply = send(subjects, "POST", PATH, 200, json=query(set=[{"set": "user"}, {"set": "shared"}], **changes))[0]
    assert set(result_ids(reply)) == {str(IDS[name]) for name in expected}
    assert reply.json()["count"] == len(expected)


@pytest.mark.parametrize(
    ("key", "order", "expected"),
    [
        ("created_time", "ascending", ["own", "shared"]),
        ("created_time", "descending", ["shared", "own"]),
        ("visits", "ascending", ["own", "shared"]),
        ("visits", "descending", ["shared", "own"]),
        ("title", "ascending", ["shared", "own"]),
        ("title", "descending", ["own", "shared"]),
        ("relevance", "ascending", ["own", "shared"]),
        ("relevance", "descending", ["shared", "own"]),
    ],
)
def test_link_search_sorting_preserves_legacy_title_order(subjects, key, order, expected):
    seed_search(subjects)
    subjects[1].urls.update_one({"_id": IDS["own"]}, {"$set": {"title": "sort Alpha"}})
    subjects[1].urls.update_one({"_id": IDS["shared"]}, {"$set": {"title": "sort Beta"}})
    authenticate(subjects, "user")
    reply = send(
        subjects,
        "POST",
        PATH,
        200,
        json=query(set=[{"set": "user"}, {"set": "shared"}], title="sort", sort={"key": key, "order": order}),
    )[0]
    assert result_ids(reply) == [str(IDS[name]) for name in expected]


@pytest.mark.parametrize(
    ("skip", "limit", "expected"), [(0, 1, ["own"]), (1, 1, ["shared"]), (2, 10, ["org-shared"]), (100, 1, [])]
)
def test_link_search_pagination_totals(subjects, skip, limit, expected):
    seed_search(subjects)
    authenticate(subjects, "user")
    reply = send(
        subjects,
        "POST",
        PATH,
        200,
        json=query(set=[{"set": "user"}, {"set": "shared"}], pagination={"skip": skip, "limit": limit}),
    )[0]
    assert reply.json()["count"] == 3
    assert result_ids(reply) == [str(IDS[name]) for name in expected]


def test_link_search_default_is_bounded_and_remaining_results_are_accessible(subjects):
    _client, db = subjects
    for index in range(105):
        seed_link(subjects, _id=ObjectId(), alias=f"bounded-{index}")
    authenticate(subjects, "user")
    first = send(subjects, "POST", PATH, 200, json=query())[0].json()
    second = send(subjects, "POST", PATH, 200, json=query(pagination={"skip": 100, "limit": 100}))[0].json()
    assert first["count"] == second["count"] == 105
    assert len(first["results"]) == 100
    assert len(second["results"]) == 5
    assert {row["_id"] for row in first["results"]}.isdisjoint(row["_id"] for row in second["results"])
    assert db.urls.count_documents({}) == 105
    send(subjects, "POST", PATH, 400, json=query(pagination={"skip": 0, "limit": 101}))


@pytest.mark.parametrize(
    ("actor", "changes", "status", "expected"),
    [
        ("user", {"set": [{"set": "all"}]}, 403, []),
        ("user", {"show_deleted_links": True}, 403, []),
        ("guest", {"set": [{"set": "all"}]}, 403, []),
        ("user", {"set": [{"set": "org", "org": str(OTHER)}]}, 403, []),
        ("user", {"set": [{"set": "org", "org": "bad"}]}, 400, []),
        ("user", {"show_expired_links": True}, 200, ["own", "expired"]),
        ("user", {"show_type": "tracking_pixels"}, 200, ["pixel"]),
        (
            "admin",
            {"set": [{"set": "all"}]},
            200,
            ["own", "shared", "private", "org-owned", "org-shared", "deleted-membership"],
        ),
        (
            "admin",
            {"set": [{"set": "all"}], "show_deleted_links": True, "show_expired_links": True},
            200,
            ["own", "shared", "private", "org-owned", "org-shared", "deleted-membership", "expired", "deleted"],
        ),
        ("guest", {"set": [{"set": "org", "org": "bad"}]}, 200, ["org-owned", "org-shared"]),
    ],
)
def test_link_search_privileged_options_and_organization_access(subjects, actor, changes, status, expected):
    seed_search(subjects)
    authenticate(subjects, actor)
    reply = send(subjects, "POST", PATH, status, json=query(**changes))[0]
    if status == 200:
        assert set(result_ids(reply)) == {str(IDS[name]) for name in expected}
        assert reply.json()["count"] == len(expected)


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        query(set=[]),
        query(set=[{"set": "unknown"}]),
        query(extra=True),
        query(pagination={"skip": -1, "limit": 0}),
        query(pagination={"skip": 2**63, "limit": 1}),
        query(begin_time="invalid"),
        query(sort={"key": "unknown", "order": "ascending"}),
    ],
)
def test_link_search_schema_before_auth(subjects, body):
    send(subjects, "POST", PATH, 400, json=body)


def test_link_search_flags_legacy_fields_and_methods(subjects):
    seed_search(subjects)
    authenticate(subjects, "user")
    reply = send(
        subjects,
        "POST",
        PATH,
        200,
        json=query(set=[{"set": "user"}, {"set": "shared"}, {"set": "org", "org": str(ORG)}]),
    )[0]
    rows = {row["_id"]: row for row in reply.json()["results"]}
    own, shared, organization = [rows[str(IDS[name])] for name in ["own", "shared", "org-owned"]]
    assert (own["may_edit"], own["may_delete"], own["may_transfer"]) == (True, True, True)
    assert (shared["may_edit"], shared["may_delete"], shared["may_transfer"]) == (False, False, False)
    assert (organization["may_edit"], organization["may_delete"], organization["may_transfer"]) == (True, False, True)
    assert organization["owner"]["org_name"] == "MainOrg"
    assert own["is_tracking_pixel_link"] is False
    assert own["expiration_time"] is None
    assert own["created_time"] == "2026-01-01T00:00:00+00:00"
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "GET", PATH, 405)


def test_link_search_guest_without_organization_is_denied(subjects):
    authenticate(subjects, "guest")
    send(subjects, "POST", PATH, 403, json=query())


def test_link_search_guest_with_many_organizations_keeps_first_scope(subjects):
    seed_search(subjects)
    subjects[1].organizations.insert_many(
        {"name": f"Extra-{index}", "deleted": False, "members": [{"netid": "DEV_GUEST", "role": "member"}]}
        for index in range(250)
    )
    authenticate(subjects, "guest")
    reply = send(subjects, "POST", PATH, 200, json=query())[0]
    assert set(result_ids(reply)) == {str(IDS[name]) for name in ("org-owned", "org-shared")}


def test_link_search_metacharacters_are_literal(subjects):
    seed_search(subjects)
    authenticate(subjects, "user")
    reply = send(subjects, "POST", PATH, 200, json=query(title="["))[0]
    assert reply.json() == {"count": 0, "results": []}


@pytest.mark.parametrize(("order", "expected"), [("descending", ["own", "shared"]), ("ascending", ["shared", "own"])])
def test_link_search_exact_relevance_score(subjects, order, expected):
    seed_search(subjects)
    _client, db = subjects
    db.urls.update_one({"_id": IDS["shared"]}, {"$set": {"title": "Alpha extended"}})
    authenticate(subjects, "user")
    reply = send(
        subjects,
        "POST",
        PATH,
        200,
        json=query(set=[{"set": "user"}, {"set": "shared"}], title="Alpha", sort={"key": "relevance", "order": order}),
    )[0]
    assert result_ids(reply) == [str(IDS[name]) for name in expected]


ORG_PATH = "/api/core/search/org"


def org_query(**changes):
    return {"sort": {"key": "name", "order": "ascending"}, "pagination": {"skip": 0, "limit": 20}, **changes}


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_organization_search_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    reply = send(subjects, "POST", ORG_PATH, status, json=org_query())[0]
    if status == 200:
        assert reply.json()["count"] == (0 if actor == "admin" else 1)
        assert [row["name"] for row in reply.json()["results"]] == ([] if actor == "admin" else ["MainOrg"])


@pytest.mark.parametrize(
    ("actor", "changes", "status", "names"),
    [
        ("user", {"query": "MAIN"}, 200, ["MainOrg"]),
        ("user", {"query": "["}, 200, []),
        ("user", {"filter_role": ["member"]}, 200, ["MainOrg"]),
        ("user", {"filter_role": ["admin"]}, 200, []),
        ("guest", {"filter_role": ["guest"]}, 200, ["MainOrg"]),
        ("facstaff", {"filter_role": ["admin"]}, 200, ["MainOrg"]),
        ("user", {"filter_role": ["not_member"]}, 200, []),
        ("user", {"filter_member": "DEV_USER"}, 200, ["MainOrg"]),
        ("user", {"filter_member": "missing"}, 200, []),
        ("user", {"show_all": True}, 403, []),
        ("user", {"filter_deleted": True}, 403, []),
        ("admin", {"show_all": True}, 200, ["MainOrg", "OtherOrg"]),
        ("admin", {"show_all": True, "filter_deleted": True}, 200, ["DeletedOrg", "MainOrg", "OtherOrg"]),
        ("admin", {"show_all": True, "filter_role": ["member", "not_member"]}, 200, ["MainOrg", "OtherOrg"]),
        ("admin", {"show_all": True, "filter_member": "DEV_USER"}, 200, ["MainOrg"]),
    ],
)
def test_organization_search_filters_and_privileged_options(subjects, actor, changes, status, names):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    reply = send(subjects, "POST", ORG_PATH, status, json=org_query(**changes))[0]
    if status == 200:
        assert reply.json()["count"] == len(names)
        assert [row["name"] for row in reply.json()["results"]] == names


@pytest.mark.parametrize("key", ["name", "timeCreated", "memberCount", "role", "dateAdded"])
@pytest.mark.parametrize("order", ["ascending", "descending"])
def test_organization_search_sorts_and_metrics(subjects, key, order):
    seed_orgs(subjects)
    _client, db = subjects
    db.organizations.update_one(
        {"_id": OTHER},
        {
            "$set": {
                "timeCreated": datetime(2026, 2, 1),
                "members": [{"netid": "DEV_USER", "role": "admin", "timeCreated": datetime(2026, 2, 1)}],
            }
        },
    )
    authenticate(subjects, "user")
    reply = send(subjects, "POST", ORG_PATH, 200, json=org_query(sort={"key": key, "order": order}))[0]
    main_first = (order == "ascending") if key in ("name", "timeCreated", "dateAdded") else (order == "descending")
    assert [row["name"] for row in reply.json()["results"]] == (
        ["MainOrg", "OtherOrg"] if main_first else ["OtherOrg", "MainOrg"]
    )
    rows = {row["name"]: row for row in reply.json()["results"]}
    assert rows["MainOrg"]["memberCount"] == 4
    assert rows["MainOrg"]["role"] == "member"
    assert rows["OtherOrg"]["role"] == "admin"
    assert rows["OtherOrg"]["dateAdded"] == "2026-02-01T00:00:00+00:00"
    assert all("_id" not in row and "my_member_info" not in row for row in rows.values())


@pytest.mark.parametrize(("skip", "limit", "names"), [(0, 1, ["MainOrg"]), (1, 1, ["OtherOrg"]), (100, 1, [])])
def test_organization_search_pagination_preserves_total(subjects, skip, limit, names):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    reply = send(
        subjects, "POST", ORG_PATH, 200, json=org_query(show_all=True, pagination={"skip": skip, "limit": limit})
    )[0]
    assert reply.json()["count"] == 2
    assert [row["name"] for row in reply.json()["results"]] == names


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        org_query(extra=True),
        org_query(sort={"key": "unknown", "order": "ascending"}),
        org_query(filter_role=["invalid"]),
        org_query(pagination={"skip": -1, "limit": 0}),
        org_query(pagination={"skip": 2**63, "limit": 1}),
    ],
)
def test_organization_search_schema_before_auth(subjects, body):
    send(subjects, "POST", ORG_PATH, 400, json=body)


def test_organization_search_empty_legacy_members_and_methods(subjects):
    _client, db = subjects
    db.organizations.insert_one(
        {
            "name": "Legacy",
            "_id": ObjectId("665200000000000000000305"),
            "deleted": False,
            "members": [{"netid": "DEV_GUEST", "role": "guest"}],
            "guests": ["DEV_GUEST"],
        }
    )
    authenticate(subjects, "guest")
    reply = send(subjects, "POST", ORG_PATH, 200, json=org_query())[0]
    assert reply.json()["count"] == 1
    assert reply.json()["results"][0]["dateAdded"] is None
    assert reply.json()["results"][0]["role"] == "guest"
    send(subjects, "OPTIONS", ORG_PATH, 200)
    send(subjects, "GET", ORG_PATH, 405)
