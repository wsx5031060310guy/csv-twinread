# csv-twinread v1 Specification (2026-12-10)

## One-Liner

Pass the same CSV to pandas and DuckDB, read it once with each engine's **default settings**, identify which columns produce different values on the two sides, and list the first difference per column: data row, raw text, and the values and types read by both sides.

Users: engineers migrating pandas pipelines to DuckDB (or vice versa), and the coding agents writing code for them.

## Scope

**In scope:**
- Command `twinread PATH [PATH ...]`, with options `--json`, `--all`, `--suggest`, `--delimiter CHAR`, `--version`, and `-h`/`--help`. `--json`, `--all` and `--suggest` are off by default.
- The comparison uses defaults only in both engines: `pandas.read_csv(path)` and `duckdb.read_csv(path)`, passing no arguments. The goal is specifically to compare "default behavior". Only `--delimiter` changes these reads (section 8), and only `--suggest` reads the file again with more arguments (section 7).
- Output must include the pandas, DuckDB, and Python versions used for the run.

**Out of scope (v1):**
- MCP server, rewriting the user's CSV or code, GUI, cloud service.
- A third engine (polars, etc.).
- Searching folders or expanding wildcards. The shell and pre-commit do that.
- Checking cases where "both sides read the same value, but both differ from the raw text" (for example, both sides reading 007 as 7). To be added later.
- Chunked processing for large files. v1 loads the entire file into memory; the README must document this limitation.

## Package

- PyPI name: `csv-twinread`; import name `twinread`; commands `twinread` and `csv-twinread` (both pointing to `twinread.cli:_entrypoint`).
- `src/` layout. Runtime dependencies are only `pandas>=2.2` and `duckdb>=1.1`; everything else uses only the standard library. Python `>=3.11`.
- Managed with uv: `uv run pytest` must run out of the box. Put development pytest under `[dependency-groups] dev`.
- Commit `uv.lock`. The versions resolved in the lockfile must be pandas 3.1.2 and duckdb 2.0.1 (the expected test results were measured directly with these two versions).
- Files:
  - `src/twinread/core.py`: reading, comparison, and generating the report data structure.
  - `src/twinread/suggest.py`: building and checking the `--suggest` read code.
  - `src/twinread/cli.py`: argparse, text and JSON output, exit codes.
  - `src/twinread/__init__.py`: reads the version number from package metadata (set in `pyproject.toml`).
  - `.pre-commit-hooks.yaml`: one pre-commit hook, `csv-twinread`, which runs the installed command on CSV files. Its default `args` is `--`, so file names that start with a hyphen are not read as options.

## Algorithm

### 1. Reading

1. Read with `pandas.read_csv(path)`. Catch exceptions, record `type(e).__name__` and the first line of the message, and do not abort the program.
2. Read with `duckdb.read_csv(path)`; escape literal paths containing glob characters first. When a POSIX path contains both a literal backslash and glob characters, copy it to a temporary safe filename before passing it to DuckDB so it does not read a different file; for Windows separators, convert them to `/` before escaping. Fetch results as Python tuples with `.fetchall()`; get column names from `.columns` and types via `str(t) for t in .types`. Catch exceptions in the same way.
3. Raw text: open the file with the standard library `csv.reader` (`encoding="utf-8-sig"`, `newline=""`); the first row is the header.
   - Skip empty rows (`[]`), but every row (including empty rows) must be used to compute line numbers.
   - The starting line number of each data record = previous `reader.line_num` + 1. Multi-line quoted fields follow the same rule.
   - If reading fails (for example, a decoding error) or the raw data row count does not match the engine row count, set raw text to `None` everywhere; do not force alignment.

### 2. Structure Check (Skips Cell-by-Cell Comparison When Blocking)

The following cases must be added to `structure.problems` and set `structure.blocking` to true:
- Either engine fails to read the file. If the file is not valid UTF-8, that is named too (section 9).
- The two sides have different column counts.
- The two sides have different row counts.
- The column counts match, but DuckDB detected a delimiter other than the comma pandas uses (`delimiters differ`), so the columns do not line up.
- DuckDB skipped a comment line below the first line pandas reads. The row counts can still match when DuckDB also read the header as data (`1,2`, `# note`, `3,4`), but the rows do not line up.

The following case only records a problem and **does not block** comparison:
- The column counts match but column names differ, for example duplicate column names renamed by pandas to `a.1` and by DuckDB to `a_1`. Columns are always aligned **by position** thereafter.

