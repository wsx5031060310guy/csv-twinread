"""The --delimiter option, the next step for other delimiters, and files that are not UTF-8."""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from twinread import cli
from twinread.core import compare_cell, inspect


ROOT = Path(__file__).resolve().parent.parent
OK, EDGE, SEMI, RAGGED = (str(ROOT / f"tests/fixtures/{name}.csv") for name in ("ok", "edge", "semi", "ragged"))
posix_shell = pytest.mark.skipif(os.name == "nt", reason="the hint is quoted for a POSIX shell")


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "twinread.cli", *args], capture_output=True, encoding="utf-8",
                          cwd=cwd, env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def write(folder, name, content):
    (folder / name).write_bytes(content if isinstance(content, bytes) else content.encode())
    return name


def report_of(*args, cwd):
    result = run(*args, "--json", cwd=cwd)
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report["summary"]["exit_code"] == result.returncode
    return report


def test_semicolon_file_shows_the_zip_the_engines_read_differently(tmp_path):
    write(tmp_path, "s1.csv", "zip;name\n02134;Mei\n")
    result = run("--delimiter", ";", "s1.csv", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout.splitlines()[1:] == [
        "Rows: pandas 1, DuckDB 1; columns: pandas 2, DuckDB 2",
        "zip: int64 vs VARCHAR (value); missing=0, value=1; first row=1, line=2, raw='02134', pandas=2134, DuckDB='02134'"]
    report = report_of("--delimiter", ";", "s1.csv", cwd=tmp_path)
    assert (report["delimiter"], report["structure"]["duckdb"]["delimiter"]) == (";", ";")
    assert report["structure"]["problems"] == []


@pytest.mark.parametrize("option,character", [
    (";", ";"), ("tab", "\t"), ("\t", "\t"), ("|", "|"), (" ", " "), ("\\", "\\"), ("'", "'"), (",", ",")])
def test_delimiter_inside_quotes_stays_in_the_field(tmp_path, option, character):
    text = 'zip;name\n10001;"p;q"\n\n02134;"x\ny;z"\n00501;NA\n'
    write(tmp_path, "data.csv", text.replace(";", character))
    report = report_of("--delimiter", option, "--all", "data.csv", cwd=tmp_path)
    assert (report["delimiter"], report["structure"]["blocking"], report["structure"]["problems"]) == (character, False, [])
    zips, names = report["columns"]
    assert [(cell["line"], cell["raw"], cell["pandas"], cell["duckdb"]) for cell in zips["cells"]] == [
        (4, "02134", "2134", "'02134'"), (6, "00501", "501", "'00501'")]
    assert [(cell["line"], cell["raw"], cell["pandas"], cell["duckdb"]) for cell in names["cells"]] == [
        (6, "NA", None, "'NA'")]


def test_delimiter_applies_to_every_file(tmp_path):
    names = [write(tmp_path, "a.csv", "zip\tname\n02134\tMei\n"), write(tmp_path, "b.csv", 'id\tname\n1\t"x\ty"\n')]
    result = run("--delimiter", "tab", *names, cwd=tmp_path)
    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout == "\n".join([*(run("--delimiter", "tab", name, cwd=tmp_path).stdout for name in names),
                                       "2 files: 1 agree, 1 differ, 0 cannot be compared, 0 unreadable\n"])
    files = json.loads(run("--delimiter", "tab", "--json", *names, cwd=tmp_path).stdout)["files"]
    assert [file["delimiter"] for file in files] == ["\t", "\t"]
    assert [len(file["columns"]) for file in files] == [2, 2]


@pytest.mark.parametrize("option,character", [(";", ";"), ("tab", "\t"), ("|", "|"), ("\\", "\\"), ("'", "'")])
def test_suggested_code_runs_and_agrees(tmp_path, monkeypatch, option, character):
    write(tmp_path, "data.csv", 'zip;name;n\n02134;"p;q";1\n00501;NA;2\n'.replace(";", character))
    result = run("--delimiter", option, "--suggest", "data.csv", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout.endswith("\nVerified by reading the file again: 0 cells differ (was 3)\n")
    start, middle, end = (result.stdout.index(mark) for mark in ("import pandas", "import duckdb", "\nVerified by"))
    pandas_code, duckdb_code = result.stdout[start:middle], result.stdout[middle:end]
    assert f"    sep={character!r},\n" in pandas_code
    assert f"    delimiter={character!r},\n" in duckdb_code
    monkeypatch.chdir(tmp_path)
    space = {}
    exec(pandas_code, space)
    exec(duckdb_code, space)
    rows = space["rel"].fetchall()
    assert rows == [("02134", f"p{character}q", 1), ("00501", "NA", 2)]
    assert space["df"].values.tolist() == [list(row) for row in rows]
    assert all(compare_cell(a, b) == "equal" for a_row, b_row in zip(space["df"].values.tolist(), rows) for a, b in zip(a_row, b_row))


def test_repeated_names_are_found_with_the_delimiter(tmp_path):
    write(tmp_path, "data.csv", "a;a\n01;NA\n")
    result = run("--delimiter", ";", "--suggest", "data.csv", cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout.endswith("No suggestion. Fix this first: column names are repeated: 'a'\n")


@pytest.mark.parametrize("path", [OK, EDGE, RAGGED])
def test_wrong_delimiter_says_that_only_one_column_was_read(path):
    result = run("--delimiter", ";", path)
    assert (result.returncode, result.stderr) == (1, "")
    assert "Structure: only one column was read with the delimiter ';'; check that the file uses it\n" in result.stdout
    assert "columns: pandas 1, DuckDB 1\n" in result.stdout
    assert "agree on every cell" not in result.stdout
    assert "Try:" not in result.stdout


@pytest.mark.parametrize("value", ["", ";;", '"', "\n", "\r", "；", "é", "TAB", "\\t"])
@pytest.mark.parametrize("paths", [[OK], [OK, EDGE]])
def test_invalid_delimiter_is_a_usage_error(value, paths):
    result = run("--delimiter", value, *paths)
    assert (result.returncode, result.stdout) == (3, "")
    assert "one ASCII character other than a double quote or a line break, or the word tab" in result.stderr


def test_missing_value_and_help():
    assert run(OK, "--delimiter").returncode == 3
    text = " ".join(run("--help").stdout.split())
    assert "--delimiter CHAR field separator for both engines and for every file given" in text


@posix_shell
@pytest.mark.parametrize("name", ["s1.csv", "my data.csv", "it's \"new\".csv", "-dash.csv", "$HOME;ls.csv", "銷售.csv"])
@pytest.mark.parametrize("character,option", [(";", "';'"), ("\t", "tab"), ("|", "'|'")])
def test_next_step_can_be_pasted_into_a_shell(tmp_path, name, character, option):
    write(tmp_path, name, "zip;name\n02134;Mei\n10001;Ann\n".replace(";", character))
    result = run("--", name, cwd=tmp_path)
    assert (result.returncode, result.stderr) == (2, "")
    last = result.stdout.splitlines()[-1]
    assert last.startswith(f"Try: twinread --delimiter {option} ")
    # Let a real shell split the command, with twinread replaced by this interpreter.
    command = last.removeprefix("Try: twinread")
    pasted = subprocess.run(["sh", "-c", f"{shlex.quote(sys.executable)} -m twinread.cli{command}"], capture_output=True,
                            encoding="utf-8", cwd=tmp_path, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert (pasted.returncode, pasted.stderr) == (1, "")
    assert pasted.stdout.startswith(f"{name} — ")
    assert "raw='02134'" in pasted.stdout


@pytest.mark.parametrize("name,safe", [
    ("my data.csv", True), ("it's & new;(1).csv", True), ("$(calc).csv", False), ("$HOME.csv", False), ("a`n.csv", False),
    ("%PATH%.csv", False), ("a\u201c;calc;\u201d.csv", False), ("a\u201e;calc.csv", False)])
@pytest.mark.parametrize("payload,command", [
    (b"zip;name\n02134;Mei\n10001;Ann\n", 'Try: twinread --delimiter ";" "{0}.csv"'),
    (b"a,b\n1,\xa5\n", 'iconv -f ENCODING -t UTF-8 "{0}.csv" > "{0}.utf8.csv"')], ids=["delimiter", "encoding"])
def test_windows_next_step_never_holds_a_name_the_shell_could_expand(
        tmp_path, monkeypatch, capsys, name, safe, payload, command):
    write(tmp_path, name, payload)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "os", SimpleNamespace(name="nt"))
    assert cli.main([name]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == command.format(name.removesuffix(".csv") if safe else "PATH")
    # Only the heading, which is not a command, still shows the real name.
    assert safe or not any(name in line for line in lines[1:])
    assert any(line.startswith("Replace PATH.csv ") for line in lines) != safe


@posix_shell
def test_next_step_for_agreeing_files_and_when_pandas_fails(tmp_path):
    write(tmp_path, "agree.csv", "a;b\n1;x\n2;y\n")
    assert run("agree.csv", cwd=tmp_path).stdout.endswith("\nTry: twinread --delimiter ';' agree.csv\n")
    write(tmp_path, "fails.csv", 'a;b\n1;x\n2;"p, q"\n')
    assert run("fails.csv", cwd=tmp_path).stdout.endswith("\nTry: twinread --delimiter ';' fails.csv\n")
    # One data row that agrees with that delimiter has nothing more to show; tests/single_file_baseline.json fixes this output.
    assert "Try:" not in run(SEMI).stdout
    # The suggestion follows the report, which already has the next step.
    assert "\nTry: twinread --delimiter ';' agree.csv\n\nNo suggestion." in run("agree.csv", "--suggest", cwd=tmp_path).stdout


@pytest.mark.parametrize("payload,byte,offset,line,utf16", [
    ("name,city\nMei,台北\n".encode("big5"), "0xa5", 14, 2, False),
    ("a,b\n1,2\n".encode("utf-16-le").join([b"\xff\xfe", b""]), "0xff", 0, 1, True),
    ("a,b\n1,2\n".encode("utf-16-be").join([b"\xfe\xff", b""]), "0xfe", 0, 1, True),
    ("a,b\n1,2\n".encode("utf-32-le").join([b"\xff\xfe\x00\x00", b""]), "0xff", 0, 1, False),
    (b"a,b\n" + b"1,2\n" * 30000 + b"3,\xa5\n", "0xa5", 120006, 30002, False),
    (b"\xef\xbb\xbfa,b\r\n1,2\r\n3,\xe5\x8f", "0xe5", 15, 3, False),
    (b"a;b\r1;2\r3;\xa5\r", "0xa5", 10, 3, False),
    # The comma, the letter and the parenthesis after the broken character are valid, so they are not the invalid byte.
    (b"name,city\ncaf\xe9,Oslo\n", "0xe9", 13, 2, False),
    (b"a,b\n1,\xe4\xb8,x\n", "0xe4", 6, 2, False),
    (b"a,b\n1,\xf0\x9f\x98A\n", "0xf0", 6, 2, False),
    (b"a,b\n1,\xe2\x28\xa1\n", "0xe2", 6, 2, False),
], ids=["big5", "utf-16-le", "utf-16-be", "utf-32-le", "last-line", "cut-off-character", "semicolon-cr",
        "lead-byte-then-comma", "two-of-three-bytes", "three-of-four-bytes", "lead-byte-then-parenthesis"])
@pytest.mark.parametrize("options", [[], ["--delimiter", ";"]])
def test_file_that_is_not_utf8_is_named_with_the_position(tmp_path, payload, byte, offset, line, utf16, options):
    write(tmp_path, "my data.csv", payload)
    report = report_of(*options, "my data.csv", cwd=tmp_path)
    expected = f"File is not valid UTF-8: the first invalid byte is {byte} at byte offset {offset} (line {line})"
    if utf16:
        expected += "; the file starts with a UTF-16 byte order mark, so it is UTF-16"
    assert [problem for problem in report["structure"]["problems"] if "UTF" in problem] == [expected]
    result = run(*options, "my data.csv", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (2, "")
    assert f"Structure: {expected}\n" in result.stdout
    assert "\nConvert the file to UTF-8 first." in result.stdout
    if os.name != "nt":
        assert result.stdout.endswith("\niconv -f ENCODING -t UTF-8 'my data.csv' > 'my data.utf8.csv'\n")
    assert not any(name in result.stdout.lower() for name in ("big5", "cp950", "gbk", "latin", "shift", "1252", "utf-32"))


def test_compressed_or_valid_files_are_not_called_wrongly_encoded(tmp_path):
    import gzip
    write(tmp_path, "ragged.csv.gz", gzip.compress(Path(RAGGED).read_bytes()))
    for path in (str(tmp_path / "ragged.csv.gz"), RAGGED):
        result = run(path)
        assert result.returncode == 2
        assert "UTF-8" not in result.stdout.replace(path, "")


@pytest.mark.parametrize("text,blocking,problems", [
    # pandas drops the empty first field here, as it does with commas.
    ("zip\tn\r02\tx\r\r\t4\r5\t6\r", False, "blank line before a row that starts with the delimiter"),
    ('zip\tn\n1\t "x\ty"\n', False, "spaces before an opening quote"),
    ("a\tb\n1\t2\t3\t4\n5\t6\t7\t8\n", True, "rows with more fields than the header: 2, first at line 2 (4 instead of 2)"),
], ids=["dropped-field", "spaced-quote", "uneven"])
def test_structure_causes_use_the_given_delimiter(tmp_path, text, blocking, problems):
    write(tmp_path, "data.csv", text)
    structure = inspect(tmp_path / "data.csv", delimiter="\t")["structure"]
    assert structure["blocking"] == blocking
    assert any(problem.startswith(problems) for problem in structure["problems"]), structure["problems"]


@pytest.mark.parametrize("text", [
    "a,b\n1,2\n# note\n3,4\n", "title\n\na,b\n1,2\n3,4\n", "a,b\n1,2,\n3,4,\n", "a,b\n1,2\n3,4,,\n",
])
@pytest.mark.parametrize("character", [";", "\t"])
def test_skipped_lines_and_extra_delimiters_are_named_as_for_commas(tmp_path, text, character):
    def problems(delimiter):
        source = tmp_path / "source.csv"
        source.write_text(text.replace(",", delimiter), encoding="utf-8")
        return inspect(source, delimiter=delimiter)["structure"]["problems"]

    expected = [problem.replace("extra commas", "extra delimiters") for problem in problems(",")]
    assert expected
    assert problems(character) == expected


@pytest.mark.parametrize("character", [" ", "\\"])
def test_awkward_delimiters_with_quote_problems_do_not_crash(tmp_path, character):
    write(tmp_path, "data.csv", 'a;b\n1;"x\\"y;z"\n2; "k;m"\n'.replace(";", character))
    assert run("--delimiter", character, "data.csv", cwd=tmp_path).returncode in {1, 2}


def test_reports_without_the_option_have_no_new_fields():
    report = json.loads(run(EDGE, "--json").stdout)
    assert "delimiter" not in report
    assert run(EDGE).stdout.count("\n") == 9


def test_line_of_only_delimiters_before_the_data_is_the_header_not_a_blank_line(tmp_path):
    write(tmp_path, "data.csv", "\t\nx\tword\ny\tNA\n")
    report = report_of("--delimiter", "tab", "data.csv", cwd=tmp_path)
    assert report["structure"]["pandas"]["rows"] == report["structure"]["duckdb"]["rows"] == 2
    first = report["columns"][1]["first"]
    assert (first["row"], first["line"], first["raw"], first["duckdb"]) == (2, 3, "NA", "'NA'")
