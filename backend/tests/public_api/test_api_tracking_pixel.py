import pytest
from httpx import Client
from tests.util import dev_login, create_tracking_pixel, assert_is_response_valid


@pytest.mark.parametrize("extension", [".png", ".gif"])
def test_create_pixel_with_ui_payload(http_client, extension):
    with dev_login(http_client, "user"):
        response = http_client.post(
            "/api/core/link",
            json={
                "is_tracking_pixel_link": True,
                "tracking_pixel_extension": extension,
            },
        )
        assert_is_response_valid(response)
        info = http_client.get(f"/api/core/link/{response.json()['id']}").json()
        assert info["alias"].endswith(extension)
        assert info["title"]


@pytest.fixture
def tracking_pixel_data(http_client: Client):
    """Fixture that creates tracking pixel and returns its data"""
    with dev_login(http_client, "user"):
        resp = create_tracking_pixel(http_client, "Tracking Pixel", ".png")
        assert resp.json() is not None
        assert_is_response_valid(resp)
        link_id = resp.json()["id"]

        resp = http_client.get(f"/api/core/link/{link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200

        return {
            "link_id": link_id,
            "alias": resp.json()["alias"],
            "title": resp.json()["title"],
        }


def test_create_tracking_pixel_png(tracking_pixel_data):  # pylint: disable=redefined-outer-name
    """Test that verifies the creation worked"""
    assert tracking_pixel_data["title"] == "Tracking Pixel"
    assert tracking_pixel_data["alias"].endswith(".png")


def test_create_tracking_pixel_gif(http_client: Client):
    """Test that verifies the creation worked"""
    with dev_login(http_client, "user"):
        resp = create_tracking_pixel(http_client, "Tracking Pixel", ".gif")
        assert resp.json() is not None
        assert_is_response_valid(resp)
        link_id = resp.json()["id"]

        resp = http_client.get(f"/api/core/link/{link_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["alias"].endswith(".gif")


def test_get_tracking_pixel(http_client: Client, tracking_pixel_data):  # pylint: disable=redefined-outer-name
    """Test that uses the created tracking pixel"""
    with dev_login(http_client, "user"):
        resp = http_client.get(f"/api/core/t/{tracking_pixel_data['alias']}")
        assert resp.status_code == 200
        assert resp.headers["X-Image-Name"] == "pixel.png"

        resp = http_client.get(f"/{tracking_pixel_data['alias']}")
        assert resp.status_code == 404
