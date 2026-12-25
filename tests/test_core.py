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


INDEX_PROBLEM = "pandas used the first {} field(s) of each row as its index, shifting its columns"
MIXED_LINE_ENDINGS = {
    "crlf-header": (b"a,b\r\n1,x\n2,NA\r\n3,y\n", "mixed line endings: 2 CRLF, 2 LF"),
    "lf-header": (b"a,b\n1,x\r\n2,NA\n3,y\r\n", "mixed line endings: 2 CRLF, 2 LF"),
    "quoted-newline-not-counted": (b'a,b\r\n1,"x\ny"\r\n2,NA\n', "mixed line endings: 2 CRLF, 1 LF"),
    "only-in-blank-tail": (b"a,b\r\n1,x\r\n2,NA\r\n\n\n", "mixed line endings: 3 CRLF, 2 LF"),
}


@pytest.mark.parametrize("payload,note", MIXED_LINE_ENDINGS.values(), ids=MIXED_LINE_ENDINGS)
def test_mixed_line_endings_are_named_when_duckdb_fails(tmp_path, payload, note):
    path = tmp_path / "mixed.csv"
    path.write_bytes(payload)
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, ["DuckDB read failed", note])
    assert structure["pandas"]["error"] is None


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("lines,blank,first", [
    ([b"a", b"x", b"NA", b"", b"", b""], 3, 4),
    ([b"a", b'"x', b'y"', b"NA", b"", b""], 2, 5),
    ([b"a", b"x", b"", b"NA", b""], 2, 3),
], ids=["tail", "after-quoted-newline", "middle-and-tail"])
def test_blank_lines_are_named_when_duckdb_counts_them_as_rows(tmp_path, newline, lines, blank, first):
    path = tmp_path / "tail.csv"
    path.write_bytes(newline.join(lines) + newline)
    structure = inspect(path)["structure"]
    assert structure["blocking"] is True
    assert structure["duckdb"]["rows"] - structure["pandas"]["rows"] == blank
    assert structure["problems"] == ["row counts differ", f"blank lines: {blank}, first at line {first}; DuckDB reads each as a NULL row in a one-column file"]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_blank_tail_of_multi_column_file_is_still_compared(tmp_path, newline):
    path = tmp_path / "tail.csv"
    path.write_bytes(newline.join([b"a,b", b"1,x", b"2,NA", b"", b"", b""]))
    report = inspect(path)
    assert report["structure"]["problems"] == []
    first = report["columns"][1]["first"]
    assert (first["row"], first["line"], first["raw"], first["kind"]) == (2, 3, "NA", "missing")


@pytest.mark.parametrize("payload,notes", [
    (b"a,b,c\n1,x,NA\n2,y\n3\n", ["rows with fewer fields than the header: 2, first at line 3 (2 instead of 3)"]),
    (b"a,b,c\r\n1,NA\r\n2,y,z\r\n", ["rows with fewer fields than the header: 1, first at line 2 (2 instead of 3)"]),
    (b"a,b\n1,NA,3\n2,y\n", [INDEX_PROBLEM.format(1), "rows with more fields than the header: 1, first at line 2 (3 instead of 2)"]),
], ids=["fewer", "fewer-first-row", "more-first-row"])
def test_ragged_rows_are_located(tmp_path, payload, notes):
    path = tmp_path / "ragged.csv"
    path.write_bytes(payload)
    structure = inspect(path)["structure"]
    assert structure["blocking"] is True
    assert structure["problems"] == ["column counts differ", *notes]


def test_longer_later_row_keeps_pandas_error_location(tmp_path):
    path = tmp_path / "ragged.csv"
    path.write_bytes(b"a,b\r\n1,NA\r\n2,y,z\r\n")
    structure = inspect(path)["structure"]
    assert structure["problems"] == ["pandas read failed"]
    assert "Expected 2 fields in line 3, saw 3" in structure["pandas"]["error"]


