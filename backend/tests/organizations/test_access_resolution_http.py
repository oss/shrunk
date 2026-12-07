"""Both access-request resolution families retain cookies, permissions and effects."""

from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import re
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.organizations.test_access_requests import seed_requests, TOKEN
from tests.links.test_link_routes import LINK
from tests.organizations.test_org_routes import seed_orgs, ORG

OPERATIONS = ["json-accept", "json-deny", "html-accept", "html-deny"]
REQUESTER = "DEV_REQUESTER0"


def path(operation, token=TOKEN.hex()):
    family, action = operation.split("-")
    prefix = "/api/core/request/resolve" if family == "json" else "/api/core/access_request"
    return f"{prefix}/{token}/{action}"


def success(operation):
    return 200 if operation.startswith("html") else 204


@pytest.mark.parametrize("action", ["accept", "deny"])
def test_confirmation_allows_opaque_origin_only_for_bound_csrf(subjects, action):
    seed_requests(subjects)
    authenticate(subjects, "user")
    client, db = subjects
    target = path("html-" + action)
    confirmation = client.get(target)
    assert confirmation.status_code == 200
    csrf = re.search(r'name="csrf" value="([^"]+)"', confirmation.text).group(1)
    headers = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
    other_action = "deny" if action == "accept" else "accept"
    assert client.post(path("html-" + other_action), data={"csrf": csrf}, headers=headers).status_code == 403
    assert client.post(path("html-" + action, "0" * 32), data={"csrf": csrf}, headers=headers).status_code == 403
    assert client.post(target, data={"csrf": "forged"}, headers=headers).status_code == 403
    assert client.post(target, data={"csrf": csrf}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert (
        client.post(target, data={"csrf": csrf}, headers={**headers, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    )
    assert db.access_requests.find_one({"token": TOKEN})["state"] == "pending"
    assert client.post(target, data={"csrf": csrf}, headers=headers).status_code == 200
    assert db.access_requests.find_one({"token": TOKEN})["state"] == ("accepted" if action == "accept" else "denied")


def resolve(subjects, operation, status, *, method="POST", token=TOKEN.hex(), **kwargs):
    if operation.startswith("html") and method == "POST":
        client, _ = subjects
        confirmation = client.get(path(operation, token))
        if confirmation.status_code != 200:
            assert confirmation.status_code == status
            return [confirmation]
        csrf = re.search(r'name="csrf" value="([^"]+)"', confirmation.text).group(1)
        kwargs.pop("content", None)
        kwargs["data"] = {"csrf": csrf}
    if operation.startswith("html") and method == "POST":
        responses = [subjects[0].request(method, path(operation, token), **kwargs)]
        assert responses[0].status_code == status
    else:
        responses = send(subjects, method, path(operation, token), status, **kwargs)
    if status == success(operation):
        for response in responses:
            assert response.headers["content-type"] == "text/html; charset=utf-8"
            if operation.startswith("html") and method != "HEAD":
                assert "<!DOCTYPE html>" in response.text
                assert "Return to Go" in response.text
                assert "granted" in response.text if operation.endswith("accept") else "denied" in response.text
            elif not operation.startswith("html"):
                assert response.content == b""
                assert "content-length" not in response.headers
    return responses


@pytest.fixture(scope="module")
def resolution_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("resolution-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(resolution_servers):
    with isolated(resolution_servers) as pair:
        yield pair


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_resolution_permissions(subjects, operation, actor):
    seed_requests(subjects)
    authenticate(subjects, actor)
    allowed = actor in ("user", "admin")
    resolve(subjects, operation, 401 if actor is None else success(operation) if allowed else 403, content="{")
    _, db = subjects
    assert db.access_requests.find_one({"token": TOKEN})["state"] == (
        ("accepted" if operation.endswith("accept") else "denied") if allowed else "pending"
    )


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("actor", ["user", "admin"])
@pytest.mark.parametrize(
    "kind",
    [
        "pending",
        "accepted",
        "denied",
        "expired",
        "missing-request",
        "missing-link",
        "foreign-owner",
        "org-owned",
        "existing-acl",
    ],
)
def test_resolution_states_and_database_effects(subjects, operation, actor, kind):
    started = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_requests(subjects)
    accepted = operation.endswith("accept")
    if kind == "org-owned":
        seed_orgs(subjects)
    _, db = subjects
    if kind in ("accepted", "denied", "expired"):
        db.access_requests.update_one({"token": TOKEN}, {"$set": {"state": kind}})
    elif kind == "missing-request":
        db.access_requests.delete_many({})
    elif kind == "missing-link":
        db.urls.delete_one({"_id": LINK})
    elif kind == "foreign-owner":
        db.urls.update_one({"_id": LINK}, {"$set": {"owner": {"type": "netid", "_id": "DEV_OTHER"}}})
    elif kind == "org-owned":
        db.urls.update_one({"_id": LINK}, {"$set": {"owner": {"type": "org", "_id": ORG}}})
    elif kind == "existing-acl":
        entry = {"type": "netid", "_id": REQUESTER, "metadata": "keep"}
        db.urls.update_one({"_id": LINK}, {"$set": {"editors": [entry], "viewers": [entry]}})
    authenticate(subjects, actor)
    before = [(subjects[1].access_requests.find_one({"token": TOKEN}), subjects[1].urls.find_one({"_id": LINK}))]
    status = (
        404
        if kind == "missing-request" or kind == "missing-link" and (accepted or actor != "admin")
        else 403
        if actor != "admin" and kind in ("accepted", "denied", "expired", "foreign-owner", "org-owned")
        else success(operation)
    )
    resolve(subjects, operation, status)
    (_, db), (request_before, link_before) = (subjects, before[0])
    request_after = db.access_requests.find_one({"token": TOKEN})
    link_after = db.urls.find_one({"_id": LINK})
    if status != success(operation) or kind in ("accepted", "denied", "expired"):
        assert request_after == request_before
        assert link_after == link_before
    else:
        assert started <= request_after["resolved_at"] <= datetime.now(timezone.utc).replace(tzinfo=None)
        assert request_after == {
            **request_before,
            "state": "accepted" if accepted else "denied",
            "resolved_at": request_after["resolved_at"],
        }
        if not accepted or kind == "existing-acl":
            assert link_after == link_before
        else:
            reference = {"_id": REQUESTER, "type": "netid"}
            assert link_after == {**link_before, "editors": [reference], "viewers": [reference]}
    assert db.mail_events.count_documents({}) == 0


@pytest.mark.parametrize("operation", OPERATIONS)
def test_resolution_methods_and_repeated_admin_request(subjects, operation):
    seed_requests(subjects)
    send(subjects, "OPTIONS", path(operation), 200)
    _, db = subjects
    assert db.access_requests.find_one({"token": TOKEN})["state"] == "pending"
    resolve(subjects, operation, 401)
    if operation.startswith("json"):
        send(subjects, "GET", path(operation), 405)
    authenticate(subjects, "admin")
    if operation.startswith("html"):
        assert subjects[0].head(path(operation)).status_code == 200
        assert db.access_requests.find_one({"token": TOKEN})["state"] == "pending"
    resolve(subjects, operation, success(operation))
    before = [(subjects[1].access_requests.find_one({"token": TOKEN}), subjects[1].urls.find_one({"_id": LINK}))]
    resolve(subjects, operation, success(operation))
    assert [
        (subjects[1].access_requests.find_one({"token": TOKEN}), subjects[1].urls.find_one({"_id": LINK}))
    ] == before
    send(subjects, "POST", path(operation) + "/", 404)


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("token", ["bad", "a" * 31, "g" * 32, "0" * 34, "é" * 32, "", "12 " * 16])
def test_resolution_invalid_tokens_precede_auth(subjects, operation, token):
    resolve(subjects, operation, 404, token=token)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_resolution_uppercase_token(subjects, operation):
    seed_requests(subjects)
    authenticate(subjects, "user")
    resolve(subjects, operation, success(operation), token=TOKEN.hex().upper())


@pytest.mark.parametrize("operation", OPERATIONS)
def test_duplicate_resolution_requests_do_not_duplicate_access(subjects, operation):
    seed_requests(subjects)
    authenticate(subjects, "admin")
    client, db = subjects
    data = None
    if operation.startswith("html"):
        confirmation = client.get(path(operation))
        data = {"csrf": re.search(r'name="csrf" value="([^"]+)"', confirmation.text).group(1)}
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: client.post(path(operation), data=data), range(2)))
    assert all(reply.status_code == success(operation) for reply in replies)
    expected = [{"_id": REQUESTER, "type": "netid"}] if operation.endswith("accept") else []
    link = db.urls.find_one({"_id": LINK})
    assert link["editors"] == expected
    assert link["viewers"] == expected


def test_concurrent_json_accept_and_deny_keep_acl_and_state_consistent(subjects):
    seed_requests(subjects)
    authenticate(subjects, "admin")
    client, db = subjects
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda operation: client.post(path(operation)), ["json-accept", "json-deny"]))
    assert all(reply.status_code == 204 for reply in replies)
    assert all(reply.content == b"" for reply in replies)
    request = db.access_requests.find_one({"token": TOKEN})
    assert request["state"] in ("accepted", "denied")
    expected = [{"_id": REQUESTER, "type": "netid"}] if request["state"] == "accepted" else []
    link = db.urls.find_one({"_id": LINK})
    assert link["editors"] == expected
    assert link["viewers"] == expected
    send(subjects, "OPTIONS", path("json-accept"), 200)


