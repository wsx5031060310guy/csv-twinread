import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from twinread.core import compare_cell, inspect


FIXTURES = Path("tests/fixtures")


@pytest.mark.parametrize("a,b,expected", [
    (float("nan"), None, "equal"),                 # 1: both missing
    (float("nan"), float("nan"), "missing"),      # 2: DuckDB NaN is not NULL
    (None, "NA", "missing"),                     # 2: one missing
    (7, 7, "equal"),                             # 3: same type and value
    (True, " yes ", "type"),                     # 4: bool/string true
    (False, "No", "type"),                       # 4: bool/string false
    (True, "maybe", "value"),                    # 4: invalid bool string
    (True, 1, "type"),                           # 5: bool/number
    (False, 1, "value"),                         # 5: different bool/number
    (1, 1.0, "type"),                            # 6: numeric equality
    (9007199254740993, 9007199254740992.0, "value"),  # 6: exact comparison
    (Decimal("1.2"), 1.2, "value"),              # 6: Python exact Decimal/float
    (2134, "02134", "value"),                   # 7: no leading zero
    (2134, " 2134 ", "type"),                   # 7: valid numeric text
    (1.2, "1.2", "type"),                       # 7: float repr
    (dt.date(2026, 1, 2), "2026-01-02", "type"), # 8: date/string
    (dt.datetime(2026, 1, 2, 3, 4), "2026-01-02T03:04:00", "type"), # 8: datetime/string
    (dt.date(2026, 1, 2), "2026-01-03", "value"), # 8: wrong date
    (object(), "other", "value"),               # 9: fallback
    (Decimal("2"), "2", "type"),                # 7: decimal/string
])
def test_comparison_rules(a, b, expected):
    assert compare_cell(a, b) == expected


def test_huge_numeric_text_returns_value():
    assert compare_cell(float("inf"), "1e10000000000000000000") == "value"


def test_fallback_string_equality():
    class Printable:
        def __str__(self):
            return "same"

    assert compare_cell(Printable(), "same") == "type"


def test_edge_every_column_against_spec():
    report = inspect(FIXTURES / "edge.csv")
    expected = [
        ("id", "equal", 0, 0, None),
        ("zip", "value", 0, 2, (1, 2, "02134")),
        ("code", "value", 0, 3, (1, 2, "007")),
        ("status", "missing", 3, 0, (1, 2, "NA")),
        ("amount", "equal", 0, 0, None),
        ("big_id", "value", 0, 3, (1, 2, "9007199254740993")),
        ("when_iso", "type", 0, 0, None),
        ("when_us", "equal", 0, 0, None),
        ("flag", "equal", 0, 0, None),
        ("yn", "type", 0, 0, None),
        ("name", "equal", 0, 0, None),
        ("note", "missing", 2, 0, (2, 3, "N/A")),
    ]
    assert report["structure"]["blocking"] is False
    assert len(report["columns"]) == len(expected)
    for actual, (name, kind, missing, value, first) in zip(report["columns"], expected):
        assert actual["pandas_name"] == name
        assert (actual["kind"], actual["missing_cells"], actual["value_cells"]) == (kind, missing, value), name
        actual_first = (actual["first"]["row"], actual["first"]["line"], actual["first"]["raw"]) if actual["first"] else None
        assert actual_first == first, name
    assert report["summary"] == {"value_columns": 3, "missing_columns": 2, "type_columns": 2, "equal_columns": 5}
    assert report["columns"][1]["first"]["pandas"] == "2134"
    assert report["columns"][1]["first"]["duckdb"] == "'02134'"


def test_all_cells_and_type_only():
    report = inspect(FIXTURES / "edge.csv", all_cells=True)
    assert len(report["columns"][1]["cells"]) == 2
    assert report["columns"][1]["first"] == report["columns"][1]["cells"][0]
    assert report["columns"][6]["cells"] == []
    assert inspect(FIXTURES / "edge.csv")["columns"][1]["cells"] is None


@pytest.mark.parametrize("filename,blocking,problems", [
    ("blank.csv", False, []),
    ("bom.csv", False, []),
    ("multiline.csv", False, []),
    ("ok.csv", False, []),
    ("dup.csv", False, ["column names differ"]),
    ("semi.csv", True, ["column counts differ"]),
    ("ragged.csv", True, ["pandas read failed"]),
])
def test_fixture_structure(filename, blocking, problems):
    report = inspect(FIXTURES / filename)
    assert report["structure"]["blocking"] is blocking
    assert report["structure"]["problems"] == problems
    if filename in {"blank.csv", "bom.csv", "multiline.csv", "ok.csv", "dup.csv"}:
        assert all(c["kind"] == "equal" for c in report["columns"])
    if filename == "bom.csv":
        assert report["structure"]["pandas"]["columns"] == ["a", "b"]
    if filename == "dup.csv":
        assert report["structure"]["pandas"]["columns"] == ["a", "a.1", "b"]
        assert report["structure"]["duckdb"]["columns"] == ["a", "a_1", "b"]
    if filename == "semi.csv":
        assert len(report["structure"]["pandas"]["columns"]) == 1
        assert len(report["structure"]["duckdb"]["columns"]) == 2
    if filename == "ragged.csv":
        assert "ParserError" in report["structure"]["pandas"]["error"]


def test_blank_line_counted_for_first_difference():
    report = inspect(FIXTURES / "blank_diff.csv")
    column = next(c for c in report["columns"] if c["pandas_name"] == "b")
    assert column["kind"] == "missing"
    assert (column["first"]["row"], column["first"]["line"], column["first"]["raw"]) == (2, 4, "NA")