@pytest.mark.parametrize("payload,kinds", [
    (b"a,b\n1,1,\n2,2,\n", ["equal", "missing"]),
    (b"a,b\n0,0,\n1,1,\n", ["equal", "missing"]),
    (b"a,b\n,,\n,,\n", ["type", "type"]),
    (b"a,b\r\n1,NA,\r\n2,y,\r\n\r\n", ["value", "missing"]),
], ids=["same-values", "default-looking-index", "all-blank", "crlf-tail"])
def test_extra_trailing_field_reports_shifted_pandas_columns(tmp_path, payload, kinds):
    path = tmp_path / "long.csv"
    path.write_bytes(payload)
    report = inspect(path)
    assert report["structure"]["blocking"] is False
    assert report["structure"]["problems"] == [INDEX_PROBLEM.format(1)]
    assert [column["kind"] for column in report["columns"]] == kinds


def test_two_extra_fields_report_shift_and_column_counts(tmp_path):
    path = tmp_path / "long.csv"
    path.write_bytes(b"a,b\n1,NA,3,4\n2,y,4,5\n")
    structure = inspect(path)["structure"]
    assert structure["problems"] == [
        "column counts differ", INDEX_PROBLEM.format(2),
        "rows with more fields than the header: 2, first at line 2 (4 instead of 2)"]


@pytest.mark.parametrize("delimiter", [";", "\t"], ids=["semicolon", "tab"])
@pytest.mark.parametrize("text,problems", [
    ("a;b\n1;x\n2;NA\n", ["column counts differ"]),
    ("a;b\n", ["column counts differ"]),
    ("a;b\n1,5;x\n2,5;NA\n", ["column counts differ", INDEX_PROBLEM.format(1)]),
    ('a;b\n1;x\n2;"p, q"\n', ["pandas read failed"]),
    ("a;b,c\n1;x,y\n2;z,NA\n", ["delimiters differ"]),
], ids=["plain", "header-only", "decimal-comma", "comma-in-quotes", "same-column-count"])
def test_other_delimiter_is_named_and_blocks(tmp_path, delimiter, text, problems):
    path = tmp_path / "delimiter.csv"
    path.write_bytes(text.replace(";", delimiter).encode())
    report = inspect(path)
    assert report["structure"]["duckdb"].get("delimiter") == delimiter
    assert len(report["structure"]["duckdb"]["columns"]) == 2
    assert (report["structure"]["blocking"], report["structure"]["problems"]) == (True, problems)
    assert report["columns"] == []


