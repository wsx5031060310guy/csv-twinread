# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Compare several CSV files in one run: `twinread a.csv b.csv`. Text output has each file's report and a last line that counts the files; `--json` writes one object with `files` and `summary`. An unreadable file does not stop the others, and the exit code is the highest of any file. Output for a single file is unchanged.
- Add `--suggest`, which prints `pd.read_csv(...)` and `duckdb.read_csv(...)` code that reads the differing columns as text. twinread reads the file again with those arguments first and reports how many cells still differ. With `--json`, each compared file gets a `suggestion` object. Exit codes, and output without the option, are unchanged.
- Add `--delimiter CHAR` (one ASCII character, or `tab`), which makes both engines read with the same field separator, so semicolon and tab files are compared cell by cell. It applies to every file given, `--suggest` includes it in the code, and `--json` reports it in a new `delimiter` field. If only one column is read with it, the report says so and the exit code is 1.
- When DuckDB detects a delimiter other than a comma, end the text report with the command to run next, such as `Try: twinread --delimiter ';' data.csv`. On Windows, a file name that PowerShell or cmd could expand or run is replaced by the placeholder `PATH.csv`.
- Add a pre-commit hook, `csv-twinread`, that checks the CSV files in a commit.

### Fixed

- Say when a file is not valid UTF-8, with the first invalid byte and its position, instead of only repeating the engines' errors. Name UTF-16 when the file has its byte order mark, and show an `iconv` command to convert the file.
- Report a structure problem (exit code 1 instead of a possible 0) when rows have more fields than the header and pandas silently uses the first fields as its index, which shifts its columns.
- When a comparison is blocked, say why in `structure.problems`: mixed line endings, blank lines that DuckDB reads as rows in a one-column file, or the first row with fewer or more fields than the header.
- Keep each column on one line in text reports when its header contains a line break, and show leftover byte order marks and control characters as escapes. JSON reports are unchanged.
- Name the delimiter when DuckDB splits on something other than a comma, such as a semicolon or tab, in the text report and in the new JSON field `structure.duckdb.delimiter`. Such files are no longer described as having uneven rows, and no longer compared cell by cell when the column counts happen to match (exit code 2 instead of 1).
- Name spaces before an opening quote when they make pandas split a quoted field that DuckDB keeps whole.
- Say that a file has no header and no data rows when it is empty, and that DuckDB read the header as data when it found no header.
- Keep line numbers and raw text when lines of only spaces or tabs come before the header, stop blaming the wrong lines for such files, and say when DuckDB reads such a line as the header.
- Say where the unclosed record starts when pandas reaches the end of the file inside a quoted field.
- Name backslashes before a quote (`\"`) when DuckDB reads them as escaped quotes and pandas does not, instead of leaving the split unexplained or calling the quote unclosed.
- Say when pandas drops the empty first field of a row after a blank line in a file with CR line endings, which shifts that row's values.
- Name spaces before an opening quote also when DuckDB found no header.
- Say when pandas skips lines of only spaces or tabs that DuckDB reads as rows in a one-column file, including a file with only a header.
- In files with CR line endings, name the field pandas dropped after a blank line also when pandas then fails, instead of saying the file has no header, and stop reporting an index shift when pandas skipped that row entirely.
- Stop comparing cells out of step when DuckDB skips a `#` comment line and also reads the header as data, which keeps the row counts equal. The file is now reported as not comparable (exit code 2 instead of 1).
- Name `#` comment lines, and other lines at the top of the file, that DuckDB skips and pandas does not, instead of only saying that the counts differ or blaming the rows below them. This includes files with only a header.
- Name rows with extra commas at the end when they make pandas fail, and say what DuckDB does with them.
- List the columns whose names differ in the text report, for example duplicate or whitespace-only header names, and quote names that start or end with whitespace.

## [0.2.1] - 2026-12-12

### Fixed

- Run CLI tests through the active Python interpreter, so tests work without installed command scripts on `PATH`.
- Include test modules and fixtures in the source distribution, so its unpacked contents can run the test suite.
- Update the README example version and remove the stale version label from the limits heading.

### Added

- Document development dependency installation and the pytest command in the README.

## [0.2.0] - 2026-12-12

Changes since 0.1.1:

- Add `--version`, plus `tool`, `version`, a `libraries` array, `summary.columns`, `summary.differ` and `summary.exit_code` to JSON reports. Existing fields are unchanged.
- Read POSIX filenames that contain both a backslash and glob characters literally, so DuckDB can no longer pick up an adjacent file.
- Keep value differences when a TIME string has precision beyond microseconds, and treat unpadded minute and second components as the same TIME value.
- A file path the OS rejects (for example one containing a NUL byte or one that is too long) now exits 3 instead of raising a traceback; missing Python packages also exit 3 with a short error.
- Standardize unreadable-file errors as `twinread: error: cannot read PATH: REASON` (exit code 3, unchanged).
- Add property-based CLI tests.