pandas using leading fields as its index is also recorded and does not block by itself: when the first data row has more fields than the header, pandas takes the surplus leading fields as its index, so its columns are shifted.

`structure.duckdb.delimiter` is the delimiter DuckDB detected (from `sniff_csv`), or `null` if it read a single column or failed. When it is not a comma, the text report adds `Structure: DuckDB split fields on ';', pandas on ','`, and field counts per row are not reported as causes.

When pandas reports an empty file (0 bytes, only a byte order mark, or only blank lines), record `the file has no header and no data rows`. A header-only file is compared normally with 0 rows.

When the comparison is blocked, or pandas used leading fields as its index, look for spaces before an opening quote (`1, "x,y"`): DuckDB treats the field as quoted, pandas does not. Report the first such line only if skipping those spaces gives exactly DuckDB's row and column counts.

In the same cases, if DuckDB detected a backslash as its escape character, look for a backslash before a quote (`"x\"y,z"`): DuckDB reads an escaped quote, pandas ends the quoted field there. The same count condition applies. Once either quote rule is named, uneven field counts and an unclosed quote are not reported as causes.

In files with CR line endings, pandas drops the empty first field of a row that starts with a comma right after a blank line, which shifts that row to the left. Record the number of such rows and the first line, also when pandas then fails to read the file; this does not block by itself. If nothing is left of the row (a lone comma), pandas skips it like a blank line; a file whose header is lost this way is not reported as having no header.

When the comparison is blocked, append the cause found in the raw text, if any:
- pandas reached the end of the file inside a quoted field: the line where the unclosed record starts.
- DuckDB failed and line endings outside quoted fields are mixed: the count of each ending.
- DuckDB detected `#` as its comment character: the number of records that start with an unquoted `#`, optionally after spaces, and the first one. DuckDB skips them, pandas does not.
- DuckDB skipped other non-blank lines at the top: the line it starts reading at, the number of skipped lines and the first one. If DuckDB found no header and the first skipped line does not start with `#`, that line is the header, so this is not reported.
- pandas failed on a row whose surplus fields are all empty: the number of rows with extra commas at the end, the first one, and what DuckDB did with them (dropped the field, read each line as one column, or skipped the header).
- Column counts differ: the number of rows with fewer or more fields than the header, and the first such line. Lines that only DuckDB skips are left out.
- Only row counts differ, in a one-column file: the number of blank lines and the first one (DuckDB reads each as a NULL row).
- Only row counts differ, in a one-column file: the number of unquoted lines of only spaces or tabs after the header and the first one (pandas skips them, DuckDB reads each as a row).
- Row counts differ, or DuckDB skipped lines, and DuckDB detected no header (for example `1,2`): the header line it read as data.
- Row counts differ and DuckDB took a line of only spaces or tabs before the header as its one-column header: that line.

Unquoted lines of only spaces or tabs before the header count as blank lines, because pandas skips them.

### 3. Cell-by-Cell Comparison

Classify each cell into one of four outcomes:

| Outcome | Meaning |
|---|---|
| `equal` | Identical |
| `type` | Same value, only the type differs |
| `missing` | Missing on one side, present on the other |
| `value` | Present on both sides, but values differ |

Convert numpy scalars to Python objects first (call `.item()` if available).

**Missing-value detection:**
- pandas side: considered missing if `pandas.isna(x)` is true.
- DuckDB side: only `x is None` is considered missing. DuckDB's `float('nan')` is not considered missing; in SQL it is distinct from NULL.

**Classification rules (check in order, stop at the first match):**
1. Both sides missing → `equal`.
2. Only one side missing → `missing`.
3. Same type and `a == b` → `equal`.
4. One side is bool and the other is str:
   - String `strip().lower()` is in `{"true","t","yes","y","1"}` and paired with True → `type`.
   - String is in `{"false","f","no","n","0"}` and paired with False → `type`.
   - Otherwise → `value`.
5. One side is bool and the other is a number: `int(bool) == number` → `type`, otherwise `value`.
6. Both sides are numbers (int, float, Decimal, excluding bool): use Python exact comparison `a == b`. Equal → `type`, not equal → `value`.
   - Example: `9007199254740993 == 9007199254740992.0` is False, so it is `value`. This is the case of pandas precision loss.
7. One side is a number and the other is str:
   - Call `strip()` on the string first; it must match `^[+-]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$` (no leading zeros; `.5` and `1.` are allowed).
   - When the number is int, compare `Decimal(s) == a`; when the number is float, compare `Decimal(s) == Decimal(repr(a))`.
   - Matches format and is equal → `type`; otherwise (for example, `"02134"` vs. `2134`) → `value`.