SPACED_QUOTE = "spaces before an opening quote: pandas does not treat the field as quoted, DuckDB does; first at line {}"


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("text,blocking,problems", [
    ('a,b\n1, "x,y"\n2, "NA"\n', False, [INDEX_PROBLEM.format(1), SPACED_QUOTE.format(2)]),
    ('a,b\n1,z\n\n2, "x,y" \n3,NA\n', True, ["pandas read failed", SPACED_QUOTE.format(4)]),
    ('a,b\n1,z\n2, "x\ny"\n3,NA\n', True, ["row counts differ", SPACED_QUOTE.format(3)]),
    ('a, "b,c"\n1,2\n', True, ["column counts differ", SPACED_QUOTE.format(1)]),
], ids=["comma-first-row", "comma-later-row", "line-break", "header"])
def test_spaces_before_opening_quote_are_named(tmp_path, newline, text, blocking, problems):
    path = tmp_path / "spaced.csv"
    path.write_bytes(text.replace("\n", newline).encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (blocking, problems)


def test_spaces_around_quotes_that_keep_the_shape_are_compared(tmp_path):
    path = tmp_path / "spaced.csv"
    path.write_bytes(b'a,b,c\n1, "x","y" \n2, "NA","5" \n')
    report = inspect(path, all_cells=True)
    assert report["structure"]["problems"] == []
    assert [[(cell["line"], cell["raw"], cell["duckdb"]) for cell in column["cells"]] for column in report["columns"]] == [
        [], [(2, ' "x"', "'x'"), (3, ' "NA"', "'NA'")], [(2, "y ", "'y'"), (3, "5 ", "'5'")]]


@pytest.mark.parametrize("payload", [b"", b"\xef\xbb\xbf", b"\n", b"\r\n\r\n", b"  \n"],
                         ids=["zero-bytes", "bom-only", "lf", "crlf", "spaces"])
def test_file_without_header_or_rows_is_named(tmp_path, payload):
    path = tmp_path / "empty.csv"
    path.write_bytes(payload)
    report = inspect(path)
    structure = report["structure"]
    assert structure["blocking"] is True
    assert structure["problems"] == ["pandas read failed", "the file has no header and no data rows"]
    assert (structure["pandas"]["rows"], structure["pandas"]["columns"]) == (None, [])
    assert structure["pandas"]["error"].startswith("EmptyDataError")
    assert report["columns"] == []


@pytest.mark.parametrize("payload", [b"a,b", b"a,b\n", b"a,b\r\n", b"\xef\xbb\xbfa,b\n", b'"a","b"\n\n'],
                         ids=["no-newline", "lf", "crlf", "bom", "quoted-blank-tail"])
def test_header_only_file_compares_as_zero_rows(tmp_path, payload):
    path = tmp_path / "header.csv"
    path.write_bytes(payload)
    report = inspect(path)
    assert (report["structure"]["blocking"], report["structure"]["problems"]) == (False, [])
    for engine in ("pandas", "duckdb"):
        assert (report["structure"][engine]["rows"], report["structure"][engine]["columns"]) == (0, ["a", "b"])
    assert [(column["kind"], column["first"]) for column in report["columns"]] == [("equal", None)] * 2


@pytest.mark.parametrize("payload,line", [(b"1,2", 1), (b"1,2\n", 1), (b"\r\n2025,2026\r\n", 2), (b"1,2\n3,4\n", 1)],
                         ids=["no-newline", "lf", "crlf-after-blank", "with-data"])
def test_numeric_header_read_as_data_is_named(tmp_path, payload, line):
    path = tmp_path / "header.csv"
    path.write_bytes(payload)
    structure = inspect(path)["structure"]
    assert structure["duckdb"]["rows"] == structure["pandas"]["rows"] + 1
    assert structure["blocking"] is True
    assert structure["problems"] == ["row counts differ", f"DuckDB found no header and read line {line} as data"]


SPACES_HEADER = "line {} holds only spaces or tabs: pandas skips it, DuckDB reads it as the header"


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("text,line", [
    ("  \na,b\n1,NA\n2,x\n", 3),
    ("\n \t\n  \na,b\n1,NA\n2,x\n", 5),
], ids=["one", "several"])
def test_whitespace_line_before_header_keeps_raw_text_and_line(tmp_path, newline, text, line):
    path = tmp_path / "spaces.csv"
    path.write_bytes(text.replace("\n", newline).encode())
    report = inspect(path)
    assert report["structure"]["problems"] == []
    first = report["columns"][1]["first"]
    assert (first["row"], first["line"], first["raw"], first["kind"]) == (1, line, "NA", "missing")


@pytest.mark.parametrize("text,problems", [
    ("  \nx\nNA\n", ["row counts differ", SPACES_HEADER.format(1)]),
    ("\n\t\nx\nNA\n", ["row counts differ", SPACES_HEADER.format(2)]),
    ("  \na,b,c\n1,2\n", ["column counts differ", "row counts differ", SPACES_HEADER.format(1),
                          "rows with fewer fields than the header: 1, first at line 3 (2 instead of 3)"]),
    ("  \n1,2\n3,4\n", ["row counts differ", "DuckDB found no header and read line 2 as data"]),
    ("  \na,b\n1,NA,3\n2,y,4\n", ["column counts differ", INDEX_PROBLEM.format(1),
                                  "rows with more fields than the header: 2, first at line 3 (3 instead of 2)"]),
], ids=["one-column", "after-blank", "ragged", "numeric-header", "index"])
def test_whitespace_line_before_header_is_not_blamed_on_other_lines(tmp_path, text, problems):
    path = tmp_path / "spaces.csv"
    path.write_bytes(text.encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, problems)


@pytest.mark.parametrize("text,problems", [
    ("\n1\n2\n", ["DuckDB found no header and read line 2 as data"]),
    ("\n\n1\n2\n3\n", ["DuckDB found no header and read line 3 as data"]),
    ("\n1\n\n2\n", ["DuckDB found no header and read line 2 as data",
                     "blank lines: 1, first at line 3; DuckDB reads each as a NULL row in a one-column file"]),
    ("  \n1\n2\n", [SPACES_HEADER.format(1)]),
], ids=["one-empty", "two-empty", "blank-between-rows", "spaces"])
def test_empty_line_before_numeric_column_is_not_called_the_header(tmp_path, text, problems):
    path = tmp_path / "numbers.csv"
    path.write_bytes(text.encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, ["row counts differ", *problems])


def test_quoted_whitespace_header_is_a_column_name(tmp_path):
    path = tmp_path / "spaces.csv"
    path.write_bytes(b'"  "\nx\nNA\n')
    report = inspect(path)
    assert report["structure"]["problems"] == ["column names differ"]
    first = report["columns"][0]["first"]
    assert (first["row"], first["line"], first["raw"]) == (2, 3, "NA")


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("text,line", [
    ('a,b\n1,x\n2,"y', 3),
    ('a,b\n1,x\n2,"y\n', 3),
    ('a,b\n\n1,"x\ny"\n2,"z\n3,w\n', 5),
    ('a,b\n1,"x""\n', 2),
    ('a,"b\n1,x\n', 1),
    ('a;b\n1;x\n"2;y\n', 3),
], ids=["no-newline", "last-row", "swallows-rows", "escaped-quote", "header", "other-delimiter"])
def test_unclosed_quote_is_located(tmp_path, newline, text, line):
    path = tmp_path / "quote.csv"
    path.write_bytes(text.replace("\n", newline).encode())
    report = inspect(path)
    assert report["structure"]["blocking"] is True
    assert report["structure"]["problems"] == [
        "pandas read failed", f"unclosed quote: the record starting at line {line} runs to the end of the file"]
    assert report["columns"] == []


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_spaces_around_quotes_are_named_when_duckdb_finds_no_header(tmp_path, newline):
    path = tmp_path / "spaced.csv"
    path.write_bytes('1, "x,y" \n2, "z,w" \n'.replace("\n", newline).encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, [
        "column counts differ", "row counts differ", SPACED_QUOTE.format(1),
        "DuckDB found no header and read line 1 as data"])


DROPPED_FIELD = ("blank line before a row that starts with a comma: with CR line endings pandas drops the empty "
                 "first field, DuckDB keeps it; rows: {}, first at line {}")


@pytest.mark.parametrize("text,blocking,problems", [
    ("a,b,c\r\r,x,NA\r1,2,3\r\r,y,z\r", False, [DROPPED_FIELD.format(2, 3)]),
    ("a,b\r1,x\r\r,\r2,y\r", True, ["row counts differ", DROPPED_FIELD.format(1, 4)]),
    ("\r,b\r1,x\r", True, ["column counts differ", "row counts differ", INDEX_PROBLEM.format(1),
                           DROPPED_FIELD.format(1, 2), "DuckDB found no header and read line 2 as data"]),
    ("a,b\r\r,x,y\r", True, ["column counts differ", DROPPED_FIELD.format(1, 3),
                             "rows with more fields than the header: 1, first at line 3 (3 instead of 2)"]),
], ids=["shifted-values", "row-lost", "header", "no-index"])
def test_field_dropped_after_blank_cr_line_is_named(tmp_path, text, blocking, problems):
    path = tmp_path / "cr.csv"
    path.write_bytes(text.encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (blocking, problems)


@pytest.mark.parametrize("text", [
    "a,b\r1,x\r\r2,y\r", 'a,b\r\r"",x\r', "a,b\r\r ,x\r", 'a,b\r"p\r\r,q",x\r', "a,b\r,x\r",
    "a,b\n\n,x\n", "a,b\r\n\r\n,x\r\n",
], ids=["value", "quoted-empty", "space", "inside-quotes", "no-blank", "lf", "crlf"])
def test_kept_first_field_is_not_called_dropped(tmp_path, text):
    path = tmp_path / "cr.csv"
    path.write_bytes(text.encode())
    report = inspect(path)
    assert report["structure"]["problems"] == []
    assert [column["value_cells"] + column["missing_cells"] for column in report["columns"]] == [0, 0]


ESCAPED_QUOTE = "backslash before a quote: DuckDB reads it as an escaped quote, pandas ends the field there; first at line {}"


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,blocking,problems", [
    ('a,b\n1,"x\\"y,z"\n2,NA\n', False, [INDEX_PROBLEM.format(1), ESCAPED_QUOTE.format(2)]),
    ('a,b\n1,z\n\n2,"say \\"hi, you\\""\n3,NA\n', True, ["pandas read failed", ESCAPED_QUOTE.format(4)]),
    ('a,b\n1,z\n2,"x\\""\n3,NA\n', True, ["pandas read failed", ESCAPED_QUOTE.format(3)]),
    ('a,b\n1,"x\\"\ny"\n2,NA\n', True, ["row counts differ", ESCAPED_QUOTE.format(2)]),
    ('a,"b\\"c,d"\n1,2\n', True, ["column counts differ", ESCAPED_QUOTE.format(1)]),
    ('a,b\nC:\\,z\n"C:\\\\","x\\"y,z"\n', True, ["pandas read failed", ESCAPED_QUOTE.format(3)]),
], ids=["comma-first-row", "comma-later-row", "not-unclosed", "line-break", "header", "other-backslashes"])
def test_backslash_before_quote_is_named(tmp_path, newline, text, blocking, problems):
    path = tmp_path / "escaped.csv"
    path.write_bytes(text.replace("\n", newline).encode())
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (blocking, problems)


