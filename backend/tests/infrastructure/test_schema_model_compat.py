"""Legacy JSON Schema constraints remain stricter than request wire models."""

import jsonschema
import pytest

from shrunk.models.public_link import CREATE_LINK_SCHEMA, PublicCreateLink


@pytest.mark.parametrize("body", [{"alias": "tiny"}, {"unexpected": True}])
def test_public_link_schema_rejects_inputs_the_wire_model_accepts(body):
    PublicCreateLink.model_validate(body)

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(body, CREATE_LINK_SCHEMA)
