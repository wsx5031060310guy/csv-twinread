---
name: csv-twinread
description: Use when code reads a CSV file with pandas or DuckDB, when moving a data pipeline between pandas and DuckDB, or when a value, ID, ZIP code, country code or count from a CSV looks wrong. Runs twinread to find the cells the two engines read differently and shows each cell's original text.
---

# csv-twinread

pandas and DuckDB read the same CSV differently, and neither raises an error. For example:
- pandas reads the text `NA` (North America, Namibia) as a missing value.
- pandas drops the leading zero in a ZIP code like `02134`.
- pandas turns a large ID into a rounded float when its column has a blank cell.

`twinread` reads the file with both engines on their default settings and reports every column where they disagree.

## When to run it

- Before you replace `pd.read_csv` with DuckDB, or DuckDB with pandas.
- Before you trust IDs, codes or counts loaded from a CSV you did not create.
- When results from the two engines, or from before and after a migration, do not match.

## Steps

1. Run it on the real input file, in the environment the code runs in:

   ```sh
   twinread path/to/file.csv --json
   ```

   If `twinread` is not installed, run `uvx csv-twinread path/to/file.csv --json` instead. Note that `uvx` uses the newest pandas and DuckDB, not the project's versions.

   With a version newer than 0.2.1 you can check several files in one run: `twinread a.csv b.csv --json`. The JSON then has `files` (one single-file report per path, or `file` and `error` if the path is unreadable) and `summary` (file counts and `exit_code`). Version 0.2.1 and older accept one path only.

   For a file separated by semicolons, tabs or another character, add `--delimiter ';'` or `--delimiter tab` (version newer than 0.2.1). It applies to every file in the run. Use it when `structure.duckdb.delimiter` in the report is not a comma.

2. Read the exit code. With several files it is the highest code of any file:

   | Code | Meaning |
   |---|---|
   | 0 | The engines agree on every value. `type`-only differences are allowed. |
   | 1 | Some columns differ, or `structure.problems` is not empty (for example, pandas shifted its columns because rows are longer than the header). |
   | 2 | The engines could not be compared. Read `structure.problems` and the two `error` fields. If the file is not valid UTF-8, convert it to UTF-8 first; ask for its encoding instead of guessing. |
   | 3 | The path is missing or not a regular file, pandas or DuckDB is not installed, or the arguments are invalid. Read stderr; there is no JSON report for that file. With several files, the other files are still in `files`. |
   | 4 | Output failed; the report was not written successfully. |

3. In the JSON report (each entry of `files` when you gave several paths), inspect `columns`. For each column whose `kind` is `value` or `missing`, look at `first`:
   - `raw` is the text in the file, or `null` if twinread could not match it to the row (for example, in a gzip-compressed CSV).
   - `pandas` and `duckdb` are string representations of what each engine read (or `null` for a missing value), not the original typed values.

   Decide which engine is right **by comparing against `raw`**, not by trusting either engine. Run again with `--all --json` when you need every differing cell in `columns[].cells`; without `--all`, that field is `null`.

4. With a version newer than 0.2.1, let twinread write the fix: `twinread path/to/file.csv --suggest --json`. Read `suggestion` in the report:
   - `status: "suggested"`: `pandas` and `duckdb` hold runnable code that reads the flagged columns as text. twinread already ran both reads. Only call the columns fixed if `verification.cells_after` is 0; otherwise `verification.columns_after` lists the columns that still differ.
   - `status: "blocked"`: there is no code. Fix what `reason` names first, for example repeated column names, or a semicolon delimiter (run again with `--delimiter ';'`).
   - `status: "nothing_to_fix"`: no cells differ.
   - `status: "failed"`: the suggested reads did not work; `reason` has the error.

   The exit code is the same with and without `--suggest`, so it is still 1 when there is a suggestion.

5. Or fix the read yourself, for example when a column should not be text: set the column type and the missing-value markers yourself rather than relying on defaults.
   - pandas: `dtype={"zip": str}`, `keep_default_na=False, na_values=[""]`, `dtype={"id": "Int64"}`.
   - DuckDB (Python API): `dtype={"zip": "VARCHAR"}`, `na_values=["", "NA"]`, `date_format="%m/%d/%Y"`, `all_varchar=True`.

6. Columns with kind `type` hold the same values in different types, for example text against `DATE`, or `yes` against `True`. They only matter if the code depends on the type, such as string methods on a date column.

## Report to the user

List each `value` or `missing` column with:
- its first differing cell: row, line, raw text, and what each engine read;
- the fix you applied, or the fix you recommend.

Include the pandas and DuckDB versions from `versions`. Results change between versions.

Do not tell the user the data is clean just because the exit code is 0. twinread only compares the two engines. Both can change the text the same way, for example both reading `007` as `7`.