def test_field_ending_in_backslash_is_not_called_an_escape(tmp_path):
    path = tmp_path / "paths.csv"
    path.write_bytes(b'a,b\n"C:\\dir\\",NA\n"D:\\",x\n')
    report = inspect(path)
    assert report["structure"]["problems"] == []
    assert [column["kind"] for column in report["columns"]] == ["equal", "missing"]


@pytest.mark.parametrize("payload,row", [
    (b"\r,\r", 2), (b" \r\r,\r", 3), (b"\xef\xbb\xbf\r, \r\r", 2),
], ids=["comma", "spaces-line", "bom"])
def test_cr_header_dropped_by_pandas_is_not_called_missing(tmp_path, payload, row):
    path = tmp_path / "cr_header.csv"
    path.write_bytes(payload)
    structure = inspect(path)["structure"]
    assert structure["pandas"]["error"].startswith("EmptyDataError")
    assert structure["problems"] == ["pandas read failed", DROPPED_FIELD.format(1, row)]


def test_cr_field_dropped_before_pandas_fails_is_named(tmp_path):
    path = tmp_path / "cr_failed.csv"
    path.write_bytes(b",b\r\r,5,5\r,,5\r")
    structure = inspect(path)["structure"]
    assert structure["pandas"]["error"].startswith("ParserError")
    assert DROPPED_FIELD.format(1, 3) in structure["problems"]


