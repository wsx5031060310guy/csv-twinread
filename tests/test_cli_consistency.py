"""Compatibility additions from the twinread CLI comparison."""

import json
import subprocess
import sys
from importlib.metadata import version

import pytest


def run(*args):
    return subprocess.run([sys.executable, "-m", "twinread.cli", *args], capture_output=True, text=True)


@pytest.mark.parametrize("command", ["twinread", "csv-twinread"])
def test_version_flag_uses_package_name_and_installed_version(command):
    result = subprocess.run([sys.executable, "-m", "tests.invoke_entrypoint", command,
                             "--version"], capture_output=True, text=True)
    assert result.returncode == 0
    assert result.stdout == f"csv-twinread {version('csv-twinread')}\n"
    assert result.stderr == ""


@pytest.mark.parametrize("fixture,code,columns,differ,statuses", [
    ("ok.csv", 0, 2, 0, ["ok", "ok"]),
    ("edge.csv", 1, 12, 5, ["ok", "ok"]),
    ("dup.csv", 1, 3, 0, ["ok", "ok"]),
    ("ragged.csv", 2, 0, 0, ["error", "ok"]),
])
def test_json_adds_common_metadata_without_dropping_existing_fields(fixture, code, columns, differ, statuses):
    result = run(f"tests/fixtures/{fixture}", "--json")
    assert result.returncode == code, result.stderr
    report = json.loads(result.stdout)
    assert report["tool"] == "csv-twinread"
    assert report["version"] == version("csv-twinread")
    assert report["versions"]["twinread"] == report["version"]
    assert report["summary"]["exit_code"] == code
    assert report["summary"]["columns"] == columns
    assert report["summary"]["differ"] == differ
    assert [item["name"] for item in report["libraries"]] == ["pandas", "duckdb"]
    assert [item["status"] for item in report["libraries"]] == statuses
    for item in report["libraries"]:
        assert set(item) == {"name", "status", "version", "reason"}
        assert item["version"] == report["versions"][item["name"]]
        assert item["reason"] == report["structure"][item["name"]]["error"]


@pytest.mark.parametrize("missing", ["pandas", "duckdb"])
def test_missing_required_dependency_is_usage_error_without_traceback(missing):
    result = subprocess.run([sys.executable, "-m", "tests.blocked_import", missing],
                            capture_output=True, text=True)
    assert result.returncode == 3
    assert result.stdout == ""
    assert result.stderr == f"twinread: error: {missing} is not installed\n"


@pytest.mark.parametrize("path,reason", [
    ("not-here.csv", "No such file or directory"),
    ("tests/fixtures", "not a regular file"),
])
def test_unreadable_file_error_names_path_and_reason(path, reason):
    result = run(path)
    assert result.returncode == 3
    assert result.stdout == ""
    assert result.stderr.startswith(f"twinread: error: cannot read {path}:")
    assert reason in result.stderr


def test_help_describes_version_and_csv_path():
    result = run("--help")
    assert result.returncode == 0
    assert "PATH" in result.stdout
    assert "show the version and exit" in result.stdout