8. One side is `datetime.date`, `datetime.datetime`, or `datetime.time` and the other is str:
   - First try `s == v.isoformat()`.
   - Then try the corresponding `fromisoformat(s)` and check whether it equals `v`; `time` accepts unpadded hours, minutes, or seconds, such as `1:05` or `10:5:7`. If non-zero fractional seconds beyond microseconds are truncated, classify as `value`.
   - If either holds → `type`, otherwise `value`.
   - Convert pandas Timestamp with `.to_pydatetime()` first.
9. All other cases: `str(a) == str(b)` → `type`, otherwise `value`.

### 4. Column Summary

For each column, output:
- `pandas_type`: `str(dtype)`.
- `duckdb_type`: DuckDB type string.
- `missing_cells`, `value_cells`: cell counts for each outcome.
- `first`: the first `missing` or `value` cell, or `null` if none.

Fields of `first`:
- `row`: 1-based data row index, excluding the header.
- `line`: starting line number of that record in the file.
- `raw`: raw text or `null`.
- `pandas`, `duckdb`: string produced by `repr` of the value; timezone-aware datetimes are converted to UTC before formatting; missing values are written as `null`.
- `pandas_py_type`, `duckdb_py_type`: Python type name.
- `kind`: `missing` or `value`.

A column's `kind` is determined in order:
1. `value_cells > 0` → `"value"`.
2. Otherwise, `missing_cells > 0` → `"missing"`.
3. Otherwise, the two sides have different type "categories" → `"type"`.
4. Otherwise → `"equal"`.

Type category mapping:

| Category | pandas dtype | DuckDB type |
|---|---|---|
| `int` | int* | TINYINT, SMALLINT, INTEGER, BIGINT, HUGEINT, U* |
| `float` | float* | FLOAT, DOUBLE, DECIMAL(...) |
| `str` | object, str, string | VARCHAR |
| `bool` | bool, boolean | BOOLEAN |
| `date` | — | DATE |
| `datetime` | datetime64* | TIMESTAMP* |
| `other` | other | other |

### 5. Output and Exit Codes

The JSON (`--json`) structure is as follows:

```json
{
  "file": "tests/fixtures/edge.csv",
  "versions": {"pandas": "3.1.2", "duckdb": "2.0.1", "python": "3.13.1", "twinread": "0.2.1"},
  "structure": {
    "blocking": false,
    "problems": [],
    "pandas": {"rows": 4, "columns": ["id", "..."], "error": null},
    "duckdb": {"rows": 4, "columns": ["id", "..."], "error": null, "delimiter": ","}
  },
  "columns": [
    {"index": 1, "pandas_name": "zip", "duckdb_name": "zip", "pandas_type": "int64", "duckdb_type": "VARCHAR",
     "kind": "value", "missing_cells": 0, "value_cells": 2, "cells": null,
     "first": {"row": 1, "line": 2, "raw": "02134", "pandas": "2134", "duckdb": "'02134'",
               "pandas_py_type": "int", "duckdb_py_type": "str", "kind": "value"}}
  ],
  "summary": {"value_columns": 3, "missing_columns": 2, "type_columns": 2, "equal_columns": 5,
              "columns": 12, "differ": 5, "exit_code": 1},
  "tool": "csv-twinread",
  "version": "0.2.1",
  "libraries": [
    {"name": "pandas", "status": "ok", "version": "3.1.2", "reason": null},
    {"name": "duckdb", "status": "ok", "version": "2.0.1", "reason": null}
  ]
}
```

- `columns` lists all columns, including equal columns.
- When `--all` is passed, each column's `cells` lists all `missing` and `value` cells in the same format as `first`; otherwise `cells` is `null`.

**Text output (default):**
- First line: filename and the pandas, DuckDB, Python, and twinread versions.
- Structure problems and read errors, if any, come next.
- Then one line with the row count and column count for both sides.
- Next, list columns with differing values (`value`/`missing`), one line per column: column name, both types, count of differing cells, and the first difference's row number, line number, raw text, and both values.
- Then list columns where only the type differs.
- When column names differ, list each such column's position and both names.
- Column names that start or end with whitespace are quoted.
- `--all` does not change the text output.
- When there are no structure problems and no `value`/`missing` columns, end with the line: `pandas and DuckDB agree on every cell.`
- When the encoding or the delimiter blocked the comparison, the report ends with the next step (sections 8 and 9). Only the `--suggest` block comes after it.
- Text output is in English (public tool).