def test_cr_header_skipped_by_pandas_is_not_called_an_index(tmp_path):
    path = tmp_path / "cr_skipped.csv"
    path.write_bytes(b"\r,\r1,2\r")
    structure = inspect(path)["structure"]
    assert structure["pandas"]["columns"] == ["1", "2"]
    assert structure["problems"] == ["row counts differ", DROPPED_FIELD.format(1, 2)]


def test_cr_quoted_field_left_after_drop_still_counts_as_header(tmp_path):
    path = tmp_path / "cr_quoted.csv"
    path.write_bytes(b'\r,""\r1,2\r')
    assert INDEX_PROBLEM.format(1) in inspect(path)["structure"]["problems"]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,count,first", [
    (b"a\n  \n", 1, 2),
    (b"a\n \n  \n", 2, 2),
    (b'a\nx\n" "\n  \ny\n', 1, 4),
    (b"a\0\n\0\n \t\n\0 \n", 1, 3),
], ids=["header-only", "header-only-two", "quoted-spaces-kept", "nul-is-not-blank"])
def test_spaces_lines_in_one_column_file_are_named(tmp_path, newline, text, count, first):
    path = tmp_path / "spaces_lines.csv"
    path.write_bytes(text.replace(b"\n", newline))
    structure = inspect(path)["structure"]
    assert structure["duckdb"]["rows"] - structure["pandas"]["rows"] == count
    assert structure["problems"] == [
        "row counts differ",
        f"lines of only spaces or tabs: {count}, first at line {first}; "
        "pandas skips them, DuckDB reads each as a row in a one-column file"]


