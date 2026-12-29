# csv-twinread

Read one CSV with **pandas** and **DuckDB**, both on their default settings (you can set the delimiter), and find the cells where the two engines disagree.

Use it before you move a pipeline from pandas to DuckDB (or back), or when a number or ID from a CSV looks wrong.

## Example

Download the [December 9, 2026 snapshot of airport-codes.csv](https://raw.githubusercontent.com/datasets/airport-codes/748579e7dc0d7783fb7f11c722ffa2e3c4f048f5/data/airport-codes.csv) for this example:

```sh
curl -fL --max-time 30 -o airport-codes.csv https://raw.githubusercontent.com/datasets/airport-codes/748579e7dc0d7783fb7f11c722ffa2e3c4f048f5/data/airport-codes.csv
```

This snapshot has 86,502 airport records. In the `continent` column, `NA` means North America. In `iso_country`, `NA` is Namibia. The [upstream dataset](https://github.com/datasets/airport-codes) changes regularly, so its latest numbers will differ.

```console
$ twinread airport-codes.csv
airport-codes.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.13, twinread 0.2.1
Rows: pandas 86502, DuckDB 86502; columns: pandas 13, DuckDB 13
continent: str vs VARCHAR (missing); missing=39935, value=0; first row=1, line=2, raw='NA', pandas=None, DuckDB='NA'
iso_country: str vs VARCHAR (missing); missing=303, value=0; first row=28451, line=28452, raw='NA', pandas=None, DuckDB='NA'
elevation_ft: float64 vs BIGINT (type)
```

This example exits **1** because it found `missing` differences. Python, pandas, and DuckDB versions in the first line reflect your environment; pandas 2.2 may show `object` where pandas 3.1 shows `str`.

pandas reads every `NA` as a missing value. That drops North America from 39,935 airports and Namibia from 303 airports. DuckDB keeps the text. Neither engine raises an error.

[tests/fixtures/edge.csv](https://github.com/wsx5031060310guy/csv-twinread/blob/main/tests/fixtures/edge.csv) shows the other common cases:

| What the CSV holds | pandas reads | DuckDB reads |
|---|---|---|
| ZIP code `02134` | `2134` (int) | `'02134'` |
| ID `9007199254740993` in a column with a blank cell | `9007199254740992.0` (float, wrong) | `9007199254740993` |
| `NA`, `N/A`, `null`, `None`, `nan` in a text column | missing | the text |
| `2026-01-02` | the text | a `DATE` |
| `yes` / `no` | the text | `True` / `False` |

These results come from pandas 3.1.2 and DuckDB 2.0.1. Other versions can behave differently, so the report prints the versions it used. Run it again after you upgrade either engine.

## Install

```sh
pip install csv-twinread       # into the environment your code runs in
uvx csv-twinread data.csv      # one-off run with the newest pandas and DuckDB
```

It needs Python 3.11+, pandas 2.2+ and DuckDB 1.1+. Install it next to your code to test the exact pandas and DuckDB versions you use. `uvx` gives you the newest versions instead.

The installed commands `twinread` and `csv-twinread` are equivalent. `uvx` uses the package name as its command.

## Usage

```sh
twinread data.csv             # one line per column that differs, with its first differing cell
twinread data.csv --json --all # include every differing cell in each column's cells array
twinread data.csv --json      # machine-readable report (for CI and coding agents)
twinread data.csv --suggest   # also print pandas and DuckDB reads that agree
twinread data.csv --delimiter ';' # read a semicolon-separated file with both engines
twinread --version            # print csv-twinread and its installed version
```

| Option | Default | Effect |
|---|---|---|
| `PATH` | required | The CSV file to compare. Give several paths to [check several files](#check-several-files). |
| `--json` | off (text report) | Write a machine-readable JSON report on one line. |
| `--all` | off (`cells` is `null`) | Fill each column's `cells` array with every `value` or `missing` cell. It affects `--json` output only. |
| `--suggest` | off | Add [read code for both engines](#fixing-what-it-finds) that makes the flagged columns agree. Needs a version newer than 0.2.1. |
| `--delimiter CHAR` | off (pandas uses a comma, DuckDB detects it) | Read with [this field separator](#other-delimiters) in both engines: one ASCII character, or the word `tab`. It applies to every file given. Needs a version newer than 0.2.1. |
| `--version` | | Print the version and exit 0. |
| `-h`, `--help` | | Print the options and exit codes, then exit 0. |

Only `--help` has a short form. Text reports always show only the first differing cell per column, with or without `--all`.

Both installed command names print `csv-twinread <version>` for `--version`.

The JSON report has `tool: "csv-twinread"` and `version` at the top level. The existing `versions.twinread` remains available. `libraries` lists pandas and DuckDB with `name`, `status` (`ok` or `error`), `version`, and `reason` (`null` when the read succeeded). `summary.columns` counts compared columns, `summary.differ` counts columns with a value or missing-value difference, and `summary.exit_code` records the command's comparison exit code. A structural problem can make the exit code 1 or 2 even when `summary.differ` is 0. JSON output remains one line.

Each cell falls into one of four kinds:

| Kind | Meaning |
|---|---|
| `equal` | Same value. |
| `type` | Same value, different type (for example `'2026-01-02'` and a `DATE`). |
| `missing` | One engine reads a missing value, the other reads a value. |
| `value` | Both engines read a value, but the values differ. |

A column's kind is its worst cell: `value`, then `missing`, then `type` (the two type families differ, for example `str` and `DATE`), then `equal`.

For each differing cell it lists, the report shows the original text from the file, so you can tell which engine is right. It reads that text with Python's `csv` module. If that module cannot read the file or finds a different number of rows (for example, in a gzip-compressed CSV), the line and raw text are `None` in text reports and `null` in JSON.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | No `value` or `missing` columns. `type`-only differences still exit 0. |
| 1 | At least one `value` or `missing` column, column names differ, pandas used extra leading fields as its index, or `--delimiter` left only one column. |
| 2 | The engines cannot be compared: one failed to read the file, the row or column counts differ, or DuckDB split the fields on a delimiter other than a comma and you did not pass `--delimiter`. The report names mixed line endings, blank lines, `#` comment lines that only DuckDB skips, extra commas at the end of rows, rows of uneven length, or [bytes that are not UTF-8](#files-that-are-not-utf-8) when they are the likely cause. |
| 3 | Input path is missing or not a regular file, a required Python package is missing, or arguments are invalid. |
| 4 | The report could not be written to stdout. |

With several files, the exit code is the highest code of any file.

Missing or invalid input paths use `twinread: error: cannot read PATH: REASON`. Invalid arguments print the usage line and `twinread: error: MESSAGE`. If pandas or DuckDB is missing, the command prints `twinread: error: PACKAGE is not installed` to stderr without a traceback.

The CLI accepts regular file paths; it does not read CSV bytes from standard input. A `-` argument is treated as a path, not as a stdin marker. Redirect a pipeline to a file first, then pass that path to `twinread`.

To verify the CLI from a source checkout, run `uv run pytest -q tests/test_cli_large_e2e.py`. The end-to-end tests create two 3,200-row UTF-8 CSVs in a temporary directory and remove them after the run. They check text and JSON agreement, all 6,400 differing cells from two columns with `--json --all`, and codes 0 (agreement), 1 (differences), and 3 (bad path or option). Successful comparisons and differences write to stdout with empty stderr; invalid input writes a readable error to stderr with empty stdout. The full project suite is `uv run pytest -q`.

## Check several files

This needs a version newer than 0.2.1, which accepts one path only. Until that version is on PyPI, install from the main branch: `pip install git+https://github.com/wsx5031060310guy/csv-twinread`.

```console
$ twinread tests/fixtures/ok.csv tests/fixtures/blank_diff.csv
tests/fixtures/ok.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Rows: pandas 2, DuckDB 2; columns: pandas 2, DuckDB 2
pandas and DuckDB agree on every cell.

tests/fixtures/blank_diff.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Rows: pandas 2, DuckDB 2; columns: pandas 2, DuckDB 2
b: str vs VARCHAR (missing); missing=1, value=0; first row=2, line=4, raw='NA', pandas=None, DuckDB='NA'

2 files: 1 agree, 1 differ, 0 cannot be compared, 0 unreadable
```

This example exits **1**. Each file gets the same report as in a run of its own, in the order you give the paths, and the last line counts the files. A file given twice is checked twice.

If a file is missing or not a regular file, its error goes to stderr and the other files are still compared. The exit code is the most severe one of any file, in the order 4, 3, 2, 1, 0.

`--json` still writes one line, but its shape differs from the single-file report:

```sh
twinread tests/fixtures/ok.csv tests/fixtures/blank_diff.csv --json
```

| Field | Content |
|---|---|
| `tool`, `version` | Same as in the single-file report. |
| `files` | One entry per path, in order: the full single-file report, or `{"file": PATH, "error": REASON}` for an unreadable file. |
| `summary` | File counts `files`, `agree`, `differ`, `cannot_compare` and `unreadable`, plus the overall `exit_code`. |

Put options before or after all the paths, not between them. Put `--` before paths that start with a hyphen: `twinread --json -- -data.csv`. twinread does not search folders or expand wildcards itself; your shell does that for `data/*.csv`.

## Other delimiters

This needs a version newer than 0.2.1. Until that version is on PyPI, install from the main branch: `pip install git+https://github.com/wsx5031060310guy/csv-twinread`.

By default pandas splits fields on commas only, while DuckDB detects the delimiter. The engines then return different columns, and twinread cannot compare them. The last line of the text report is the command to run next:

```console
$ printf 'zip;name\n02134;Mei\n' > s1.csv
$ twinread s1.csv
s1.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Structure: column counts differ
Structure: DuckDB split fields on ';', pandas on ','
Rows: pandas 1, DuckDB 1; columns: pandas 1, DuckDB 2
Try: twinread --delimiter ';' s1.csv
$ twinread --delimiter ';' s1.csv
s1.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Rows: pandas 1, DuckDB 1; columns: pandas 2, DuckDB 2
zip: int64 vs VARCHAR (value); missing=0, value=1; first row=1, line=2, raw='02134', pandas=2134, DuckDB='02134'
```

The first command exits **2**, the second **1**.

- `CHAR` is one ASCII character, or the word `tab`. Quote characters such as `;` and `|` for your shell. An empty value, several characters, a double quote, a line break or a non-ASCII character exits 3.
- Both engines and the raw text use the same delimiter. A delimiter inside a quoted field stays part of the field.
- With several files, the same delimiter applies to every file. Check comma and semicolon files in separate runs.
- With `--suggest`, the code has `sep=` for pandas and `delimiter=` for DuckDB, and is checked by reading the file again as usual.
- If only one column is read, the report says so and the exit code is 1, because the file probably uses another delimiter.
- With `--json`, each compared file's report has one more field, `delimiter`. JSON reports do not include the `Try:` line; read `structure.duckdb.delimiter` instead.
- There is no `Try:` line when the file has a single data row and both engines agree on it with the detected delimiter.

## Files that are not UTF-8

twinread cannot compare a file in another encoding, because DuckDB and pandas read UTF-8 by default. It exits **2**, names the first invalid byte, and shows how to convert the file. Here `big5.csv` holds the Big5 bytes of `name,city` and `Mei,台北`:

```console
$ twinread big5.csv
big5.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Structure: pandas read failed
Structure: DuckDB read failed
Structure: File is not valid UTF-8: the first invalid byte is 0xa5 at byte offset 14 (line 2)
pandas: UnicodeDecodeError: 'utf-8' codec can't decode byte 0xa5 in position 0: invalid start byte
duckdb: InvalidInputException: Invalid Input Error: CSV Error on Line: 2
Rows: pandas None, DuckDB None; columns: pandas 0, DuckDB 0
Convert the file to UTF-8 first. Replace ENCODING with the file's real encoding; twinread does not guess it:
iconv -f ENCODING -t UTF-8 big5.csv > big5.utf8.csv
```

Byte offsets start at 0 and count from the start of the file; the position in the pandas message does not. twinread does not guess the encoding. Only a UTF-16 byte order mark is named, because the file itself states it. Compressed files are not checked for this.

## pre-commit

The repository provides a [pre-commit](https://pre-commit.com/) hook that checks the CSV files in each commit. Add it to your `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/wsx5031060310guy/csv-twinread
    rev: COMMIT_OR_TAG  # a release tag newer than v0.2.1, or a full commit hash
    hooks:
      - id: csv-twinread
```

The hook is not in 0.2.1 or older. Until a newer release exists, set `rev` to a full commit hash from the main branch, not to `main` itself: pre-commit does not support branch names there. Then run:

```sh
pre-commit install                        # check staged CSV files on every commit
pre-commit run csv-twinread --all-files   # check every CSV file in the repository now
```

A commit is blocked when any file exits with a code other than 0, so a CSV with a known difference, such as `NA` in a text column, blocks it too. Use pre-commit's `files` or `exclude` setting to choose which CSV files to check. pre-commit may split a long file list over several runs, each with its own summary line.

The hook passes `--` before the file names, so a name that starts with a hyphen works. If you set `args` yourself, you replace that default, so end your list with it: `args: ["--json", "--"]`.

## Fixing what it finds

`--suggest` writes the read code for you. It needs a version newer than 0.2.1. Until that version is on PyPI, install from the main branch: `pip install git+https://github.com/wsx5031060310guy/csv-twinread`.

```console
$ twinread tests/fixtures/edge.csv --suggest
tests/fixtures/edge.csv — pandas 3.1.2, DuckDB 2.0.1, Python 3.13.18, twinread 0.2.1
Rows: pandas 4, DuckDB 4; columns: pandas 12, DuckDB 12
zip: int64 vs VARCHAR (value); missing=0, value=2; first row=1, line=2, raw='02134', pandas=2134, DuckDB='02134'
code: int64 vs VARCHAR (value); missing=0, value=3; first row=1, line=2, raw='007', pandas=7, DuckDB='007'
big_id: float64 vs BIGINT (value); missing=0, value=3; first row=1, line=2, raw='9007199254740993', pandas=9007199254740992.0, DuckDB=9007199254740993
status: str vs VARCHAR (missing); missing=3, value=0; first row=1, line=2, raw='NA', pandas=None, DuckDB='NA'
note: str vs VARCHAR (missing); missing=2, value=0; first row=2, line=3, raw='N/A', pandas=None, DuckDB='N/A'
when_iso: str vs DATE (type)
yn: str vs BOOLEAN (type)

Suggestion: read as text in both engines: zip, code, status, big_id, note

import pandas as pd

df = pd.read_csv(
    'tests/fixtures/edge.csv',
    dtype={'zip': str, 'code': str, 'status': str, 'big_id': str, 'note': str},
    keep_default_na=False,
    na_values=[''],
)

import duckdb

rel = duckdb.read_csv(
    'tests/fixtures/edge.csv',
    dtype={'zip': 'VARCHAR', 'code': 'VARCHAR', 'status': 'VARCHAR', 'big_id': 'VARCHAR', 'note': 'VARCHAR'},
)

Verified by reading the file again: 0 cells differ (was 13)
```

This example exits **1**: a suggestion never changes the exit code, and twinread never changes your CSV.

- Only `value` and `missing` columns are read as text. Other columns keep the types each engine picks, so numbers that already agree stay numbers.
- pandas also gets `keep_default_na=False, na_values=['']`, so in every column only an empty field is missing, as in DuckDB.
- Before it prints the code, twinread reads the file again with exactly those arguments and compares every cell. If cells still differ, the last line starts with `Not fixed:` and names their columns.
- If the file's structure is the problem, such as repeated column names, a semicolon delimiter without `--delimiter`, or uneven rows, there is no code. The last line starts with `No suggestion.` and says what to fix first.
- If no cells differ, it prints `Suggestion: nothing to fix`.

With `--json`, each compared file's report has one more field, `suggestion`:

| Field | Content |
|---|---|
| `status` | `suggested`, `nothing_to_fix`, `blocked` (fix the file first) or `failed` (the suggested reads raised an error). |
| `reason` | Why there is no code, or `null`. |
| `columns` | The columns read as text: `index`, `pandas_name` and `duckdb_name`. |
| `pandas`, `duckdb` | The code, or `null`. |
| `verification` | `cells_before`, `cells_after` and `columns_after` (the columns that still differ, each with its number of `cells`), or `null`. |

Text is the safe choice, not always the type you want. To choose types yourself, pin down the columns twinread flags, in whichever engine you keep:

```python
# pandas: keep codes as text, stop treating "NA" as missing, keep big IDs exact
pd.read_csv(path, dtype={"zip": str}, keep_default_na=False, na_values=[""])
pd.read_csv(path, dtype={"big_id": "Int64"})

# DuckDB (Python API): set types and missing-value markers yourself
duckdb.read_csv(path, dtype={"zip": "VARCHAR"}, na_values=["", "NA"])
duckdb.read_csv(path, date_format="%m/%d/%Y", dtype={"when_us": "DATE"})
```

twinread does not check arguments you write yourself. After you pin the types, check your own output against the raw text twinread printed.

## For coding agents

[skills/csv-twinread/SKILL.md](https://github.com/wsx5031060310guy/csv-twinread/blob/main/skills/csv-twinread/SKILL.md) is an agent skill. Copy it to `~/.claude/skills/csv-twinread/` (Claude Code) or to your agent's skills folder. It tells the agent when to run `twinread --json` and how to read the report.

## Development

Use Python 3.11 or newer and pip 25.1 or newer to install the development dependency group from `pyproject.toml`:

```sh
python -m pip install -e . --group dev
python -m pip install pandas==3.1.2 duckdb==2.0.1
python -m pytest
```

The test suite compares output from pandas 3.1.2 and DuckDB 2.0.1. There is no JavaScript parser or npm dependency in this repository.

## Limits

- It compares **default** reads, plus its own suggestion with `--suggest`. The only `read_csv` argument you can set is the delimiter, with `--delimiter`.
- It reads the whole file into memory with both engines. An 8.8 MB file with 1.1 million cells takes about 2 seconds. `--suggest` reads files that differ a second time.
- It is built for UTF-8 files with a header row, separated by commas or by the `--delimiter` character. Other files are still read, but the report may only say that the engines disagree on the file's structure.
- It does not catch the case where both engines change the text the same way (for example both read `007` as `7`).

## License

MIT
