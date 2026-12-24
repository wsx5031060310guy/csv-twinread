import json
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest


def run(*args):
    return subprocess.run([sys.executable, "-m", "twinread.cli", *args], capture_output=True, text=True)


def test_cli_runs_without_installed_scripts_on_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    result = run("tests/fixtures/edge.csv", "--json")
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["columns"][1]["first"]["raw"] == "02134"


@pytest.mark.parametrize("name,code", [
    ("edge.csv", 1), ("blank_diff.csv", 1), ("blank.csv", 0),
    ("bom.csv", 0), ("multiline.csv", 0), ("ok.csv", 0),
    ("dup.csv", 1), ("semi.csv", 2), ("ragged.csv", 2),
])
def test_exit_codes(name, code):
    result = run(f"tests/fixtures/{name}")
    assert result.returncode == code, result.stderr


def test_text_report():
    result = run("tests/fixtures/edge.csv")
    assert "pandas 3.1.2" in result.stdout
    assert "DuckDB 2.0.1" in result.stdout
    assert "zip:" in result.stdout
    assert "raw='02134'" in result.stdout
    assert "first row=1, line=2" in result.stdout
    assert "when_iso:" in result.stdout
    assert run("tests/fixtures/ok.csv").stdout.endswith("pandas and DuckDB agree on every cell.\n")


def test_json_report_and_all():
    result = run("tests/fixtures/edge.csv", "--json", "--all")
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["versions"]["pandas"] == "3.1.2"
    assert report["versions"]["duckdb"] == "2.0.1"
    assert report["columns"][1]["kind"] == "value"
    assert report["columns"][1]["cells"][0] == report["columns"][1]["first"]
    assert len(report["columns"][1]["cells"]) == 2


def test_missing_file_and_invalid_option():
    assert run("not-here.csv").returncode == 3
    assert run("--invalid").returncode == 3


def test_invalid_option_writes_usage_to_stderr_only():
    result = run("--json", "--invalid")
    assert result.returncode == 3
    assert result.stdout == ""
    assert "usage: twinread" in result.stderr


def test_help_explains_options_and_exit_codes():
    result = run("--help")
    assert result.returncode == 0
    assert "CSV file to compare" in result.stdout
    assert "every differing cell in --json output" in result.stdout
    assert "Exit codes:" in result.stdout


def test_duckdb_error_raised_only_at_fetch_is_a_read_failure(tmp_path):
    # DuckDB samples early rows; the bad value at row 30001 fails at fetchall.
    path = tmp_path / "late.csv"
    path.write_text("id,v\n" + "".join(f"{i},{i}\n" for i in range(1, 30001)) + "30001,abc\n")
    result = run(str(path), "--json")
    assert result.returncode == 2, result.stderr
    report = json.loads(result.stdout)
    assert report["structure"]["duckdb"]["error"].startswith("ConversionException")


