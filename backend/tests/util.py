import contextlib
from typing import Dict, Generator, Optional

from httpx import Client, Response


def assert_is_response_valid(resp: Response) -> None:
    assert 200 <= resp.status_code < 300


def create_link(client: Client, title: str, url: str, alias: Optional[str] = None) -> Response:
    body: Dict[str, str] = {
        "title": title,
        "long_url": url,
    }

    if alias is not None:
        body["alias"] = alias

    return client.post(
        "/api/core/link",
        json=body,
    )


def create_tracking_pixel(client: Client, title: str, tracking_pixel_extension: str) -> Response:
    return client.post(
        "/api/core/link",
        json={
            "title": title,
            "long_url": "https://example.com",
            "is_tracking_pixel_link": True,
            "tracking_pixel_extension": tracking_pixel_extension,
        },
    )


def assert_status(resp: Response, status: int) -> None:
    assert resp.status_code == status


def assert_not_500(resp: Response) -> None:
    assert resp.status_code < 500


def setup_guest_user(client: Client) -> str:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "Test Org"})
        assert resp.json() is not None
        org_id = resp.json()["id"]

        resp = client.put(f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 204

        return org_id


@contextlib.contextmanager
def dev_login(client: Client, login: str) -> Generator[None, None, None]:
    assert_status(client.post(f"/api/core/devlogins/{login}"), 200)
    try:
        yield
    finally:
        assert_status(client.post("/api/core/logout"), 200)
