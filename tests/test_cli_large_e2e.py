"""End-to-end CLI checks with temporary, thousands-row CSV files."""

import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest


ROOT = Path(__file__).resolve().parent.parent
ROWS = 3_200


@pytest.fixture(scope="module")
def large_csv_cli_files():
    # TemporaryDirectory removes both large CSVs even if an assertion fails.
    with tempfile.TemporaryDirectory(prefix="twinread-large-") as directory:
        paths = [Path(directory) / name for name in ("agree.csv", "differ.csv")]
        for differing, path in enumerate(paths):
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(["id", "姓名", "quoted_note", "status", "other_status"])
                for number in range(1, ROWS + 1):
                    writer.writerow([
                        number,
                        f"台北, Alice {number}" if number % 2 else f"Taipei, 李 {number}",
                        f'He said "hello", 第 {number} 列',
                        "NA" if differing else "active",
                        "N/A" if differing else "ready",
                    ])
        yield paths


def run(*args, input=None):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "twinread.cli", *map(str, args)],
                          cwd=ROOT, env=env, capture_output=True, text=True, input=input, timeout=90)


def test_large_csv_cli_agreement_in_text_and_json(large_csv_cli_files):
    path = large_csv_cli_files[0]
    text = run(path)
    machine = run(path, "--json")
    assert (text.returncode, machine.returncode) == (0, 0)
    assert (text.stderr, machine.stderr) == ("", "")
    assert f"Rows: pandas {ROWS}, DuckDB {ROWS}" in text.stdout
    assert text.stdout.endswith("pandas and DuckDB agree on every cell.\n")
    assert machine.stdout.count("\n") == 1
    report = json.loads(machine.stdout)
    assert report["summary"]["exit_code"] == 0
    assert report["structure"]["pandas"]["rows"] == report["structure"]["duckdb"]["rows"] == ROWS
    assert report["summary"]["differ"] == 0


def test_large_csv_cli_all_cells_are_complete_and_formats_agree(large_csv_cli_files):
    path = large_csv_cli_files[1]
    with path.open(newline="", encoding="utf-8") as stream:
        source_rows = list(csv.reader(stream))
    assert len(source_rows) == ROWS + 1
    for row in (1, ROWS // 2, ROWS):
        assert source_rows[row][1] == (f"台北, Alice {row}" if row % 2 else f"Taipei, 李 {row}")
        assert source_rows[row][2] == f'He said "hello", 第 {row} 列'
    text = run(path)
    normal = run(path, "--json")
    all_cells = run(path, "--json", "--all")
    assert (text.returncode, normal.returncode, all_cells.returncode) == (1, 1, 1)
    assert (text.stderr, normal.stderr, all_cells.stderr) == ("", "", "")
    assert f"Rows: pandas {ROWS}, DuckDB {ROWS}" in text.stdout
    assert "status:" in text.stdout and "other_status:" in text.stdout
    assert text.stdout.count(f"(missing); missing={ROWS}, value=0") == 2
    assert normal.stdout.count("\n") == all_cells.stdout.count("\n") == 1
    brief, full = json.loads(normal.stdout), json.loads(all_cells.stdout)
    assert brief["summary"] == full["summary"]
    assert full["summary"]["exit_code"] == 1
    assert full["summary"]["missing_columns"] == full["summary"]["differ"] == 2
    assert [column["pandas_name"] for column in full["columns"] if column["kind"] == "missing"] == [
        "status", "other_status"]
    for index, raw in ((3, "NA"), (4, "N/A")):
        brief_column, full_column = brief["columns"][index], full["columns"][index]
        assert brief_column["cells"] is None
        assert brief_column["first"] == full_column["first"]
        assert full_column["missing_cells"] == len(full_column["cells"]) == ROWS
        for row in (1, ROWS // 2, ROWS):
            cell = full_column["cells"][row - 1]
            assert (cell["row"], cell["line"], cell["raw"]) == (row, row + 1, raw)


def test_large_csv_cli_bad_path_and_option_are_readable_errors(large_csv_cli_files):
    missing = large_csv_cli_files[0].with_name("missing.csv")
    bad_path = run(missing)
    bad_option = run(large_csv_cli_files[0], "--invalid")
    stdin_marker = run("-", input="id,status\n1,active\n")
    assert (bad_path.returncode, bad_option.returncode, stdin_marker.returncode) == (3, 3, 3)
    assert (bad_path.stdout, bad_option.stdout, stdin_marker.stdout) == ("", "", "")
    assert f"twinread: error: cannot read {missing}:" in bad_path.stderr
    assert "usage: twinread" in bad_option.stderr
    assert "twinread: error:" in bad_option.stderr and "--invalid" in bad_option.stderr
    assert "twinread: error: cannot read -:" in stdin_marker.stderr