COMMENTS = "lines starting with '#': {}, first at line {}; DuckDB skips them as comments, pandas does not"
SKIPPED = "DuckDB starts reading at line {}: it skips {} earlier line(s) that pandas does not skip, first at line {}"
NO_HEADER = "DuckDB found no header and read line {} as data"
TRAILING_COMMA = "rows with extra commas at the end: {}, first at line {} ({} fields instead of {}); pandas stops at the extra field, {}"
DROPS_FIELD = "DuckDB drops it"
ONE_COLUMN = "DuckDB reads each line as one column"


def write_csv(path, text, newline):
    path.write_bytes(text.replace("\n", newline).encode())
    return path


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,rows,note", [
    ("a,b\n1,x\n2,y,\n", 2, TRAILING_COMMA.format(1, 3, 3, 2, DROPS_FIELD)),
    ('a,b\n1,"p\nq"\n\n2,y,\n3,z,\n', 3, TRAILING_COMMA.format(2, 5, 3, 2, DROPS_FIELD)),
    ("a\nx\ny,\n", 2, TRAILING_COMMA.format(1, 3, 2, 1, DROPS_FIELD)),
    ("a,b,\n1,x,\n2,y,,\n", 2, TRAILING_COMMA.format(1, 3, 4, 3, DROPS_FIELD)),
    ("a,b\n1,x\n2,y,\n3,z\n4,w,,\n", 4, TRAILING_COMMA.format(2, 3, 3, 2, ONE_COLUMN)),
    ("a,b\n1,x,\n2,y,,\n3,z\n", 3, TRAILING_COMMA.format(1, 3, 4, 3, ONE_COLUMN)),
    ("a,b\n1,x\n2,y,,\n", 1, TRAILING_COMMA.format(1, 3, 4, 2, "DuckDB skips the header and starts reading at line 3")),
], ids=["last-row", "after-multiline-and-blank", "one-column", "header-too", "one-column-fallback", "first-row-too", "header-lost"])
def test_trailing_comma_that_stops_pandas_is_named(tmp_path, newline, text, rows, note):
    structure = inspect(write_csv(tmp_path / "comma.csv", text, newline))["structure"]
    assert structure["pandas"]["error"].startswith("ParserError")
    assert structure["duckdb"]["rows"] == rows
    assert (structure["blocking"], structure["problems"]) == (True, ["pandas read failed", note])


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,rows,problems", [
    ("a,b\n1,x\n# end\n", (2, 1), ["row counts differ", COMMENTS.format(1, 3)]),
    ("a,b\n#1,x\n\n# n, m\n2,y\n", (3, 1), ["row counts differ", COMMENTS.format(2, 2)]),
    ("a,b\n # n\n1,x\n # m\n", (3, 1), ["row counts differ", COMMENTS.format(2, 2)]),
    ('a,b\n"# q",1\n# n\n2,3\n', (3, 2), ["row counts differ", COMMENTS.format(1, 3)]),
    ("a,b,\n# n\n1,x,\n", (2, 1), ["row counts differ", COMMENTS.format(1, 2)]),
    ("# n, m, o\na,b\n1,x\n2,y\n", (3, 2), ["column counts differ", "row counts differ", COMMENTS.format(1, 1)]),
    ("#a,b\n# n\n2,y\n", (2, 1), ["row counts differ", COMMENTS.format(2, 1), NO_HEADER.format(3)]),
    ("a,b\n# n\n1,x\n2,y,\n", (None, 2), ["pandas read failed", COMMENTS.format(1, 2),
                                          TRAILING_COMMA.format(1, 4, 3, 2, DROPS_FIELD)]),
    ("a;b\n# n\n1;x\n", (2, 1), ["column counts differ", "row counts differ", COMMENTS.format(1, 2)]),
], ids=["last-line", "several", "indented", "quoted-hash-is-data", "trailing-commas", "above-header", "commented-header",
        "trailing-comma-row", "other-delimiter"])
