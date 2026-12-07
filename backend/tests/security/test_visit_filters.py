"""Visit filters cannot carry MongoDB operators."""

import pytest
from pydantic import ValidationError
from shrunk.models.public_link import PublicVisitQuery


@pytest.mark.parametrize("value", [{"$ne": "x"}, [{"$regex": ".*"}], 1, ["ok", 1], "x" * 513, ["x"] * 101])
def test_operator_objects_and_oversized_filters_are_rejected(value):
    with pytest.raises(ValidationError):
        PublicVisitQuery.model_validate({"mid": value})


@pytest.mark.parametrize("value", [None, "one", ["one", "two"]])
def test_supported_filters_are_accepted(value):
    assert PublicVisitQuery.model_validate({"uid": value}).uid == value