@pytest.mark.parametrize("action", ["accept", "deny"])
def test_email_resolution_links_work_with_real_cookies(subjects, action, test_config):
    import re
    from html import unescape
    from urllib.parse import urlsplit
    from tests.links.test_link_routes import seed_link

    seed_link(subjects, viewers=[{"_id": "DEV_FACSTAFF", "type": "netid"}])
    authenticate(subjects, "facstaff")
    send(subjects, "POST", f"/api/core/link/{LINK}/request_edit_access", 204)
    links = []
    tokens = []
    client, db = subjects
    assert db.mail_events.count_documents({}) == 1
    event = db.mail_events.find_one()
    assert event["on_event_loop"] is False
    request = db.access_requests.find_one({"link_id": LINK})
    token = bytes(request["token"]).hex()
    matches = re.findall(r'href="([^"]+/api/core/access_request/[0-9a-f]+/' + action + r')"', event["html_message"])
    assert len(matches) == 1
    link = unescape(matches[0])
    assert link.startswith(test_config.get("SHRUNK_PUBLIC_ORIGIN", "https://go.rutgers.edu") + "/")
    parsed = urlsplit(link)
    assert parsed.path == f"/api/core/access_request/{token}/{action}"
    links.append(parsed.path)
    tokens.append(request["token"])
    authenticate(subjects, "user")
    confirmation = subjects[0].get(links[0])
    assert confirmation.status_code == 200
    assert confirmation.headers["cache-control"] == "no-store"
    assert confirmation.headers["referrer-policy"] == "no-referrer"
    assert db.access_requests.find_one({"token": bytes.fromhex(token)})["state"] == "pending"
    assert subjects[0].post(links[0], data={"csrf": "forged"}).status_code == 403
    assert db.access_requests.find_one({"token": bytes.fromhex(token)})["state"] == "pending"
    csrf = re.search(r'name="csrf" value="([^"]+)"', confirmation.text).group(1)
    other_action = "deny" if action == "accept" else "accept"
    second_tab = subjects[0].get(f"/api/core/access_request/{token}/{other_action}")
    assert second_tab.status_code == 200
    assert re.search(r'name="csrf" value="([^"]+)"', second_tab.text).group(1) != csrf
    assert (
        subjects[0].post(links[0], data={"csrf": csrf}, headers={"Origin": "https://evil.example"}).status_code == 403
    )
    replies = [subjects[0].post(links[0], data={"csrf": csrf}, headers={"X-Request-ID": "email-resolution-parity"})]
    response, (_, db), token = (replies[0], subjects, tokens[0])
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["x-request-id"] == "email-resolution-parity"
    assert "set-cookie" not in response.headers
    assert "Return to Go" in response.text
    request = db.access_requests.find_one({"token": token})
    assert request["state"] == ("accepted" if action == "accept" else "denied")
    expected = [{"_id": "DEV_FACSTAFF", "type": "netid"}] if action == "accept" else []
    link = db.urls.find_one({"_id": LINK})
    assert link["editors"] == expected
    assert link["viewers"] == [{"_id": "DEV_FACSTAFF", "type": "netid"}]
    assert db.mail_events.count_documents({}) == 1
