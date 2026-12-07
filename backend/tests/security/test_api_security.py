import base64

import pytest
from bson import ObjectId
from httpx import Client

from tests.util import dev_login, create_link


def test_security_risk_client_method(http_client: Client) -> None:
    unsafe_link = "http://malware.testing.google.test/testing/malware/*"
    unsafe_link_b32 = str(base64.b32encode(bytes(unsafe_link, "utf8")), "utf8")

    regular_link = "https://google.com/"
    regular_link_b32 = str(base64.b32encode(bytes(regular_link, "utf8")), "utf8")

    with dev_login(http_client, "admin"):
        # Create a link and get its message
        resp = http_client.get(f"/api/core/security/security_test/{unsafe_link_b32}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["detected"]

        # Creating a link with a regular link should not be forbidden
        resp = http_client.get(f"/api/core/security/security_test/{regular_link_b32}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert not resp.json()["detected"]

    with dev_login(http_client, "user"):
        # A user that is not an admin cannot use the security_test endpoint
        resp = http_client.get(f"/api/core/security/security_test/{unsafe_link_b32}")
        assert resp.status_code == 403


@pytest.mark.parametrize(("permission"), ["user", "facstaff", "power"])
def test_user_and_admin_security_link_abilities(http_client: Client, permission: str) -> None:
    unsafe_link = "http://malware.testing.google.test/testing/malware/*"
    unsafe_link_title = "first unsafe link"
    regular_link = "https://google.com"

    with dev_login(http_client, permission):
        # a user tries to shrink a link detected to be unsafe
        # this could be any user (admin, facstaff)
        resp = http_client.post(
            "/api/core/link",
            json={"title": unsafe_link_title, "long_url": unsafe_link},
        )

        # this is a forbidden action. the link will then
        # become a pending link in the unsafe_links collection
        assert resp.status_code == 403

    with dev_login(http_client, "admin"):
        resp = http_client.post(
            "/api/core/link",
            json={"title": unsafe_link_title, "long_url": unsafe_link},
        )

        # an admin cannot accidentally post an unsafe link
        # without first explicitly stating to bypass security
        assert resp.status_code == 403

        # when an admin specifies that a regular link should bypass
        # security, go through with the request
        resp = http_client.post(
            "/api/core/link",
            json={
                "title": unsafe_link_title,
                "long_url": regular_link,
                "bypass_security_measures": True,
            },
        )
        assert resp.json() is not None
        assert resp.status_code == 201
        link_id = resp.json()["id"]

        # test that the link was made successfully after forcing bypass
        resp = http_client.get(f"/api/core/link/{link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["title"] == unsafe_link_title


@pytest.mark.parametrize(("permission"), ["user", "facstaff", "power"])
def test_security_api_permissions(http_client: Client, permission: str) -> None:
    with dev_login(http_client, permission):
        resp = http_client.get("/api/core/security/pending_links")

        # regular users cannot fetch pending list
        assert resp.status_code == 403
        assert resp.json() is not None
        assert resp.json()["error"]["code"] == "PERMISSION_DENIED"

        # we post a random link so that we have an
        # objectID to work with. it does not matter what it is,
        # we just need an objectID to work with in order to call endpoints
        random_link = "http://google.com"
        resp = http_client.post("/api/core/link", json={"title": "random", "long_url": random_link})
        assert resp.json() is not None
        link_id = resp.json()["id"]

        resp = http_client.patch(f"/api/core/security/promote/{link_id}")
        assert resp.status_code == 403
        resp = http_client.get(f"/api/core/security/status/{link_id}")
        assert resp.status_code == 403
        resp = http_client.patch(f"/api/core/security/reject/{link_id}")
        assert resp.status_code == 403
        resp = http_client.patch("/api/core/security/toggle")
        assert resp.status_code == 403
        resp = http_client.get("/api/core/security/status")
        assert resp.status_code == 403


def test_verification_process(http_client: Client) -> None:
    unsafe_link = "http://malware.testing.google.test/testing/malware/*"
    second_unsafe_link = "http://malware.testing.google.test/testing/malware/*/"

    with dev_login(http_client, "user"):
        resp = create_link(http_client, "first unsafe link", unsafe_link)
        assert resp.status_code == 403
        resp = create_link(http_client, "second unsafe link", second_unsafe_link)
        assert resp.status_code == 403

    with dev_login(http_client, "admin"):
        resp = http_client.get("/api/core/security/pending_links")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["pendingLinks"]
        assert len(resp.json()["pendingLinks"]) == 2

        # check that unsafe link document is correct
        unsafe_link_document = resp.json()["pendingLinks"][0]
        unsafe_link_id = unsafe_link_document["_id"]
        assert unsafe_link_document["title"] == "first unsafe link"
        assert unsafe_link_document["long_url"] == unsafe_link

        # check that second unsafe link document is correct
        second_unsafe_link_document = resp.json()["pendingLinks"][1]
        second_unsafe_link_id = second_unsafe_link_document["_id"]
        assert second_unsafe_link_document["title"] == "second unsafe link"
        assert second_unsafe_link_document["long_url"] == second_unsafe_link

        # check that default status is pending for both unsafe links
        resp = http_client.get(f"/api/core/security/status/{unsafe_link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["status"] == "pending"
        resp = http_client.get(f"/api/core/security/status/{second_unsafe_link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["status"] == "pending"

        # test that the link hasn't made through as a regular link
        # via a call to the link API
        resp = http_client.get(f"/api/core/link/{unsafe_link_id}")
        assert resp.status_code == 404

        # check that pending link status promotion works
        resp = http_client.patch(f"/api/core/security/promote/{unsafe_link_id}")
        assert resp.status_code == 200
        resp = http_client.get(f"/api/core/security/status/{unsafe_link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

        # promoted unsafe link cannot be rejected
        resp = http_client.patch(f"/api/core/security/reject/{unsafe_link_id}")
        assert resp.status_code == 409

        # =======================Second Unsafe Link==================

        # test rejection of a pending link
        resp = http_client.patch(f"/api/core/security/reject/{second_unsafe_link_id}")
        assert resp.status_code == 200
        resp = http_client.get(f"/api/core/security/status/{second_unsafe_link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["status"] == "denied"
        resp = http_client.get(f"/api/core/link/{second_unsafe_link_id}")
        assert resp.status_code == 404


def test_toggle_security(http_client: Client) -> None:
    unsafe_link = "http://malware.testing.google.test/testing/malware/*"
    unsafe_link_title = "unsafe link"

    with dev_login(http_client, "admin"):
        # we can get the status of security measures
        resp = http_client.get("/api/core/security/status")
        assert resp.status_code == 200
        assert resp.text == "ON"

        # toggling security measures works
        resp = http_client.patch("/api/core/security/toggle")
        assert resp.status_code == 200
        resp = http_client.get("/api/core/security/status")
        assert resp.status_code == 200
        assert resp.text != "ON"

    with dev_login(http_client, "user"):
        # when security measures are off, users can post unsafe links
        resp = http_client.post(
            "/api/core/link",
            json={"title": unsafe_link_title, "long_url": unsafe_link},
        )
        assert resp.status_code == 201

    with dev_login(http_client, "admin"):
        resp = http_client.patch("/api/core/security/toggle")
        assert resp.status_code == 200

        resp = http_client.get("/api/core/security/status")
        assert resp.status_code == 200
        assert resp.text == "ON"

    with dev_login(http_client, "user"):
        # when security measures are toggled on, users cannot post unsafe links
        resp = http_client.post(
            "/api/core/link",
            json={
                "title": "IM GOING TO HACK RUTGERS LMAO !!!!!!!!! WOOOOOOo",
                "long_url": unsafe_link,
            },
        )
        assert resp.status_code == 403


@pytest.mark.parametrize("owner_type", ["netid", "org"])
def test_pending_link_owner_survives_security_approval(http_client: Client, database, owner_type: str) -> None:
    unsafe_url = "http://malware.testing.google.test/testing/malware/*"
    actor = "facstaff" if owner_type == "org" else "user"
    owner_id = "DEV_FACSTAFF" if owner_type == "org" else "DEV_USER"
    body = {"title": "Owner contract", "long_url": unsafe_url}

    with dev_login(http_client, actor):
        if owner_type == "org":
            organization = http_client.post("/api/core/org", json={"name": "Security review organization"})
            assert organization.status_code == 200
            owner_id = organization.json()["id"]
            body["org_id"] = owner_id
        assert http_client.post("/api/core/link", json=body).status_code == 403

    with dev_login(http_client, "admin"):
        pending = http_client.get("/api/core/security/pending_links")
        assert pending.status_code == 200
        assert len(pending.json()["pendingLinks"]) == 1
        link = pending.json()["pendingLinks"][0]
        assert link["owner"] == {"_id": owner_id, "type": owner_type}
        assert "netid" not in link
        approved = http_client.patch(f"/api/core/security/promote/{link['_id']}")
        assert approved.status_code == 200
        link_id = approved.json()["_id"]
        real = http_client.get(f"/api/core/link/{link_id}")
        assert real.status_code == 200
        assert real.json()["owner"]["_id"] == owner_id
        assert real.json()["owner"]["type"] == owner_type
        stored = database.urls.find_one({"_id": ObjectId(link_id)})
        assert str(stored["owner"]["_id"]) == owner_id
        assert stored["owner"]["type"] == owner_type

    with dev_login(http_client, actor):
        recreated = http_client.post("/api/core/link", json=body)
        assert recreated.status_code == 201
        real = http_client.get(f"/api/core/link/{recreated.json()['id']}")
        assert real.status_code == 200
        assert real.json()["owner"]["_id"] == owner_id
        assert real.json()["owner"]["type"] == owner_type
