"""Cover GeoIP decisions without requiring the production database file."""

import geoip2.errors
import pytest

from shrunk.client.geoip import GeoipClient


class _GeoipReader:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def city(self, _ipaddr):
        if self.error:
            raise self.error
        return self.response


def _response(city="New Brunswick", state="New Jersey", country="United States", state_code="NJ", country_code="US"):
    class Response:
        pass

    response = Response()
    response.city = Response()
    response.city.name = city
    response.subdivisions = Response()
    response.subdivisions.most_specific = Response()
    response.subdivisions.most_specific.name = state
    response.subdivisions.most_specific.iso_code = state_code
    response.country = Response()
    response.country.name = country
    response.country.iso_code = country_code
    return response


def test_geoip_location_known_networks_and_missing_database():
    client = GeoipClient()
    assert client.get_geoip_location("8.8.8.8") == "unknown"

    client._geoip = _GeoipReader()
    assert client.get_geoip_location("172.31.1.2") == "Rutgers New Brunswick, New Jersey, United States"
    assert client.get_geoip_location("172.27.1.2") == "Rutgers Newark, New Jersey, United States"
    assert client.get_geoip_location("172.24.1.2") == "Rutgers Camden, New Jersey, United States"
    assert client.get_geoip_location("172.20.1.2") == "New Jersey, United States"


@pytest.mark.parametrize(
    ("response", "error", "expected"),
    [
        (_response(), None, "New Brunswick, New Jersey, United States"),
        (_response(city=None, state=None, country=None), None, "unknown"),
        (_response(state=None), None, "New Brunswick, United States"),
        (None, geoip2.errors.AddressNotFoundError("missing"), "unknown"),
    ],
)
def test_geoip_location_lookup_results(response, error, expected):
    client = GeoipClient()
    client._geoip = _GeoipReader(response, error)
    assert client.get_geoip_location("8.8.8.8") == expected


def test_geoip_location_codes_results():
    client = GeoipClient()
    assert client.get_location_codes("8.8.8.8") == (None, None)

    client._geoip = _GeoipReader(_response())
    assert client.get_location_codes("172.31.1.2") == ("NJ", "US")
    assert client.get_location_codes("8.8.8.8") == ("NJ", "US")

    client._geoip = _GeoipReader(_response(country_code="CA"))
    assert client.get_location_codes("8.8.4.4") == (None, "CA")

    client._geoip = _GeoipReader(error=geoip2.errors.AddressNotFoundError("missing"))
    assert client.get_location_codes("8.8.8.8") == (None, None)