def test_package_name_is_also_a_command():
    # Preserve both installed command aliases used by the README and skill.
    result = subprocess.run([sys.executable, "-m", "tests.invoke_entrypoint",
                             "csv-twinread", "tests/fixtures/ok.csv"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "pandas and DuckDB agree on every cell." in result.stdout


def test_reported_version_matches_installed_package():
    from importlib.metadata import version
    report = json.loads(run("tests/fixtures/ok.csv", "--json").stdout)
    assert report["versions"]["twinread"] == version("csv-twinread")


def test_dst_fallback_csv_exits_type_only_in_new_york(tmp_path):
    path = tmp_path / "tz.csv"
    path.write_text("id,ts\n1,2026-03-08T02:30:00-05:00\n2,2026-11-01T01:30:00-05:00\n3,2026-11-01T01:30:00-04:00\n4,2026-11-01T05:30:00Z\n")
    result = subprocess.run([sys.executable, "-m", "twinread.cli", str(path), "--json"], capture_output=True, text=True,
                            env={**os.environ, "TZ": "America/New_York"})
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["columns"][1]["kind"], report["columns"][1]["value_cells"]) == ("type", 0)


@pytest.mark.parametrize("encoding,json_output", [("cp1252", True), ("ascii", False)])
def test_output_under_restricted_encoding_keeps_result(tmp_path, encoding, json_output):
    path = tmp_path / "cjk.csv"
    path.write_text("名稱,值\n台北,NA\n")
    args = [sys.executable, "-m", "twinread.cli", str(path)] + (["--json"] if json_output else [])
    result = subprocess.run(args, capture_output=True, env={**os.environ, "PYTHONIOENCODING": encoding})
    assert result.returncode == 1, result.stderr.decode(errors="replace")
    assert b"UnicodeEncodeError" not in result.stderr
    if json_output:
        report = json.loads(result.stdout)
        assert report["columns"][0]["pandas_name"] == "名稱"
        assert report["columns"][1]["first"]["raw"] == "NA"
    else:
        assert b"raw='NA'" in result.stdout


def test_failed_stdout_uses_distinct_exit_code(tmp_path, monkeypatch):
    from twinread.cli import main

    path = tmp_path / "ok.csv"
    path.write_text("id\n1\n")

    class FailedOutput:
        def write(self, value):
            raise OSError("output unavailable")

        def flush(self):
            raise OSError("output unavailable")

    monkeypatch.setattr(sys, "stdout", FailedOutput())
    assert main([str(path)]) == 4


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="requires /dev/full")
def test_failed_stdout_flush_exits_four_without_shutdown_error():
    with open("/dev/full", "wb") as sink:
        result = subprocess.run([sys.executable, "-m", "twinread.cli", "tests/fixtures/ok.csv"], stdout=sink,
                                stderr=subprocess.PIPE, text=True)
    assert result.returncode == 4
    assert result.stderr.strip() == "twinread: output failed: OSError"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX file descriptors")
def test_closed_stdout_reports_output_failure_without_traceback():
    def close_stdout():
        os.close(1)

    result = subprocess.run([sys.executable, "-m", "twinread.cli", "tests/fixtures/ok.csv"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            preexec_fn=close_stdout)
    assert result.returncode == 4
    assert result.stderr.strip() == "twinread: output failed: AttributeError"


def test_failed_stdout_and_stderr_still_exit_four():
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    try:
        result = subprocess.run([sys.executable, "-m", "twinread.cli", "tests/fixtures/ok.csv"], stdout=write_fd, stderr=write_fd)
    finally:
        os.close(write_fd)
    assert result.returncode == 4


def test_main_keeps_callers_stdout_on_output_failure(monkeypatch):
    from twinread.cli import main

    class FailedOutput:
        def write(self, value):
            raise OSError("output unavailable")

        def flush(self):
            raise OSError("output unavailable")

    output = FailedOutput()
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["tests/fixtures/ok.csv"]) == 4
    assert sys.stdout is output


def test_main_keeps_callers_stdout_encoding_policy(monkeypatch):
    from twinread.cli import main

    output = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["tests/fixtures/ok.csv"]) == 0
    assert sys.stdout is output
    assert output.errors == "strict"
    assert b"agree on every cell" in output.buffer.getvalue()


def test_cli_json_timezone_display_is_utc(tmp_path):
    path = tmp_path / "tz.csv"
    path.write_text("id,ts\n1,2026-11-01T01:30:00-05:00\n2,2026-11-01T01:30:00\n")
    result = subprocess.run([sys.executable, "-m", "twinread.cli", str(path), "--json"], capture_output=True, text=True,
                            env={**os.environ, "TZ": "Asia/Taipei"})
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    first = report["columns"][1]["first"]
    assert (first["row"], first["line"], first["raw"]) == (2, 3, "2026-11-01T01:30:00")
    assert first["duckdb"] == "datetime.datetime(2026, 10, 31, 17, 30, tzinfo=datetime.timezone.utc)"


BOM = b"\xef\xbb\xbf"


