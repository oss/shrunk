import random
import pytest
from httpx import Client
from tests.util import dev_login


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        (
            "admin",
            {
                "netid": "DEV_ADMIN",
                "privileges": ["admin"],
            },
        ),
        (
            "facstaff",
            {
                "netid": "DEV_FACSTAFF",
                "privileges": ["facstaff"],
            },
        ),
        (
            "user",
            {
                "netid": "DEV_USER",
                "privileges": ["whitelisted"],
            },
        ),
    ],
)
def test_initialize_user(http_client: Client, user: str, expected: dict) -> None:
    with dev_login(http_client, user):
        _defaultOptions = {
            "show_expired_links": False,
            "show_deleted_links": False,
            "sort": {"key": "relevance", "order": "descending"},
            "showType": "links",
            "set": {"set": "user"},
            "begin_time": None,
            "end_time": None,
            "owner": None,
            "queryString": "",
        }
        resp = http_client.get("/api/core/user/info")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["netid"] == expected["netid"]
        assert resp.json()["privileges"] == expected["privileges"]


@pytest.mark.parametrize(
    ("user", "new_netid", "expected"),
    [
        ("admin", "DEV_TEST1", 204),
        ("facstaff", "DEV_TEST2", 403),
        ("power", "DEV_TEST3", 403),
        ("user", "DEV_TEST4", 403),
        ("admin", "test5", 400),
    ],
)
def test_create_user(http_client: Client, user: str, new_netid: str, expected: int) -> None:
    with dev_login(http_client, user):
        resp = http_client.post("/api/core/user", json={"netid": new_netid, "roles": ["facstaff"]})
        assert resp.status_code == expected


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ("admin", 204),
        ("facstaff", 403),
        ("power", 403),
        ("user", 403),
        ("admin", 404),
    ],
)
def test_delete_user(http_client: Client, user: str, expected: int) -> None:
    with dev_login(http_client, user):
        randNum = random.randint(1000, 1000000)
        # generate a random test account
        test_acc_name = f"DEV_TEST{randNum}"

        if user == "admin":
            if expected == 404:  # delete non-existing user
                resp = http_client.request("DELETE", "/api/core/user", json={"netid": test_acc_name})
                assert resp.status_code == expected
            else:
                # create a test account to delete
                resp = http_client.post(
                    "/api/core/user",
                    json={"netid": test_acc_name, "roles": ["facstaff"]},
                )
                assert resp.status_code == 204
                # delete the test account
                resp = http_client.request("DELETE", "/api/core/user", json={"netid": test_acc_name})
                assert resp.status_code == expected
                resp = http_client.get(f"/api/core/user/{test_acc_name}")
                assert resp.status_code == 404
        else:
            resp = http_client.request("DELETE", "/api/core/user", json={"netid": test_acc_name})
            assert resp.status_code == expected


@pytest.mark.parametrize(
    ("user", "new_role", "expected"),
    [
        ("admin", "power_user", 204),
        ("admin", "blacklisted", 204),
        ("admin", "whitelisted", 204),
        ("admin", "randomrole", 403),
        ("admin", "facstaff", 403),
        ("admin", "", 400),
        ("facstaff", "power_user", 403),
        ("user", "power_user", 403),
    ],
)
def test_add_role(http_client: Client, user: str, new_role: str, expected: int) -> None:
    with dev_login(http_client, user):
        test_account = f"DEV_TEST{random.randint(1000, 1000000)}"
        if user == "admin":
            http_client.post("/api/core/user", json={"netid": test_account, "roles": ["facstaff"]})
            resp = http_client.patch(
                "/api/core/user/roles",
                json={"netid": test_account, "role": new_role, "comment": "test"},
            )
            assert resp.status_code == expected
            if expected == 204:
                resp = http_client.get(f"/api/core/user/{test_account}")
                json_data = resp.json()
                assert json_data is not None
                assert new_role in json_data.get("roles", [])
        else:
            resp = http_client.post("/api/core/user", json={"netid": test_account, "roles": ["facstaff"]})
            assert resp.status_code == 403


