"""Public PATCH parity includes persisted state and invalid-request atomicity."""

from datetime import datetime
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.links.test_link_routes import seed_link, LINK
from tests.organizations.test_org_routes import ORG

PATH = f"/api/v1/links/{LINK}"


@pytest.fixture(scope="module")
def patch_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("patch-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(patch_servers):
    with isolated(patch_servers) as pair:
        pair[1].users.insert_one({"netid": "DEV_USER", "roles": [{"role": "admin"}]})
        yield pair


@pytest.mark.parametrize("kind", ["missing", "invalid", "permission", "org", "super"])
def test_patch_auth(subjects, token_hash, kind):
    seed_link(subjects)
    if kind == "org":
        subjects[1].organizations.insert_one({"_id": ORG, "name": "Owner", "members": [], "deleted": False})
    seed_token(
        subjects,
        token_hash,
        permissions=["read:links"] if kind == "permission" else ["update:links"],
        owner={"type": "org", "_id": ORG} if kind == "org" else {"type": "netid", "_id": "DEV_USER"},
    )
    headers = (
        {} if kind == "missing" else {"Authorization": "Bearer invalid" if kind == "invalid" else "Bearer " + TOKEN}
    )
    send(
        subjects,
        "PATCH",
        PATH,
        401 if kind in ("missing", "invalid") else 403 if kind in ("permission", "org") else 200,
        headers=headers,
        json={"expiration_time": None},
    )


@pytest.mark.parametrize(
    "body", [{}, [], None, {"deleted": 1}, {"deleted": None}, {"other": True}, {"expiration_time": 1}]
)
def test_patch_schema_before_auth(subjects, body):
    send(subjects, "PATCH", PATH, 400, json=body)


@pytest.mark.parametrize("initial", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        {"deleted": True},
        {"deleted": False},
        {"expiration_time": None},
        {"expiration_time": "2027-01-01T12:00:00Z"},
        {"expiration_time": "2027-01-01T12:00:00+05:30"},
        {"deleted": True, "expiration_time": "2027-01-01"},
        {"deleted": False, "expiration_time": "invalid"},
    ],
)
def test_patch_state(subjects, token_hash, initial, body):
    seed_link(subjects, deleted=initial, expiration_time=datetime(2026, 1, 1))
    seed_token(subjects, token_hash, permissions=["update:links"], owner={"type": "netid", "_id": "DEV_USER"})
    before = [subjects[1].urls.find_one({"_id": LINK})]
    status = 400 if body.get("expiration_time") == "invalid" else 404 if body.get("deleted") is initial else 200
    send(subjects, "PATCH", PATH, status, headers={"Authorization": "Bearer " + TOKEN}, json=body)
    after = [subjects[1].urls.find_one({"_id": LINK})]
    if status != 200:
        assert after == before
    else:
        for row in after:
            if body.get("deleted") is True:
                assert isinstance(row.pop("deleted_time"), datetime)
                assert row["deleted_by"] == "DEV_USER"


@pytest.mark.parametrize("kind", ["missing", "pixel", "legacy"])
def test_patch_link_types(subjects, token_hash, kind):
    if kind != "missing":
        seed_link(subjects, **({"is_tracking_pixel_link": True} if kind == "pixel" else {}))
    seed_token(subjects, token_hash, permissions=["update:links"], owner={"type": "netid", "_id": "DEV_USER"})
    send(
        subjects,
        "PATCH",
        PATH,
        200 if kind == "legacy" else 404,
        headers={"Authorization": "Bearer " + TOKEN},
        json={"deleted": True},
    )
