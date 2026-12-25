"""Command line interface for CSV twinread."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys

from . import __version__


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def _delimiter(value):
    """Return the character a --delimiter value stands for."""
    if value == "tab":
        return "\t"
    if len(value) != 1 or not value.isascii() or value in '"\r\n':
        raise argparse.ArgumentTypeError("must be one ASCII character other than a double quote or a line break, "
                                         f"or the word tab; got {value!a}")
    return value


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


def _shell(value):
    """Quote a value for the terminal. On Windows, first check a file name with _expands."""
    return f'"{value}"' if os.name == "nt" else shlex.quote(value)


def _expands(path):
    """Return whether a Windows shell could expand or run part of path inside double quotes.

    PowerShell expands $ and backticks there and lets a curly double quote end the string; cmd expands %.
    Single quotes are no way out, because cmd does not know them.
    """
    return os.name == "nt" and re.search('[$`%"\u201c\u201d\u201e]', path) is not None


def _next_step(report, inspect):
    """Return the lines that say how to go on with a file whose encoding or delimiter blocked the comparison."""
    from .core import NOT_UTF8
    path, structure = report["file"], report["structure"]
    # A name that cannot be quoted safely is never part of a command to paste.
    shown, note = path, []
    if _expands(path):
        shown = "PATH.csv"
        note = ["Replace PATH.csv with the file's name, quoted for your shell. "
                "It is left out because PowerShell or cmd could expand or run part of it, even in double quotes:"]
    source = ("-- " if path.startswith("-") else "") + _shell(shown)
    if any(problem.startswith(NOT_UTF8) for problem in structure["problems"]):
        name = Path(shown)
        target = str(name.with_name(f"{name.stem}.utf8{name.suffix}"))
        return ["Convert the file to UTF-8 first. Replace ENCODING with the file's real encoding; twinread does not guess it:",
                *note, f"iconv -f ENCODING -t UTF-8 {source} > {_shell(target)}"]
    delimiter = structure["duckdb"]["delimiter"]
    if "delimiter" in report or delimiter in {None, ","}:
        return []
    try:
        _delimiter(delimiter)
    except argparse.ArgumentTypeError:
        return []
    # A single data row is quick to check: if it agrees with that delimiter, another run would show nothing.
    if structure["duckdb"]["rows"] == 1 and _exit_code(inspect(path, delimiter=delimiter)) == 0:
        return []
    return [*note, f"Try: twinread --delimiter {'tab' if delimiter == chr(9) else _shell(delimiter)} {source}"]


def _text(report, inspect):
    versions = report["versions"]
    structure = report["structure"]
    lines = [f"{report['file']} — pandas {versions['pandas']}, DuckDB {versions['duckdb']}, Python {versions['python']}, twinread {versions['twinread']}"]
    for problem in structure["problems"]:
        lines.append(f"Structure: {problem}")
    delimiter = structure["duckdb"]["delimiter"]
    if delimiter not in {None, report.get("delimiter", ",")}:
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
    lines += _next_step(report, inspect)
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


def _exit_code(report):
    if report["structure"]["blocking"]:
        return 2
    if report["structure"]["problems"] or any(column["kind"] in {"value", "missing"} for column in report["columns"]):
        return 1
    return 0


def _report(inspect, path, args):
    report = inspect(path, all_cells=args.all, delimiter=args.delimiter)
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
    summary["exit_code"] = _exit_code(report)
    if args.suggest:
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
        report = _report(inspect, path, args)
        codes.append(report["summary"]["exit_code"])
        if args.json:
            entries.append(report)
        elif not _write(_text(report, inspect) + "\n"):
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
    parser.add_argument("--delimiter", metavar="CHAR", type=_delimiter,
                        help="field separator for both engines and for every file given: one ASCII character, or tab "
                             "(default: pandas uses a comma, DuckDB detects it)")
    parser.add_argument("--version", action="version", version=f"csv-twinread {__version__}",
                        help="show the version and exit")
    args = parser.parse_args(argv)
    if len(args.files) > 1:
        return _compare_many(parser, args)
    path = args.files[0]
    reason = _unreadable(path)
    if reason is not None:
        parser.exit(3, f"twinread: error: cannot read {path}: {reason}\n")
    inspect = _load_inspect(parser)
    report = _report(inspect, path, args)
    if not _write(json.dumps(report, ensure_ascii=True) if args.json else _text(report, inspect)):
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
