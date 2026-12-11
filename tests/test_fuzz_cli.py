"""Bounded, offline fuzzing of twinread's own CLI contract."""

import contextlib
import csv
import io
import json

from hypothesis import HealthCheck, given, settings, strategies as st

from twinread.cli import main


FUZZ = settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
EXIT_CODES = {0, 1, 2, 3, 4}
REPORT_KEYS = {"tool", "version", "file", "versions", "libraries", "structure", "columns", "summary"}


def invoke(path, *options):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main([str(path), *options])
        except SystemExit as exc:
            code = exc.code
    return code, stdout.getvalue(), stderr.getvalue()


@FUZZ
@given(st.one_of(st.text(max_size=120), st.text(min_size=1000, max_size=3000),
                 st.sampled_from(["\x00", "\ud800", "\udfff", "--invalid", " ", "\r", "\n"])))
def test_arbitrary_cli_input_returns_documented_exit_code(value):
    code, _, _ = invoke(value, "--json")
    assert code in EXIT_CODES


def test_oversized_filename_is_bad_input():
    code, output, error = invoke("x" * 300, "--json")
    assert code == 3
    assert output == ""
    assert "twinread: error: cannot read" in error
    assert "File name too long" in error


@FUZZ
@given(st.binary(max_size=100))
def test_json_for_arbitrary_file_bytes_is_complete(tmp_path, payload):
    path = tmp_path / "input.csv"
    path.write_bytes(payload)
    code, output, stderr = invoke(path, "--json", "--all")
    assert code in {0, 1, 2}, stderr
    report = json.loads(output)
    assert set(report) == REPORT_KEYS
    assert set(report["versions"]) == {"pandas", "duckdb", "python", "twinread"}
    assert set(report["structure"]) == {"blocking", "problems", "pandas", "duckdb"}
    assert set(report["summary"]) == {"value_columns", "missing_columns", "type_columns", "equal_columns", "columns", "differ", "exit_code"}
    assert all(set(column) == {"index", "pandas_name", "duckdb_name", "pandas_type",
                               "duckdb_type", "kind", "missing_cells", "value_cells",
                               "cells", "first"} for column in report["columns"])


@FUZZ
@given(st.sampled_from(["\n", "\r\n", "\r"]),
       st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"), max_size=50))
def test_newline_variants_preserve_raw_na_and_line_number(tmp_path, newline, prefix):
    path = tmp_path / "lines.csv"
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator=newline)
    writer.writerows([("id", "payload", "marker"), (1, prefix, "word"), (2, "safe", "NA")])
    path.write_bytes(stream.getvalue().encode("utf-8"))
    code, output, stderr = invoke(path, "--json")
    assert code in {0, 1, 2}, stderr
    report = json.loads(output)
    assert set(report) == REPORT_KEYS
    if not report["structure"]["blocking"]:
        assert code == 1
        first = report["columns"][2]["first"]
        assert (first["row"], first["line"], first["raw"], first["kind"]) == (2, 3, "NA", "missing")


@FUZZ
@given(st.sampled_from([b"\xef\xbb\xbf", b"\xff", b"\xfe\xff", b"\xc3", b"\x00", b""]),
       st.binary(max_size=50))
def test_encoding_boundaries_return_json_or_documented_error(tmp_path, prefix, suffix):
    path = tmp_path / "encoding.csv"
    path.write_bytes(prefix + b"a,b\n1,NA\n" + suffix)
    code, output, stderr = invoke(path, "--json")
    assert code in {0, 1, 2, 4}, stderr
    if code != 4:
        assert set(json.loads(output)) == REPORT_KEYS