def test_blacklisting_user_hides_their_links(http_client: Client) -> None:
    with dev_login(http_client, "user"):
        resp = http_client.post(
            "/api/core/link",
            json={"title": "title", "long_url": "https://example.com"},
        )
        assert resp.json() is not None
        assert resp.status_code == 201
        link_id = resp.json()["id"]

    with dev_login(http_client, "admin"):
        resp = http_client.patch(
            "/api/core/user/roles",
            json={"netid": "DEV_USER", "role": "blacklisted", "comment": "test"},
        )
        assert resp.status_code == 204

        resp = http_client.get(f"/api/core/link/{link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["deleted"] is True

        resp = http_client.request(
            "DELETE",
            "/api/core/user/roles",
            json={"netid": "DEV_USER", "role": "blacklisted"},
        )
        assert resp.status_code == 204

        resp = http_client.get(f"/api/core/link/{link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["deleted"] is False


@pytest.mark.parametrize(
    ("user", "remove_role", "expected"),
    [
        ("admin", "power_user", 204),
        ("admin", "facstaff", 204),
        ("admin", "admin", 403),
        ("admin", "randomrole", 403),
        ("admin", "", 400),
        ("facstaff", "power_user", 403),
        ("user", "power_user", 403),
    ],
)
def test_remove_role(http_client: Client, user: str, remove_role: str, expected: int) -> None:
    with dev_login(http_client, user):
        test_account = f"DEV_TEST{random.randint(1000, 1000000)}"
        if user == "admin":
            http_client.post(
                "/api/core/user",
                json={"netid": test_account, "roles": ["facstaff", "power_user"]},
            )
            resp = http_client.request(
                "DELETE",
                "/api/core/user/roles",
                json={"netid": test_account, "role": remove_role},
            )
            assert resp.status_code == expected
            if expected == 204:
                resp = http_client.get(f"/api/core/user/{test_account}")
                json_data = resp.json()
                assert json_data is not None
                assert remove_role not in json_data.get("roles", [])
        else:
            resp = http_client.request(
                "DELETE",
                "/api/core/user/roles",
                json={"netid": test_account, "role": remove_role},
            )
            assert resp.status_code == 403


@pytest.mark.parametrize(
    ("user", "num_users"),
    [
        ("admin", 100),
        ("facstaff", 0),
        ("power", 0),
        ("user", 0),
    ],
)
def test_get_all_users(http_client: Client, user: str, num_users: int) -> None:
    with dev_login(http_client, user):
        if user == "admin":
            for index in range(num_users):
                test_account = f"DEV_TEST{index}"
                created = http_client.post(
                    "/api/core/user",
                    json={"netid": test_account, "roles": ["facstaff"]},
                )
                assert created.status_code == 204
            resp = http_client.post("/api/core/user/all", json={})
            assert resp.json() is not None
            assert resp.status_code == 200
            assert len(resp.json()["users"]) == num_users + 1  # +1 for the admin user

        else:
            resp = http_client.post("/api/core/user/all", json={})
            assert resp.status_code == 403


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ("admin", 200),
        ("facstaff", 403),
        ("power", 403),
        ("user", 403),
    ],
)
def test_get_user_info(http_client: Client, user: str, expected: int) -> None:
    with dev_login(http_client, user):
        resp = http_client.get("/api/core/user/DEV_ADMIN")
        assert resp.status_code == expected
        if expected == 200:
            assert resp.json() is not None
            assert resp.json()["netid"] == "DEV_ADMIN"
            assert len(resp.json()["roles"]) > 0


def test_get_user_info_counts_links(http_client: Client) -> None:
    with dev_login(http_client, "user"):
        resp = http_client.post(
            "/api/core/link",
            json={"title": "title", "long_url": "https://example.com"},
        )
        assert resp.status_code == 201

    with dev_login(http_client, "admin"):
        resp = http_client.get("/api/core/user/DEV_USER")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["linksCreated"] == 1