**Exit codes:**

| Code | Condition |
|---|---|
| 0 | No `value`/`missing` columns and no structure problems. Type-only differences still exit with 0 |
| 1 | One or more `value`/`missing` columns, or non-blocking structure problems (for example, differing column names) |
| 2 | Structure check blocks comparison (either engine failed to read, differing column counts, differing row counts, or differing delimiters without `--delimiter`) |
| 3 | Path missing or not a regular file, pandas or DuckDB not installed, or invalid arguments |
| 4 | Report cannot be written to stdout |

### 6. Several Files

One path produces exactly the output described above. With two or more paths:

- Files are compared one by one, in the order given. A path given twice is compared twice.
- A path that is missing or not a regular file does not stop the run: its error goes to stderr in the single-file wording, and the other files are still compared.
- The exit code is the most severe code of any file, in the order 4, 3, 2, 1, 0. If a report cannot be written, the run stops with 4. Invalid arguments and a missing package exit 3 without any report.
- Text output: each readable file's report, each followed by an empty line, then the last line `N files: N agree, N differ, N cannot be compared, N unreadable`. These counts are the files with code 0, 1, 2 and 3.
- JSON output is one line:

```json
{
  "tool": "csv-twinread",
  "version": "0.2.1",
  "files": [
    {"file": "tests/fixtures/ok.csv", "...": "the full single-file report"},
    {"file": "not-here.csv", "error": "No such file or directory"}
  ],
  "summary": {"files": 2, "agree": 1, "differ": 0, "cannot_compare": 0, "unreadable": 1, "exit_code": 3}
}
```

### 7. Suggested Reads (`--suggest`)

`--suggest` adds one suggestion per compared file. It never changes the exit code, the rest of the report or the CSV file. Without the option, text and JSON output have no trace of it.

- Only `value` and `missing` columns are changed. pandas gets `dtype={name: str}`, `keep_default_na=False` and `na_values=['']`; DuckDB gets `dtype={name: 'VARCHAR'}`. Each engine gets its own name for the column.
- Paths and column names are written as Python string literals (`repr`). The DuckDB path is escaped as in section 1.
- Before printing, read the file again with both engines and compare every cell of every column by the rules of section 3. The arguments of this read and the printed code come from the same values.

`suggestion` in the JSON report always has `status`, `reason`, `columns`, `pandas`, `duckdb` and `verification`:

| `status` | When | Text report |
|---|---|---|
| `suggested` | Both reads ran. `pandas` and `duckdb` hold the code; `verification` holds `cells_before`, `cells_after` and `columns_after` | Both snippets, then `Verified by reading the file again: N cells differ (was M)`. If N is not 0, a `Not fixed:` line names the columns |
| `nothing_to_fix` | No `value` or `missing` column | `Suggestion: nothing to fix`; if the column names differ, it says so |
| `blocked` | A structure problem other than differing column names (exit code 1 or 2), repeated column names, or a POSIX path with both a backslash and a glob character, which DuckDB cannot open directly | `No suggestion. Fix this first: ...` |
| `failed` | The second read raised an error or returned different row or column counts | `No suggestion. Reading the flagged columns as text failed: ...` |

Code and `verification` are `null` unless `status` is `suggested`. Repeated names alone keep exit code 1. With several files, each compared file has its own suggestion; an unreadable file has none.

### 8. Delimiter (`--delimiter CHAR`)

- `CHAR` is one ASCII character other than `"`, CR or LF, or the word `tab`. Anything else, including an empty value, is an invalid argument (exit code 3, nothing on stdout).
- pandas gets `sep=CHAR`, DuckDB gets `delimiter=CHAR`, and `csv.reader` gets the same character. Every rule above that mentions a comma then applies to this character. A tab or space used as the delimiter does not count as white space when looking for blank lines.
- With several files, the same character applies to every file.
- The report gets a top-level field `delimiter` with the character. Without the option the field is absent, and both reads keep their defaults.
- `structure.duckdb.delimiter` keeps its meaning: `null` for a single column.
- If the engines that could read the file returned only one column, record `only one column was read with the delimiter ';'; check that the file uses it`. This does not block by itself, so the exit code is 1 instead of 0.
- With `--suggest`, both snippets and the check include the delimiter.

