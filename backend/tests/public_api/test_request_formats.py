"""Invalid dates are rejected without tightening accepted ISO input forms."""

import jsonschema
import pytest
from shrunk.util.schema import REQUEST_FORMAT_CHECKER


@pytest.mark.parametrize(
    "value", ["2028-01-01", "2028-01-01T12:00:00", "2028-01-01T12:00:00Z", "2028-01-01T12:00:00-05:00"]
)
def test_existing_iso_forms_remain_valid(value):
    jsonschema.validate(value, {"type": "string", "format": "date-time"}, format_checker=REQUEST_FORMAT_CHECKER)


def test_invalid_creation_date_is_rejected_before_auth(client):
    response = client.post("/api/core/link", json={"expiration_time": "invalid"})
    assert response.status_code == 400
    assert response.json()["error"]["fields"] == {"expiration_time": "'invalid' is not a 'date-time'"}
