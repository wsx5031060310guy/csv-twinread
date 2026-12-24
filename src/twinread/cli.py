"""Command line interface for CSV twinread."""

import argparse
import json
from pathlib import Path
import re
import stat
import sys

from . import __version__


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def _one_line(name):
    """Escape line breaks, control characters and BOMs so a column stays on one readable line.

    Quote names that start or end with whitespace, which would otherwise be invisible.
    """
    if name != name.strip():
        return repr(name)
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]", lambda match: ascii(match[0])[1:-1], name)


def _text(report):
    versions = report["versions"]
    structure = report["structure"]
    lines = [f"{report['file']} — pandas {versions['pandas']}, DuckDB {versions['duckdb']}, Python {versions['python']}, twinread {versions['twinread']}"]
    for problem in structure["problems"]:
        lines.append(f"Structure: {problem}")
    delimiter = structure["duckdb"]["delimiter"]
    if delimiter not in {None, ","}:
        lines.append(f"Structure: DuckDB split fields on {delimiter!r}, pandas on ','")
    for engine in ("pandas", "duckdb"):
        if structure[engine]["error"]:
            lines.append(f"{engine}: {structure[engine]['error']}")
    p, d = structure["pandas"], structure["duckdb"]
    if "column names differ" in structure["problems"]:
        for position, (p_name, d_name) in enumerate(zip(p["columns"], d["columns"]), 1):
            if p_name != d_name:
                lines.append(f"Structure: column {position} is {p_name!r} in pandas, {d_name!r} in DuckDB")
    lines.append(f"Rows: pandas {p['rows']}, DuckDB {d['rows']}; columns: pandas {len(p['columns'])}, DuckDB {len(d['columns'])}")
    for kind in ("value", "missing", "type"):
        for column in report["columns"]:
            if column["kind"] != kind:
                continue
            line = f"{_one_line(column['pandas_name'])}: {column['pandas_type']} vs {column['duckdb_type']} ({kind})"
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
    parser.add_argument("file", metavar="PATH", help="CSV file to compare")
    parser.add_argument("--json", action="store_true", help="write a machine-readable JSON report")
    parser.add_argument("--all", action="store_true", help="include every differing cell in --json output")
    parser.add_argument("--version", action="version", version=f"csv-twinread {__version__}",
                        help="show the version and exit")
    args = parser.parse_args(argv)
    try:
        mode = Path(args.file).stat().st_mode
        if not stat.S_ISREG(mode):
            parser.exit(3, f"twinread: error: cannot read {args.file}: not a regular file\n")
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        parser.exit(3, f"twinread: error: cannot read {args.file}: {reason}\n")
    try:
        from .core import inspect
    except ImportError as exc:
        dependency = exc.name or "required dependency"
        parser.exit(3, f"twinread: error: {dependency} is not installed\n")
    report = inspect(args.file, all_cells=args.all)
    report["tool"] = "csv-twinread"
    report["version"] = __version__
    report["libraries"] = [
        {"name": name, "status": "error" if report["structure"][name]["error"] else "ok",
         "version": report["versions"][name], "reason": report["structure"][name]["error"]}
        for name in ("pandas", "duckdb")
    ]
    summary = report["summary"]
    summary["columns"] = len(report["columns"])
    summary["differ"] = summary["value_columns"] + summary["missing_columns"]
    if report["structure"]["blocking"]:
        code = 2
    elif report["structure"]["problems"] or summary["differ"]:
        code = 1
    else:
        code = 0
    summary["exit_code"] = code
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
    return code


def _entrypoint():
    result = main()
    if result == 4:
        # Do not let Python's final flush replace the output failure exit code.
        sys.stdout = None
        sys.stderr = None
    return result


if __name__ == "__main__":
    raise SystemExit(_entrypoint())
