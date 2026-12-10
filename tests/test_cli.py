import json
import subprocess

import pytest


def run(*args):
    return subprocess.run(["twinread", *args], capture_output=True, text=True)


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


def test_duckdb_error_raised_only_at_fetch_is_a_read_failure(tmp_path):
    # DuckDB 只取樣前段就定型別；第 30001 列的 abc 要到 fetchall 才報錯
    path = tmp_path / "late.csv"
    path.write_text("id,v\n" + "".join(f"{i},{i}\n" for i in range(1, 30001)) + "30001,abc\n")
    result = run(str(path), "--json")
    assert result.returncode == 2, result.stderr
    report = json.loads(result.stdout)
    assert report["structure"]["duckdb"]["error"].startswith("ConversionException")


def test_package_name_is_also_a_command():
    # 讓 `uvx csv-twinread FILE` 可以直接跑（README 與 SKILL.md 都這樣寫）
    result = subprocess.run(["csv-twinread", "tests/fixtures/ok.csv"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_reported_version_matches_installed_package():
    from importlib.metadata import version
    report = json.loads(run("tests/fixtures/ok.csv", "--json").stdout)
    assert report["versions"]["twinread"] == version("csv-twinread")
