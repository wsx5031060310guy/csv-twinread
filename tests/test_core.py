import datetime as dt
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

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


@pytest.mark.parametrize("name,other", [
    ("r[1].csv", "r1.csv"),
    ("x*.csv", "x1.csv"),
    ("q?.csv", "q1.csv"),
])
def test_duckdb_reads_literal_filename_with_glob_characters(tmp_path, name, other):
    (tmp_path / name).write_text("code,n\nNA,1\nNA,2\n")
    (tmp_path / other).write_text("code,n\nUS,1\nUS,2\n")
    report = inspect(tmp_path / name)
    assert report["structure"]["blocking"] is False
    assert report["structure"]["duckdb"]["rows"] == 2
    code = report["columns"][0]
    assert (code["kind"], code["missing_cells"], code["value_cells"]) == ("missing", 2, 0)
    assert (code["first"]["raw"], code["first"]["duckdb"]) == ("NA", "'NA'")


def test_fallback_hour_same_instant_is_type():
    local = dt.datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"))
    assert compare_cell(local, "2026-11-01T05:30:00Z") == "type"
    assert compare_cell(local, "2026-11-01T06:30:00Z") == "value"


def test_timezone_value_display_is_independent_of_local_timezone():
    from twinread.core import _repr_value

    local = dt.datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"))
    assert _repr_value(local) == "datetime.datetime(2026, 11, 1, 5, 30, tzinfo=datetime.timezone.utc)"


def test_time_text_with_omitted_seconds_is_type(tmp_path):
    path = tmp_path / "time.csv"
    path.write_text("id,t\n1,10:00\n2,11:30\n")
    column = inspect(path)["columns"][1]
    assert (column["pandas_type"], column["duckdb_type"], column["kind"]) == ("str", "TIME", "type")
    assert (column["missing_cells"], column["value_cells"]) == (0, 0)


def test_decimal_text_with_omitted_digit_is_type(tmp_path):
    path = tmp_path / "dot.csv"
    path.write_text("id,v\n1,.5\n2,NA\n3,1.\n")
    column = inspect(path, all_cells=True)["columns"][1]
    assert (column["kind"], column["missing_cells"], column["value_cells"]) == ("missing", 1, 0)
    assert [(cell["row"], cell["raw"], cell["kind"]) for cell in column["cells"]] == [(2, "NA", "missing")]
    assert compare_cell(0.5, ".5") == "type"
    assert compare_cell(1.0, "1.") == "type"
    assert compare_cell(0.5, ".50") == "type"
    assert compare_cell(0.5, ".6") == "value"


def test_long_csv_field_keeps_raw_text_and_line(tmp_path):
    path = tmp_path / "long.csv"
    path.write_text("id,v\n1," + "x" * 200000 + "\n2,NA\n")
    column = inspect(path)["columns"][1]
    assert (column["first"]["row"], column["first"]["line"], column["first"]["raw"]) == (2, 3, "NA")


@pytest.mark.parametrize("name,other", [
    ("a\\*.csv", "a/1.csv"),
    ("a\\q?.csv", "a/q1.csv"),
    ("a\\[x].csv", "a/x.csv"),
])
def test_duckdb_reads_literal_backslash_and_glob_filename(tmp_path, name, other):
    (tmp_path / name).write_text("code,n\nNA,1\n")
    (tmp_path / "a").mkdir()
    (tmp_path / other).write_text("code,n\nUS,1\n")
    report = inspect(tmp_path / name)
    assert report["structure"]["blocking"] is False
    code = report["columns"][0]
    assert (code["kind"], code["missing_cells"], code["value_cells"]) == ("missing", 1, 0)
    assert (code["first"]["raw"], code["first"]["duckdb"]) == ("NA", "'NA'")


def test_windows_path_separator_does_not_disable_glob_escaping(monkeypatch):
    from types import SimpleNamespace
    import twinread.core as core

    monkeypatch.setattr(core, "os", SimpleNamespace(name="nt"), raising=False)
    assert hasattr(core, "_duckdb_path")
    assert core._duckdb_path(r"C:\data\x*.csv") == "C:/data/x[*].csv"


def test_unpadded_hour_is_same_time(tmp_path):
    path = tmp_path / "time.csv"
    path.write_text("id,t\n1,1:05\n2,2:07\n")
    column = inspect(path)["columns"][1]
    assert (column["pandas_type"], column["duckdb_type"], column["kind"]) == ("str", "TIME", "type")
    assert (column["missing_cells"], column["value_cells"]) == (0, 0)


def test_unpadded_minute_and_second_are_same_time(tmp_path):
    path = tmp_path / "time.csv"
    path.write_text("id,t\n1,10:05:7\n2,10:5:07\n3,10:5:7\n")
    column = inspect(path)["columns"][1]
    assert (column["pandas_type"], column["duckdb_type"], column["kind"]) == ("str", "TIME", "type")
    assert (column["missing_cells"], column["value_cells"]) == (0, 0)
    assert compare_cell(dt.time(1, 5), "1:5") == "value"


def test_time_precision_lost_after_microseconds_is_value(tmp_path):
    path = tmp_path / "time.csv"
    path.write_text("id,t\n1,10:00:00.1234567\n2,11:00:00\n")
    column = inspect(path)["columns"][1]
    assert (column["pandas_type"], column["duckdb_type"], column["kind"]) == ("str", "TIME", "value")
    assert (column["missing_cells"], column["value_cells"]) == (0, 1)
    assert (column["first"]["row"], column["first"]["raw"], column["first"]["duckdb"]) == (
        1, "10:00:00.1234567", "datetime.time(10, 0, 0, 123456)")
    assert compare_cell(dt.time(10, 0, 0, 123456), "10:00:00.1234560") == "type"


def test_aware_datetime_at_year_boundary_does_not_overflow():
    local = dt.datetime(1, 1, 1, 1, 30, tzinfo=dt.timezone(dt.timedelta(hours=15)))
    assert compare_cell(local, "0001-01-01T00:30:00+14:00") == "type"


def test_year_boundary_aware_datetime_display_does_not_overflow():
    from twinread.core import _repr_value

    local = dt.datetime(1, 1, 1, 3, tzinfo=ZoneInfo("Asia/Taipei"))
    assert _repr_value(local).startswith("datetime.datetime(1, 1, 1, 3, 0, tzinfo=datetime.timezone(")


def test_inspect_restores_csv_field_size_limit(tmp_path):
    import csv

    path = tmp_path / "long.csv"
    path.write_text("id,v\n1," + "x" * 200000 + "\n2,NA\n")
    before = csv.field_size_limit()
    csv.field_size_limit(131072)
    try:
        assert inspect(path)["columns"][1]["first"]["raw"] == "NA"
        assert csv.field_size_limit() == 131072
    finally:
        csv.field_size_limit(before)


@pytest.mark.parametrize("bom", ["", "\ufeff"], ids=["no-bom", "bom"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_bom_quotes_and_newlines_keep_raw_text_and_line(tmp_path, bom, newline):
    path = tmp_path / "quoted.csv"
    text = bom + 'id,"no\nte",code\n1,"a\n\n""b"", c",x\n\n2,"NA",007\n3,"""\n""",NA\n'
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))
    report = inspect(path, all_cells=True)
    assert report["structure"]["problems"] == []
    assert report["structure"]["pandas"]["columns"] == ["id", f"no{newline}te", "code"]
    assert [[(cell["row"], cell["line"], cell["raw"], cell["kind"]) for cell in column["cells"]]
            for column in report["columns"]] == [[], [(2, 7, "NA", "missing")], [(3, 8, "NA", "missing")]]
