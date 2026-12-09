"""QR downloads retain authorization, PNG bytes and streaming headers."""

from io import BytesIO
import segno
import pytest
from bson import ObjectId
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.links.test_link_routes import seed_link, LINK
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

PATH = f"/api/v1/links/{LINK}/qrcode"


@pytest.fixture(scope="module")
def qr_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("qr-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(qr_servers):
    with isolated(qr_servers) as pair:
        pair[1].users.insert_one({"netid": "DEV_USER", "roles": [{"role": "admin"}]})
        yield pair


@pytest.mark.parametrize("kind", ["missing", "invalid", "permission", "org", "wrong-org", "super"])
def test_qr_auth(subjects, token_hash, kind):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG})
    seed_token(
        subjects,
        token_hash,
        permissions=["update:links"] if kind == "permission" else ["read:links"],
        owner={"type": "netid", "_id": "DEV_USER"}
        if kind == "super"
        else {"type": "org", "_id": OTHER if kind == "wrong-org" else ORG},
    )
    headers = {"Host": "public.example"}
    if kind != "missing":
        headers["Authorization"] = "Bearer invalid" if kind == "invalid" else "Bearer " + TOKEN
    send(
        subjects,
        "GET",
        PATH,
        401 if kind in ("missing", "invalid") else 403 if kind in ("permission", "wrong-org") else 200,
        headers=headers,
    )


@pytest.mark.parametrize("kind", ["ordinary", "legacy", "pixel", "missing", "deleted", "expired", "orphan"])
@pytest.mark.parametrize("owner_type", ["org", "netid"])
def test_qr_link_types(subjects, token_hash, kind, owner_type, test_config):
    seed_orgs(subjects)
    if kind != "missing":
        changes = {
            "owner": {"type": "org", "_id": ObjectId("665300000000000000000099") if kind == "orphan" else ORG},
            "domain": "custom.example",
        }
        if kind != "legacy":
            changes["is_tracking_pixel_link"] = kind == "pixel"
        if kind == "deleted":
            changes["deleted"] = True
        if kind == "expired":
            from datetime import datetime

            changes["expiration_time"] = datetime(2000, 1, 1)
        seed_link(subjects, **changes)
    seed_token(
        subjects,
        token_hash,
        permissions=["read:links"],
        owner={"type": owner_type, "_id": ORG if owner_type == "org" else "DEV_USER"},
    )
    status = 404 if kind in ("missing", "pixel") or kind == "orphan" and owner_type == "org" else 200
    replies = send(
        subjects, "GET", PATH, status, headers={"Authorization": "Bearer " + TOKEN, "Host": "public.example"}
    )
    if status == 200:
        buf = BytesIO()
        segno.make(test_config["SHRUNK_PUBLIC_ORIGIN"] + "/link-alias").save(buf, kind="png", scale=10)
        assert replies[0].content == buf.getvalue()
        assert replies[0].headers["content-disposition"] == 'attachment; filename="go-link-alias-qrcode.png"'
        assert "content-length" not in replies[0].headers
    _, db = subjects
    assert db.visits.count_documents({}) == 0
    assert db.urls.count_documents({}) == (kind != "missing")


def test_qr_methods(subjects, token_hash):
    seed_link(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"], owner={"type": "netid", "_id": "DEV_USER"})
    headers = {"Authorization": "Bearer " + TOKEN, "Host": "public.example"}
    send(subjects, "HEAD", PATH, 200, headers=headers)
    send(subjects, "HEAD", PATH, 401)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405)
    send(subjects, "GET", PATH.replace(str(LINK), "invalid"), 404, headers=headers)
