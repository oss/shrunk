"""Tracking-pixel alias and response edge cases."""

import pytest
from shrunk.api.assets import STATIC_DIRECTORY


@pytest.mark.parametrize("extension", ["gif", "png"])
def test_tracking_pixel_uppercase_alias_uses_resolved_alias(client, db, extension):
    alias = f"pixel.{extension}"
    identifier = db.db.urls.insert_one(
        {"alias": alias, "deleted": False, "is_tracking_pixel_link": True, "visits": 0, "unique_visits": 0}
    ).inserted_id
    tracking_id = "0123456789abcdef01234567"
    client.cookies.set("shrunkid", tracking_id)
    response = client.get(f"/api/core/t/{alias.upper()}")
    assert response.status_code == 200
    assert response.content == (STATIC_DIRECTORY / f"img/pixel.{extension}").read_bytes()
    assert response.cookies["shrunkid"] == tracking_id
    assert "HttpOnly" in response.headers["Set-Cookie"]
    visit = db.db.visits.find_one({"link_id": identifier})
    assert visit["alias"] == alias
    assert visit["tracking_id"] == tracking_id
    assert db.db.urls.find_one({"_id": identifier})["visits"] == 1
