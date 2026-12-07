"""Spreadsheet formulas and control characters are inert in exported cells."""

import pytest
from shrunk.api.links import safe_csv_cell


@pytest.mark.parametrize(
    "value",
    ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "  =1+1", "\t=1+1", "\r+1", "\ttext", "\rtext", "\u0085text", "\x7ftext"],
)
def test_formula_cells_are_neutralized(value):
    result = safe_csv_cell(value)
    assert result.startswith("'")
    assert all(ord(char) >= 32 and ord(char) != 127 for char in result)


def test_ordinary_text_and_nontext_are_preserved():
    assert safe_csv_cell('hello, "world"') == 'hello, "world"'
    assert safe_csv_cell("a\nb") == "a b"
    assert safe_csv_cell(123) == 123
    assert safe_csv_cell(None) is None
