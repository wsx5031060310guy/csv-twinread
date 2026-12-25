"""Several CSV paths in one run, the unchanged single-file output, and the pre-commit hook."""

import json
import os
import platform
import re
import subprocess
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
BASELINE = json.loads((ROOT / "tests/single_file_baseline.json").read_text(encoding="utf-8"))
OK, EDGE, SEMI = (f"tests/fixtures/{name}.csv" for name in ("ok", "edge", "semi"))
MISSING = "tests/fixtures/not-here.csv"


def run(*args, cwd=ROOT, command=("-m", "twinread.cli"), **options):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, *command, *args], capture_output=True, encoding="utf-8",
                          cwd=cwd, env=env, **options)


def summary_line(files, agree=0, differ=0, cannot_compare=0, unreadable=0):
    return (f"{files} files: {agree} agree, {differ} differ, "
            f"{cannot_compare} cannot be compared, {unreadable} unreadable\n")


def test_one_agreeing_and_one_differing_file_exit_one_with_both_reports():
    result = run(OK, EDGE)
    assert result.returncode == 1, result.stderr
    assert result.stderr == ""
    assert result.stdout == "\n".join([run(OK).stdout, run(EDGE).stdout, summary_line(2, agree=1, differ=1)])


@pytest.mark.parametrize("name", sorted(BASELINE))
@pytest.mark.parametrize("mode,options", [("text", []), ("json", ["--json"]), ("json_all", ["--json", "--all"])])
def test_single_file_output_is_byte_identical_to_the_output_before_multi_file_support(name, mode, options):
    # The baseline was recorded with the single-path CLI; only the versions of the run are filled in.
    expected = (BASELINE[name][mode].replace("@PYTHON@", platform.python_version())
                .replace("@TWINREAD@", version("csv-twinread")))
    result = subprocess.run([sys.executable, "-m", "twinread.cli", f"tests/fixtures/{name}", *options],
                            capture_output=True, cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert result.stdout.replace(os.linesep.encode(), b"\n") == expected.encode("utf-8")
    assert (result.returncode, result.stderr) == (BASELINE[name]["exit_code"], b"")


@pytest.mark.parametrize("args,error", [
    ([MISSING], f"twinread: error: cannot read {MISSING}: No such file or directory\n"),
    (["tests/fixtures"], "twinread: error: cannot read tests/fixtures: not a regular file\n"),
])
@pytest.mark.parametrize("options", [[], ["--json"]])
def test_single_unreadable_file_keeps_its_error(args, error, options):
    result = run(*args, *options)
    assert (result.returncode, result.stdout, result.stderr) == (3, "", error)


def test_mixed_files_json_keeps_order_reports_and_counts():
    result = run(OK, MISSING, EDGE, SEMI, "--json")
    assert result.returncode == 3
    assert result.stderr == f"twinread: error: cannot read {MISSING}: No such file or directory\n"
    assert result.stdout.count("\n") == 1
    report = json.loads(result.stdout)
    assert list(report) == ["tool", "version", "files", "summary"]
    assert (report["tool"], report["version"]) == ("csv-twinread", version("csv-twinread"))
    assert report["files"] == [
        json.loads(run(OK, "--json").stdout),
        {"file": MISSING, "error": "No such file or directory"},
        json.loads(run(EDGE, "--json").stdout),
        json.loads(run(SEMI, "--json").stdout),
    ]
    assert report["summary"] == {"files": 4, "agree": 1, "differ": 1, "cannot_compare": 1, "unreadable": 1,
                                 "exit_code": 3}


def test_mixed_files_text_reports_readable_files_and_exits_three():
    result = run(MISSING, OK, "tests/fixtures", EDGE, SEMI)
    assert result.returncode == 3
    assert result.stderr.splitlines() == [
        f"twinread: error: cannot read {MISSING}: No such file or directory",
        "twinread: error: cannot read tests/fixtures: not a regular file",
    ]
    assert result.stdout == "\n".join([run(OK).stdout, run(EDGE).stdout, run(SEMI).stdout,
                                       summary_line(5, agree=1, differ=1, cannot_compare=1, unreadable=2)])


@pytest.mark.parametrize("paths,code", [
    ([OK, "tests/fixtures/blank.csv"], 0), ([EDGE, OK], 1), ([SEMI, EDGE, OK], 2), ([MISSING, OK], 3),
    ([MISSING, MISSING], 3),
])
def test_exit_code_is_the_highest_of_any_file_whatever_the_order(paths, code):
    assert [run(*paths).returncode, run(*reversed(paths)).returncode] == [code, code]


def test_all_lists_cells_for_every_file():
    report = json.loads(run(EDGE, EDGE, "--json", "--all").stdout)
    assert [len(file["columns"][1]["cells"]) for file in report["files"]] == [2, 2]


def test_same_file_twice_is_reported_twice():
    result = run(EDGE, EDGE)
    assert result.returncode == 1, result.stderr
    single = run(EDGE).stdout
    assert result.stdout == "\n".join([single, single, summary_line(2, differ=2)])


def test_names_with_spaces_chinese_and_leading_hyphens(tmp_path):
    names = ["-dash.csv", "--json", "銷售 資料.csv"]
    for name in names:
        (tmp_path / name).write_text("id,note\n1,x\n2,NA\n", encoding="utf-8")
    result = run("--json", "--", *names, cwd=tmp_path)
    assert (result.returncode, result.stderr) == (1, "")
    report = json.loads(result.stdout)
    assert [file["file"] for file in report["files"]] == names
    assert [file["columns"][1]["first"]["raw"] for file in report["files"]] == ["NA"] * 3
    text = run("--", *names, cwd=tmp_path)
    assert text.returncode == 1
    assert [line.split(" — ")[0] for line in text.stdout.splitlines() if " — " in line] == names


def test_missing_dependency_with_several_files_has_no_report():
    code = ("import runpy, sys; sys.modules['duckdb'] = None; "
            "sys.argv = ['twinread', *sys.argv[1:]]; runpy.run_module('twinread.cli', run_name='__main__')")
    result = run(OK, EDGE, command=("-c", code))
    assert (result.returncode, result.stdout, result.stderr) == (3, "", "twinread: error: duckdb is not installed\n")


@pytest.mark.parametrize("options", [[], ["--json"]])
def test_output_failure_outranks_an_unreadable_file(monkeypatch, capsys, options):
    from twinread.cli import main

    class FailedOutput:
        def write(self, value):
            raise OSError("output unavailable")

    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(sys, "stdout", FailedOutput())
    assert main([MISSING, OK, EDGE, *options]) == 4
    assert capsys.readouterr().err.splitlines() == [
        f"twinread: error: cannot read {MISSING}: No such file or directory",
        "twinread: output failed: OSError",
    ]


def test_invalid_option_with_several_files_is_a_usage_error():
    result = run(OK, EDGE, "--invalid")
    assert (result.returncode, result.stdout) == (3, "")
    assert result.stderr.endswith("twinread: error: unrecognized arguments: --invalid\n")


def test_pre_commit_hook_runs_an_installed_command_on_csv_files():
    # The file is flat, so a line pattern is enough and no YAML package is needed.
    hook = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    assert re.findall(r"^- id: (.+)$", hook, re.M) == ["csv-twinread"]
    fields = dict(re.findall(r"^  (\w+): (.+)$", hook, re.M))
    assert (fields["language"], fields["types"]) == ("python", "[csv]")
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert fields["entry"] in scripts


def test_pre_commit_hook_accepts_a_file_name_with_a_leading_hyphen(tmp_path):
    # pre-commit runs entry, then args, then the file names.
    hook = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    args = re.search(r"^  args: (\[.*?\])", hook, re.M)
    (tmp_path / "-data.csv").write_text("id,note\n1,x\n", encoding="utf-8")
    result = run(*json.loads(args[1] if args else "[]"), "-data.csv", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout.startswith("-data.csv — ")
