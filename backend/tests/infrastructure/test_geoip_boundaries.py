"""Private-range shortcuts follow real CIDR boundaries, not string prefixes."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from shrunk.client.geoip import GeoipClient


@pytest.mark.parametrize(
    ("address", "campus", "private"),
    [
        ("172.15.255.255", None, False),
        ("172.16.0.0", None, True),
        ("172.31.255.255", "New Brunswick", True),
        ("172.32.0.0", None, False),
        ("172.240.1.1", None, False),
        ("172.27.0.1", "Newark", True),
        ("172.24.255.255", "Camden", True),
        ("172.270.0.1", None, False),
        ("8.8.8.8", None, False),
        ("2001:4860:4860::8888", None, False),
    ],
)
def test_geoip_shortcut_boundaries(address: str, campus: str | None, private: bool) -> None:
    reader = Mock()
    reader.city.return_value = SimpleNamespace(
        city=SimpleNamespace(name="Public City"),
        country=SimpleNamespace(name="Canada", iso_code="CA"),
        subdivisions=SimpleNamespace(most_specific=SimpleNamespace(name="Province", iso_code="XX")),
    )
    with patch("geoip2.database.Reader", return_value=reader):
        client = GeoipClient(GEOLITE_PATH="mock-only")
    location = client.get_geoip_location(address)
    codes = client.get_location_codes(address)
    if private:
        expected = "New Jersey, United States"
        assert location == (f"Rutgers {campus}, {expected}" if campus else expected)
        assert codes == ("NJ", "US")
        reader.city.assert_not_called()
    else:
        assert location == "Public City, Province, Canada"
        assert codes == (None, "CA")
        assert reader.city.call_count == 2


def test_geoip_without_database_keeps_unknown() -> None:
    client = GeoipClient()
    assert client.get_geoip_location("172.31.0.1") == "unknown"
    assert client.get_location_codes("172.31.0.1") == (None, None)
