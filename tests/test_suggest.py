"""The --suggest option: the printed reads are run, not only compared as text."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from twinread.core import compare_cell


ROOT = Path(__file__).resolve().parent.parent
FIXTURES = sorted(path.name for path in (ROOT / "tests/fixtures").glob("*.csv"))
OK, EDGE, DUP, SEMI = (f"tests/fixtures/{name}.csv" for name in ("ok", "edge", "dup", "semi"))


def run(*args, cwd=ROOT, encoding="utf-8"):
    return subprocess.run([sys.executable, "-m", "twinread.cli", *args], capture_output=True, encoding=encoding,
                          cwd=cwd, env={**os.environ, "PYTHONIOENCODING": encoding})


def printed_code(text):
    """Cut the two snippets out of a text report, exactly as a user would copy them."""
    start, middle, end = (text.index(mark) for mark in ("import pandas as pd\n", "import duckdb\n", "\nVerified by"))
    return text[start:middle], text[middle:end]


def execute(pandas_code, duckdb_code):
    """Run both snippets separately; return the frame, the relation and the number of differing cells."""
    pandas_space, duckdb_space = {}, {}
    exec(pandas_code, pandas_space)
    exec(duckdb_code, duckdb_space)
    frame, relation = pandas_space["df"], duckdb_space["rel"]
    rows = relation.fetchall()
    assert (len(frame), len(frame.columns)) == (len(rows), len(relation.columns))
    differing = sum(compare_cell(frame.iat[r, c], value) in {"missing", "value"}
                    for r, row in enumerate(rows) for c, value in enumerate(row))
    return frame, relation, rows, differing


def test_edge_prints_both_reads_and_they_agree(monkeypatch):
    result = run(EDGE, "--suggest")
    assert (result.returncode, result.stderr) == (1, "")
    assert "Suggestion: read as text in both engines: zip, code, status, big_id, note\n" in result.stdout
    assert result.stdout.endswith("\nVerified by reading the file again: 0 cells differ (was 13)\n")
    monkeypatch.chdir(ROOT)
    frame, relation, rows, differing = execute(*printed_code(result.stdout))
    assert differing == 0
    assert frame["zip"].tolist() == [row[1] for row in rows] == ["02134", "10001", "94105", "00501"]
    assert frame["big_id"][0] == rows[0][5] == "9007199254740993"
    assert frame["status"].tolist() == [row[3] for row in rows] == ["NA", "ok", "null", "None"]
    # Columns that already agreed keep their types.
    assert (str(frame["id"].dtype), str(frame["amount"].dtype)) == ("int64", "float64")
    types = dict(zip(relation.columns, map(str, relation.types)))
    assert (types["id"], types["amount"], types["when_iso"]) == ("BIGINT", "DOUBLE", "DATE")


HEADERS = ["it's", 'say "hi"', "back\\slash\\", "two\nlines", "郵遞區號", "  padded  ", "{x}", "a,b", "", "​hidden"]


@pytest.mark.parametrize("filename", ["plain.csv", "銷售 資料's.csv", "[a]*?.csv", "back\\slash.csv", "-dash.csv"])
@pytest.mark.parametrize("encoding", ["utf-8", "ascii"])
def test_printed_code_runs_with_awkward_names_and_paths(tmp_path, monkeypatch, filename, encoding):
    if os.name == "nt" and any(char in filename for char in '*?"\\'):
        pytest.skip("not a valid Windows file name")
    folder = tmp_path / "資料 夾"
    folder.mkdir()
    header = ",".join('"' + name.replace('"', '""') + '"' for name in HEADERS)
    (folder / filename).write_text(f"{header},n\n" + ",".join(["007"] * len(HEADERS)) + ",1\n"
                                   + ",".join(["NA"] * len(HEADERS)) + ",2\n", encoding="utf-8")
    result = run("--suggest", "--", str(folder / filename), encoding=encoding)
    assert (result.returncode, result.stderr) == (1, "")
    assert "0 cells differ (was 20)" in result.stdout
    frame, relation, rows, differing = execute(*printed_code(result.stdout))
    assert differing == 0
    assert rows == [("007",) * len(HEADERS) + (1,), ("NA",) * len(HEADERS) + (2,)]
    assert frame.values.tolist() == [list(row) for row in rows]
    # Each engine is given its own name for a column.
    assert (frame.columns[5], relation.columns[5]) == ("  padded  ", "padded")


@pytest.mark.skipif(os.name == "nt", reason="a backslash is a separator on Windows")
def test_path_duckdb_cannot_open_gets_no_code(tmp_path):
    # As a pattern this path would match the other file, so a suggestion could read the wrong data.
    (tmp_path / "a\\[1].csv").write_text("z\n01\n")
    (tmp_path / "a[1].csv").write_text("z\n01\n")
    result = run("a\\[1].csv", "--suggest", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout.splitlines()[-1].startswith("No suggestion. Fix this first: DuckDB cannot open a path")
    assert "read_csv(" not in result.stdout


def test_remaining_differences_are_named_and_not_called_fixed(tmp_path):
    path = tmp_path / "quote.csv"
    path.write_text('zip,q\n02134,"x"y\n10001,b\n')
    result = run(str(path), "--suggest")
    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout.endswith("\nVerified by reading the file again: 1 cell differs (was 2)\nNot fixed: q (1 cell)\n")
    assert execute(*printed_code(result.stdout))[3] == 1
    suggestion = json.loads(run(str(path), "--suggest", "--json").stdout)["suggestion"]
    assert suggestion["verification"] == {
        "cells_before": 2, "cells_after": 1,
        "columns_after": [{"index": 1, "pandas_name": "q", "duckdb_name": "q", "cells": 1}]}


def test_failed_reread_gives_no_code(monkeypatch):
    from twinread import core, suggest

    def fail(*args, **kwargs):
        raise RuntimeError("cannot read\nmore")

    monkeypatch.chdir(ROOT)
    report = core.inspect(EDGE)
    monkeypatch.setattr(suggest.duckdb, "read_csv", fail)
    result = suggest.suggest(report)
    assert (result["status"], result["reason"]) == ("failed", "RuntimeError: cannot read")
    assert (result["pandas"], result["duckdb"], result["verification"]) == (None, None, None)


def test_json_suggestion_holds_the_printed_code():
    text = run(EDGE, "--suggest").stdout
    report = json.loads(run(EDGE, "--suggest", "--json").stdout)
    suggestion = report["suggestion"]
    assert [code.strip() for code in printed_code(text)] == [suggestion["pandas"], suggestion["duckdb"]]
    assert (suggestion["status"], suggestion["reason"]) == ("suggested", None)
    assert [column["pandas_name"] for column in suggestion["columns"]] == ["zip", "code", "status", "big_id", "note"]
    assert suggestion["verification"] == {"cells_before": 13, "cells_after": 0, "columns_after": []}


@pytest.mark.parametrize("name", FIXTURES)
def test_option_only_adds_to_the_report(name):
    path = ROOT / "tests/fixtures" / name
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    plain, suggested = run(str(path)), run(str(path), "--suggest")
    assert suggested.returncode == plain.returncode
    assert suggested.stdout.startswith(plain.stdout + "\n")
    assert "uggestion" not in plain.stdout
    plain, suggested = run(str(path), "--json"), run(str(path), "--json", "--suggest")
    assert suggested.returncode == plain.returncode
    report = json.loads(suggested.stdout)
    del report["suggestion"]
    assert json.dumps(report) + "\n" == plain.stdout
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("payload,code,reasons", [
    # Repeated names alone never blocked the comparison, so the exit code stays 1.
    ("a,a\n01,NA\n", 1, ["column names are repeated: 'a'"]),
    ("a,a\n01,NA\n1,2,3\n", 2, ["pandas read failed", "Expected 2 fields in line 3, saw 3"]),
    ("a;b\n01;2\n", 2, ["column counts differ", "DuckDB split fields on ';', pandas on ','"]),
    ("a,b\n01,2,3\n02,3,4\n", None, ["pandas"]),
], ids=["repeated", "repeated-and-ragged", "semicolon", "long-rows"])
def test_structure_problem_gets_an_explanation_instead_of_code(tmp_path, payload, code, reasons):
    path = tmp_path / "input.csv"
    path.write_text(payload)
    result = run(str(path), "--suggest")
    assert result.returncode == run(str(path)).returncode
    assert code is None or result.returncode == code
    last = result.stdout.splitlines()[-1]
    assert last.startswith("No suggestion. Fix this first: ")
    assert all(reason in last for reason in reasons)
    assert "read_csv(" not in result.stdout
    suggestion = json.loads(run(str(path), "--suggest", "--json").stdout)["suggestion"]
    assert (suggestion["status"], suggestion["columns"]) == ("blocked", [])
    assert (suggestion["pandas"], suggestion["duckdb"], suggestion["verification"]) == (None, None, None)


def test_agreeing_file_has_nothing_to_fix(tmp_path):
    result = run(OK, "--suggest")
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, "Suggestion: nothing to fix")
    assert json.loads(run(OK, "--suggest", "--json").stdout)["suggestion"]["status"] == "nothing_to_fix"
    path = tmp_path / "names.csv"
    path.write_text(" a,b\n1,2\n")
    result = run(str(path), "--suggest")
    assert (result.returncode, result.stdout.splitlines()[-1]) == (
        1, "Suggestion: nothing to fix in the cells; only the column names differ")


def test_several_files_each_get_their_own_suggestion():
    paths = [OK, "not-here.csv", EDGE, DUP, SEMI]
    result = run(*paths, "--suggest")
    assert result.returncode == run(*paths).returncode == 3
    assert result.stderr == "twinread: error: cannot read not-here.csv: No such file or directory\n"
    assert result.stdout == "\n".join([*(run(path, "--suggest").stdout for path in paths if path != "not-here.csv"),
                                       "5 files: 1 agree, 2 differ, 1 cannot be compared, 1 unreadable\n"])
    files = json.loads(run(*paths, "--suggest", "--json").stdout)["files"]
    assert files[1] == {"file": "not-here.csv", "error": "No such file or directory"}
    assert [file["suggestion"]["status"] for file in files if "error" not in file] == [
        "nothing_to_fix", "suggested", "blocked", "blocked"]
    assert all("suggestion" not in file for file in json.loads(run(*paths, "--json").stdout)["files"])