def test_comment_lines_only_duckdb_skips_are_named(tmp_path, newline, text, rows, problems):
    structure = inspect(write_csv(tmp_path / "comment.csv", text, newline))["structure"]
    assert (structure["pandas"]["rows"], structure["duckdb"]["rows"]) == rows
    assert (structure["blocking"], structure["problems"]) == (True, problems)


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,rows", [
    ("1,2\n# c\n3,4\n", 2),
    ("1,x\n # s\n", 1),
    ("a,b,\n# note\n", 1),
], ids=["numeric-header", "indented", "header-only"])
def test_comment_line_and_lost_header_are_not_compared_out_of_step(tmp_path, newline, text, rows):
    """DuckDB drops the comment but keeps the header as data, so equal row counts hide shifted rows."""
    report = inspect(write_csv(tmp_path / "comment.csv", text, newline))
    structure = report["structure"]
    assert structure["pandas"]["rows"] == structure["duckdb"]["rows"] == rows
    assert (structure["blocking"], structure["problems"]) == (True, [COMMENTS.format(1, 2), NO_HEADER.format(1)])
    assert report["columns"] == []


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,problems", [
    ("# note\na,b\n1,x\n2,y\n", ["column counts differ", "row counts differ", INDEX_PROBLEM.format(1), SKIPPED.format(2, 1, 1)]),
    ("\n# n1\n\n# n2\na,b\n1,x\n2,y\n", ["pandas read failed", SKIPPED.format(5, 2, 2)]),
    ("# note\n1,2\n3,4\n", ["column counts differ", INDEX_PROBLEM.format(1), SKIPPED.format(2, 1, 1), NO_HEADER.format(2)]),
], ids=["comment", "comments-and-blanks", "numeric-header"])
def test_lines_duckdb_skips_at_the_top_are_named(tmp_path, newline, text, problems):
    structure = inspect(write_csv(tmp_path / "top.csv", text, newline))["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, problems)


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,rows,problems", [
    ("a,b\n# note\n", (1, 0), ["row counts differ", COMMENTS.format(1, 2)]),
    ("a,b\n#", (1, 0), ["row counts differ", COMMENTS.format(1, 2)]),
    ("# note\na,b\n", (1, 0), ["column counts differ", "row counts differ", INDEX_PROBLEM.format(1), SKIPPED.format(2, 1, 1)]),
    ("# n1\n# n2\na,b\n", (None, 0), ["pandas read failed", SKIPPED.format(3, 2, 1)]),
], ids=["comment-below", "bare-hash", "comment-above", "two-above"])
def test_header_only_file_with_comments_explains_row_counts(tmp_path, newline, text, rows, problems):
    structure = inspect(write_csv(tmp_path / "header.csv", text, newline))["structure"]
    assert (structure["pandas"]["rows"], structure["duckdb"]["rows"]) == rows
    assert structure["duckdb"]["columns"] == ["a", "b"]
    assert (structure["blocking"], structure["problems"]) == (True, problems)