Without the option, when DuckDB detected a delimiter other than a comma, the text report ends with a command that can be pasted into a terminal, for example `Try: twinread --delimiter ';' s1.csv`. A tab is written as `tab`. The delimiter and the path are quoted for the shell, and `--` comes before a path that starts with a hyphen. The line is left out in two cases: DuckDB detected a delimiter the option does not accept, or the file has a single data row and reading it with that delimiter finds nothing to report (as in `semi.csv`). JSON has no field for this line.

On Windows, names in this command and in the `iconv` line of section 9 are put in double quotes, which both PowerShell and cmd accept. A path with `$`, a backtick, `%` or a double quote (straight or curly) is never put in a command, because these shells could expand or run part of it even in double quotes. The command then has the placeholder `PATH.csv`, and the line before it says to replace it.

### 9. Files That Are Not UTF-8

DuckDB and pandas read UTF-8 by default, so these files are not compared (exit code 2).

- When either engine failed, decode the file's bytes as UTF-8. If that fails, record `File is not valid UTF-8: the first invalid byte is 0xa5 at byte offset 14 (line 2)`. The offset is 0-based and counts from the start of the file, including a byte order mark. When a multi-byte character is cut short, the position is its first byte, as in `iconv`: in `caf\xe9,Oslo` the invalid byte is `0xe9`, not the valid comma after it.
- If the file starts with a UTF-16 byte order mark, add `; the file starts with a UTF-16 byte order mark, so it is UTF-16`. `FF FE 00 00` is a UTF-32 mark and is not called UTF-16.
- Never guess any other encoding. The text report ends with the next step: convert to UTF-8 first, with an `iconv -f ENCODING -t UTF-8 IN > OUT` line. `ENCODING` is a placeholder for the user, also for UTF-16.
- Skip files with a compressed file extension, because the engines decompress them first.

## Acceptance: Test Fixtures and Expected Results (Measured with pandas 3.1.2, duckdb 2.0.1)

Test fixtures live in `tests/fixtures/`. Tests must verify the table below column by column, not just the exit code.

**`edge.csv` → exit code 1:**

| Column | kind | missing_cells | value_cells | first (row, line, raw) |
|---|---|---:|---:|---|
| id | equal | 0 | 0 | — |
| zip | value | 0 | 2 | 1, 2, `02134` (pandas 2134, DuckDB '02134'). The two cells 10001 and 94105 are `type` |
| code | value | 0 | 3 | 1, 2, `007`. The `100` cell is `type` |
| status | missing | 3 | 0 | 1, 2, `NA` |
| amount | equal | 0 | 0 | — (float64 vs. DOUBLE; blank cells are missing on both sides) |
| big_id | value | 0 | 3 | 1, 2, `9007199254740993` (pandas 9007199254740992.0). Row 3 is missing on both sides |
| when_iso | type | 0 | 0 | — (str vs. DATE) |
| when_us | equal | 0 | 0 | — |
| flag | equal | 0 | 0 | — |
| yn | type | 0 | 0 | — (str vs. BOOLEAN; yes→True counts as `type`) |
| name | equal | 0 | 0 | — (leading/trailing whitespace is preserved on both sides) |
| note | missing | 2 | 0 | 2, 3, `N/A`. Row 3 is missing on both sides; row 4 is `nan` |

summary: `value_columns` 3, `missing_columns` 2, `type_columns` 2, `equal_columns` 5.

**Other test fixtures:**

| File | Exit code | Key points |
|---|---:|---|
| `blank_diff.csv` | 1 | Column b is missing, first is row 2, line 4, raw `NA` (blank lines must count toward line numbers) |
| `blank.csv` | 0 | Both sides skip blank lines |
| `bom.csv` | 0 | Column name is `a`, not `﻿a` |
| `multiline.csv` | 0 | Multi-line quoted fields |
| `ok.csv` | 0 | Text output contains `agree on every cell` |
| `dup.csv` | 1 | Differing column names (`a.1` vs. `a_1`), listed in problems, does not block comparison; all columns equal |
| `semi.csv` | 2 | Differing column counts (pandas 1 column, DuckDB 2 columns) |
| `ragged.csv` | 2 | pandas read failure (ParserError), error field is populated |

Also test:
- Unit tests for the comparison function: at least one case for each of the nine rules above, including DuckDB's `float('nan')` vs. a pandas missing value being classified as `missing`.
- CLI-level tests: run `twinread` via subprocess, check text output and `--json`; exit code is 3 when the file does not exist.
- Verify that every test fails first: breaking the corresponding rule must make the test turn red.

## Later (Not in v1)

- MCP wrapper.
- Checking where "both sides differ from the raw text".
- polars.
- Chunking for large files.
