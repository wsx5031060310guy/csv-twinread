"""Command line interface for CSV twinread."""

import argparse
import json
from pathlib import Path
import sys

from .core import inspect


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def _text(report):
    versions = report["versions"]
    structure = report["structure"]
    lines = [f"{report['file']} — pandas {versions['pandas']}, DuckDB {versions['duckdb']}, Python {versions['python']}, twinread {versions['twinread']}"]
    for problem in structure["problems"]:
        lines.append(f"Structure: {problem}")
    for engine in ("pandas", "duckdb"):
        if structure[engine]["error"]:
            lines.append(f"{engine}: {structure[engine]['error']}")
    p, d = structure["pandas"], structure["duckdb"]
    lines.append(f"Rows: pandas {p['rows']}, DuckDB {d['rows']}; columns: pandas {len(p['columns'])}, DuckDB {len(d['columns'])}")
    for kind in ("value", "missing", "type"):
        for column in report["columns"]:
            if column["kind"] != kind:
                continue
            line = f"{column['pandas_name']}: {column['pandas_type']} vs {column['duckdb_type']} ({kind})"
            if kind != "type":
                first = column["first"]
                line += (f"; missing={column['missing_cells']}, value={column['value_cells']}; "
                         f"first row={first['row']}, line={first['line']}, raw={first['raw']!r}, "
                         f"pandas={first['pandas']}, DuckDB={first['duckdb']}")
            lines.append(line)
    if not structure["problems"] and not any(c["kind"] in {"value", "missing"} for c in report["columns"]):
        lines.append("pandas and DuckDB agree on every cell.")
    return "\n".join(lines)


def main(argv=None):
    parser = Parser(prog="twinread")
    parser.add_argument("file")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if not Path(args.file).is_file():
        parser.exit(3, f"twinread: file not found: {args.file}\n")
    report = inspect(args.file, all_cells=args.all)
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="backslashreplace")
        print(json.dumps(report, ensure_ascii=True) if args.json else _text(report))
        sys.stdout.flush()
    except (OSError, UnicodeError) as exc:
        sys.stdout = None  # Prevent Python's shutdown flush from replacing exit code 4.
        print(f"twinread: output failed: {type(exc).__name__}", file=sys.stderr)
        return 4
    if report["structure"]["blocking"]:
        return 2
    if report["structure"]["problems"] or any(c["kind"] in {"value", "missing"} for c in report["columns"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