@pytest.mark.parametrize("text", ["#a,b\n#1,x\n2,y\n", "a,b\n1,#x\n2,y # z\n", 'a,b\n1,"p\n# q"\n2,y\n', "a\n# n\nx\n", "#a,b\n"],
                         ids=["same-width", "inside-field", "inside-quotes", "one-column", "header-only"])
def test_hash_that_both_engines_read_as_data_is_not_called_a_comment(tmp_path, text):
    report = inspect(write_csv(tmp_path / "hash.csv", text, "\n"))
    assert report["structure"]["problems"] == []
    assert {column["kind"] for column in report["columns"]} == {"equal"}


def test_comment_lines_in_gzip_file_do_not_break_the_report(tmp_path):
    import gzip

    path = tmp_path / "comment.csv.gz"
    path.write_bytes(gzip.compress(b"a,b\n# n\n1,x\n"))
    structure = inspect(path)["structure"]
    assert (structure["blocking"], structure["problems"]) == (True, ["row counts differ"])


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,columns,notes", [
    ('"title\nmore"\na,b\n1,2\n3,4\n', ["a", "b"], [SKIPPED.format(3, 1, 1)]),
    ('"t1\nt2\nt3"\n\na,b,c\n1,2,3\n3,4,5\n', ["a", "b", "c"], [SKIPPED.format(5, 1, 1)]),
    ('# n\n"# n\nm"\na,b\nw0,w1\n10,11\n', ["w0", "w1"], [COMMENTS.format(1, 1), SKIPPED.format(5, 2, 2)]),
    ('"t\nu",z\na,b\nx0,"p1\nq",\nx10,x11\n', ['u"', "z"], [SKIPPED.format(2, 1, 1)]),
], ids=["multiline-title", "three-lines-and-blank", "comment-not-counted", "quotes-not-seen"])
def test_first_line_duckdb_reads_after_multiline_records(tmp_path, newline, text, columns, notes):
    """DuckDB counts skipped records, but lines when it does not see the double quotes; comments never count."""
    structure = inspect(write_csv(tmp_path / "skip.csv", text, newline))["structure"]
    assert structure["duckdb"]["columns"] == columns
    assert [problem for problem in structure["problems"] if "skip" in problem and "index" not in problem] == notes


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("text,notes", [
    ("a,b\n0,1\n10,11,z\n20,21,,\n30,31\n", []),
    ('"t\nu",z\na,b\n0,w1,z\n10,w11,\n20,x21,z\n', []),
    ("a,b\n0,1\n10,11,,\n20,21,z\n30,31\n", [TRAILING_COMMA.format(1, 3, 4, 2, ONE_COLUMN)]),
    ('a,b\n1,"p\nq"\n2,y,\n3,w,z\n', [TRAILING_COMMA.format(1, 4, 3, 2, "DuckDB skips the header and starts reading at line 4")]),
    ('a,b\nw0,w1\nx10,"p11\nq",\nx20,"p21\nq"\nx30,31,,\n',
     [TRAILING_COMMA.format(2, 3, 3, 2, "DuckDB skips the header and starts reading at line 7")]),
], ids=["other-field-first", "other-field-first-header-lost", "comma-first", "comma-first-after-multiline", "quotes-not-seen"])
def test_trailing_comma_is_blamed_only_for_the_row_pandas_stops_at(tmp_path, newline, text, notes):
    structure = inspect(write_csv(tmp_path / "comma.csv", text, newline))["structure"]
    assert structure["pandas"]["error"].startswith("ParserError")
    assert (structure["blocking"], structure["problems"]) == (True, ["pandas read failed", *notes])
