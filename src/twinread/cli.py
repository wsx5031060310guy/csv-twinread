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
    parser = Parser(prog="twinread", description="Compare pandas and DuckDB default CSV reads.",
                    epilog="Exit codes: 0 no value differences; 1 differences; 2 cannot compare; 3 bad input; 4 output failed.")
    parser.add_argument("file", help="CSV file to compare")
    parser.add_argument("--json", action="store_true", help="write a machine-readable JSON report")
    parser.add_argument("--all", action="store_true", help="include every differing cell in --json output")
    args = parser.parse_args(argv)
    try:
        is_file = Path(args.file).is_file()
    except (OSError, ValueError):
        is_file = False
    if not is_file:
        parser.exit(3, f"twinread: file not found: {args.file}\n")
    report = inspect(args.file, all_cells=args.all)
    try:
        if sys.stdout is None:
            raise AttributeError("stdout unavailable")
        output = json.dumps(report, ensure_ascii=True) if args.json else _text(report)
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(output.encode(encoding, errors="backslashreplace").decode(encoding), file=sys.stdout)
        sys.stdout.flush()
    except (OSError, UnicodeError, AttributeError) as exc:
        try:
            print(f"twinread: output failed: {type(exc).__name__}", file=sys.stderr)
        except (OSError, UnicodeError, AttributeError):
            pass
        return 4
    if report["structure"]["blocking"]:
        return 2
    if report["structure"]["problems"] or any(c["kind"] in {"value", "missing"} for c in report["columns"]):
        return 1
    return 0


def _entrypoint():
    result = main()
    if result == 4:
        # Do not let Python's final flush replace the output failure exit code.
        sys.stdout = None
        sys.stderr = None
    return result


if __name__ == "__main__":
    raise SystemExit(_entrypoint())
