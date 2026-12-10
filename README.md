# csv-twinread

Compare the default CSV reads of pandas and DuckDB, by column and cell.

```sh
uv run twinread path/to/file.csv
uv run twinread path/to/file.csv --json
uv run twinread path/to/file.csv --all --json
```

Exit codes: 0 for agreement (type differences allowed), 1 for value or
nonblocking structure differences, 2 for blocking structure differences,
and 3 for a missing file or invalid arguments.

Version 0.1 reads the entire file into memory. It does not check whether
both engines changed the same value relative to the source text.