@pytest.mark.parametrize("payload,name,line", [
    (BOM + b'id,"no\nte"\n1,"x ""y"""\n2,NA\n', r"no\nte", 4),
    (BOM + b'id,"no\r\nte"\r\n1,"x\r\ny"\r\n2,NA\r\n', r"no\r\nte", 5),
    (b'id,"say ""hi""\n\nthere"\n1,x\n2,NA\n', r'say "hi"\n\nthere', 5),
    (BOM + BOM + b'note,id\n"x\n""y""",1\nNA,2\n', r"\ufeffnote", 4),
], ids=["bom-newline", "bom-crlf", "escaped-quote-newline", "leftover-bom"])
def test_text_report_keeps_each_column_on_one_visible_line(tmp_path, payload, name, line):
    path = tmp_path / "header.csv"
    path.write_bytes(payload)
    result = run(str(path))
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert len(lines) == 3
    assert lines[2].startswith(f"{name}: str vs VARCHAR (missing); missing=1, value=0; first row=2, line={line}, raw='NA'")


def test_json_report_keeps_exact_header_with_newline_and_quotes(tmp_path):
    path = tmp_path / "header.csv"
    path.write_bytes(BOM + b'id,"say ""hi""\nthere"\n1,x\n2,NA\n')
    result = run(str(path), "--json")
    column = json.loads(result.stdout)["columns"][1]
    assert column["pandas_name"] == column["duckdb_name"] == 'say "hi"\nthere'


def test_text_report_leaves_printable_header_unchanged(tmp_path):
    path = tmp_path / "header.csv"
    path.write_text('id,"姓　名 ""a\\n"""\n1,x\n2,NA\n', encoding="utf-8")
    assert run(str(path)).stdout.splitlines()[2].startswith('姓　名 "a\\n": str vs VARCHAR (missing)')


def test_all_blank_rows_longer_than_header_do_not_report_agreement(tmp_path):
    path = tmp_path / "long.csv"
    path.write_bytes(b"a,b\n,,\n,,\n")
    result = run(str(path))
    assert result.returncode == 1, result.stderr
    assert "agree on every cell" not in result.stdout
    assert "Structure: pandas used the first 1 field(s) of each row as its index" in result.stdout


def test_text_report_names_mixed_line_endings(tmp_path):
    path = tmp_path / "mixed.csv"
    path.write_bytes(b"a,b\r\n1,x\n2,NA\r\n")
    result = run(str(path))
    assert result.returncode == 2, result.stderr
    assert "Structure: mixed line endings: 2 CRLF, 1 LF" in result.stdout.splitlines()


@pytest.mark.parametrize("payload,line", [
    (b"a;b\n1;2\n", "Structure: DuckDB split fields on ';', pandas on ','"),
    (b"a\tb\n", "Structure: DuckDB split fields on '\\t', pandas on ','"),
    (b"", "Structure: the file has no header and no data rows"),
], ids=["semicolon", "tab-header-only", "zero-bytes"])
def test_text_report_names_delimiter_and_empty_file(tmp_path, payload, line):
    path = tmp_path / "input.csv"
    path.write_bytes(payload)
    result = run(path)
    assert (result.returncode, result.stderr) == (2, "")
    assert line in result.stdout.splitlines()


def test_text_report_does_not_mention_the_shared_delimiter():
    assert "split fields" not in run("tests/fixtures/edge.csv").stdout
    assert "split fields" not in run("tests/fixtures/ragged.csv").stdout


@pytest.mark.parametrize("payload,names,column", [
    (b"id,name,id\n1,a,x\n2,b,NA\n", ["column 3 is 'id.1' in pandas, 'id_1' in DuckDB"], "id.1"),
    (b"id,name,ID\n1,a,x\n2,b,NA\n", ["column 3 is 'ID' in pandas, 'ID_1' in DuckDB"], "ID"),
    (b"  ,name,  \n1,a,x\n2,b,NA\n", ["column 1 is '  ' in pandas, 'column0' in DuckDB",
                                      "column 3 is '  .1' in pandas, 'column2' in DuckDB"], "'  .1'"),
], ids=["duplicate", "duplicate-ignoring-case", "whitespace"])
def test_text_report_names_columns_the_engines_renamed(tmp_path, payload, names, column):
    path = tmp_path / "header.csv"
    path.write_bytes(payload)
    result = run(str(path))
    assert result.returncode == 1, result.stderr
    lines = result.stdout.splitlines()
    assert lines[1:-2] == ["Structure: column names differ", *(f"Structure: {name}" for name in names)]
    assert lines[-1].startswith(f"{column}: str vs VARCHAR (missing); missing=1, value=0; first row=2, line=3, raw='NA'")
