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


def _cells(count):
    return f"{count} cell{'' if count == 1 else 's'}"


def _suggestion_text(suggestion):
    status, reason = suggestion["status"], suggestion["reason"]
    if status == "nothing_to_fix":
        return "Suggestion: nothing to fix" + (f" in the cells; {reason}" if reason else "")
    if status == "blocked":
        return f"No suggestion. Fix this first: {reason}"
    if status == "failed":
        return f"No suggestion. Reading the flagged columns as text failed: {reason}"
    verification = suggestion["verification"]
    after = verification["cells_after"]
    verdict = f"Verified by reading the file again: {_cells(after)} differ{'s' if after == 1 else ''} (was {verification['cells_before']})"
    if after:
        verdict += "\nNot fixed: " + ", ".join(
            f"{_one_line(column['pandas_name'])} ({_cells(column['cells'])})" for column in verification["columns_after"])
    names = ", ".join(_one_line(column["pandas_name"]) for column in suggestion["columns"])
    return (f"Suggestion: read as text in both engines: {names}\n\n{suggestion['pandas']}\n\n"
            f"{suggestion['duckdb']}\n\n{verdict}")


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
    if "suggestion" in report:
        lines += ["", _suggestion_text(report["suggestion"])]
    return "\n".join(lines)


def _unreadable(path):
    """Return why path cannot be read as a regular file, or None."""
    try:
        return None if stat.S_ISREG(Path(path).stat().st_mode) else "not a regular file"
    except (OSError, ValueError) as exc:
        return exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)


def _load_inspect(parser):
    try:
        from .core import inspect
    except ImportError as exc:
        dependency = exc.name or "required dependency"
        parser.exit(3, f"twinread: error: {dependency} is not installed\n")
    return inspect


def _report(inspect, path, all_cells, with_suggestion):
    report = inspect(path, all_cells=all_cells)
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
    if with_suggestion:
        from .suggest import suggest
        report["suggestion"] = suggest(report)
    return report


def _warn(message):
    try:
        print(message, file=sys.stderr)
    except (OSError, UnicodeError, AttributeError):
        pass


def _write(output):
    """Print output to stdout and return whether it was written."""
    try:
        if sys.stdout is None:
            raise AttributeError("stdout unavailable")
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(output.encode(encoding, errors="backslashreplace").decode(encoding), file=sys.stdout)
        sys.stdout.flush()
    except (OSError, UnicodeError, AttributeError) as exc:
        _warn(f"twinread: output failed: {type(exc).__name__}")
        return False
    return True


def _compare_many(parser, args):
    """Report on each path in order, then a summary. The highest exit code of any file wins."""
    inspect = None
    entries = []
    codes = []
    for path in args.files:
        reason = _unreadable(path)
        if reason is not None:
            _warn(f"twinread: error: cannot read {path}: {reason}")
            entries.append({"file": path, "error": reason})
            codes.append(3)
            continue
        inspect = inspect or _load_inspect(parser)
        report = _report(inspect, path, args.all, args.suggest)
        codes.append(report["summary"]["exit_code"])
        if args.json:
            entries.append(report)
        elif not _write(_text(report) + "\n"):
            return 4
    agree, differ, cannot_compare, unreadable = (codes.count(code) for code in range(4))
    if args.json:
        output = json.dumps({
            "tool": "csv-twinread", "version": __version__, "files": entries,
            "summary": {"files": len(codes), "agree": agree, "differ": differ, "cannot_compare": cannot_compare,
                        "unreadable": unreadable, "exit_code": max(codes)},
        }, ensure_ascii=True)
    else:
        output = (f"{len(codes)} files: {agree} agree, {differ} differ, "
                  f"{cannot_compare} cannot be compared, {unreadable} unreadable")
    return max(codes) if _write(output) else 4


def main(argv=None):
    parser = Parser(prog="twinread", description="Compare pandas and DuckDB default CSV reads.",
                    epilog="Exit codes: 0 no value differences; 1 differences; 2 cannot compare; 3 bad input; 4 output failed. "
                           "With several files, the highest code of any file is used.")
    parser.add_argument("files", metavar="PATH", nargs="+", help="CSV file to compare; give several to check each one")
    parser.add_argument("--json", action="store_true", help="write a machine-readable JSON report")
    parser.add_argument("--all", action="store_true", help="include every differing cell in --json output")
    parser.add_argument("--suggest", action="store_true",
                        help="print pandas and DuckDB reads that agree, checked by reading the file again")
    parser.add_argument("--version", action="version", version=f"csv-twinread {__version__}",
                        help="show the version and exit")
    args = parser.parse_args(argv)
    if len(args.files) > 1:
        return _compare_many(parser, args)
    path = args.files[0]
    reason = _unreadable(path)
    if reason is not None:
        parser.exit(3, f"twinread: error: cannot read {path}: {reason}\n")
    report = _report(_load_inspect(parser), path, args.all, args.suggest)
    if not _write(json.dumps(report, ensure_ascii=True) if args.json else _text(report)):
        return 4
    return report["summary"]["exit_code"]


def _entrypoint():
    result = main()
    if result == 4:
        # Do not let Python's final flush replace the output failure exit code.
        sys.stdout = None
        sys.stderr = None
    return result


if __name__ == "__main__":
    raise SystemExit(_entrypoint())
