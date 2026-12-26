"""Compare the two engines' CSV reads: unmodified, or with one given delimiter."""

from collections import Counter
import csv
import datetime as dt
from decimal import Decimal, InvalidOperation
import glob
import numbers
import os
from pathlib import PureWindowsPath
import platform
import re
import shutil
import sys
import tempfile

import duckdb
import pandas as pd

from . import __version__


NUMBER_TEXT = re.compile(r"^[+-]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
BACKSLASH = re.compile(r'\\(["\\])?')
NOT_UTF8 = "File is not valid UTF-8"
COMPRESSED = (".gz", ".bz2", ".zip", ".xz", ".zst", ".tar", ".tgz", ".tbz2", ".txz")
TRUE_TEXT = {"true", "t", "yes", "y", "1"}
FALSE_TEXT = {"false", "f", "no", "n", "0"}


def _plain(value):
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if hasattr(value, "item"):
        try:
            return value.item()
        except (TypeError, ValueError, AttributeError):
            pass
    return value


def _repr_value(value):
    if isinstance(value, dt.datetime) and value.utcoffset() is not None:
        try:
            value = value.astimezone(dt.timezone.utc)
        except OverflowError:
            value = value.replace(tzinfo=dt.timezone(value.utcoffset()))
    return repr(value)


def compare_cell(pandas_value, duckdb_value):
    """Return equal, type, missing, or value, in specification order."""
    a, b = _plain(pandas_value), _plain(duckdb_value)
    a_missing, b_missing = bool(pd.isna(a)), b is None
    if a_missing and b_missing:
        return "equal"
    if a_missing or b_missing:
        return "missing"
    if type(a) is type(b) and a == b:
        return "equal"

    if (isinstance(a, bool) and isinstance(b, str)) or (isinstance(b, bool) and isinstance(a, str)):
        flag, word = (a, b) if isinstance(a, bool) else (b, a)
        word = word.strip().lower()
        return "type" if (flag and word in TRUE_TEXT) or (not flag and word in FALSE_TEXT) else "value"

    if (isinstance(a, bool) and isinstance(b, numbers.Number)) or (isinstance(b, bool) and isinstance(a, numbers.Number)):
        flag, number = (a, b) if isinstance(a, bool) else (b, a)
        return "type" if int(flag) == number else "value"

    def numeric(x):
        return isinstance(x, (int, float, Decimal)) and not isinstance(x, bool)

    if numeric(a) and numeric(b):
        return "type" if a == b else "value"

    if (numeric(a) and isinstance(b, str)) or (numeric(b) and isinstance(a, str)):
        number, word = (a, b) if numeric(a) else (b, a)
        word = word.strip()
        if not NUMBER_TEXT.fullmatch(word):
            return "value"
        try:
            target = Decimal(repr(number)) if isinstance(number, float) else number
            return "type" if Decimal(word) == target else "value"
        except InvalidOperation:
            return "value"

    if (isinstance(a, (dt.date, dt.datetime, dt.time)) and isinstance(b, str)) or (isinstance(b, (dt.date, dt.datetime, dt.time)) and isinstance(a, str)):
        date, word = (a, b) if isinstance(a, (dt.date, dt.datetime, dt.time)) else (b, a)
        if word == date.isoformat():
            return "type"
        try:
            if isinstance(date, dt.time):
                parts = re.fullmatch(r"(\d{1,2}):(\d{1,2}):(\d{1,2})(\.\d+)?", word)
                if parts:
                    hour, minute, second, fraction = parts.groups()
                    word = f"{int(hour):02}:{int(minute):02}:{int(second):02}{fraction or ''}"
                elif re.fullmatch(r"\d:\d{2}", word):
                    word = "0" + word
                fraction = re.search(r"\.(\d+)$", word)
                if fraction and any(digit != "0" for digit in fraction.group(1)[6:]):
                    return "value"
            parsed = (dt.datetime.fromisoformat(word) if isinstance(date, dt.datetime) else
                      dt.time.fromisoformat(word) if isinstance(date, dt.time) else dt.date.fromisoformat(word))
            if isinstance(date, dt.datetime) and date.utcoffset() is not None and parsed.utcoffset() is not None:
                return "type" if parsed - date == dt.timedelta(0) else "value"
            return "type" if parsed == date else "value"
        except ValueError:
            return "value"

    return "type" if str(a) == str(b) else "value"


def _category(name, engine):
    name = str(name)
    if engine == "pandas":
        if name.startswith("int") or name.startswith("uint"):
            return "int"
        if name.startswith("float"):
            return "float"
        if name in {"object", "str", "string"} or name.startswith("string["):
            return "str"
        if name in {"bool", "boolean"}:
            return "bool"
        if name.startswith("datetime64"):
            return "datetime"
    else:
        if name in {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT"}:
            return "int"
        if name in {"FLOAT", "DOUBLE"} or name.startswith("DECIMAL("):
            return "float"
        if name == "VARCHAR":
            return "str"
        if name == "BOOLEAN":
            return "bool"
        if name == "DATE":
            return "date"
        if name.startswith("TIMESTAMP"):
            return "datetime"
    return "other"


def _whitespace(delimiter):
    """Return the characters pandas treats as white space when it looks for blank lines."""
    return " \t".replace(delimiter, "")


def _raw_rows(path, delimiter=",", skipinitialspace=False, escaped_quotes=False):
    """Return (start line, fields, line ending) per record; blank lines have no fields.

    Lines of only spaces and tabs before the header count as blank, because pandas skips them. Quoted spaces do not.
    escaped_quotes: read a backslash before a quote or another backslash as an escape, and any other backslash as text.
    """
    rows = []
    header_seen = False
    last_line = ""

    def lines(stream):
        nonlocal last_line
        for last_line in stream:
            yield BACKSLASH.sub(lambda match: match[0] if match[1] else "\\\\", last_line) if escaped_quotes else last_line

    previous_limit = csv.field_size_limit()
    field_limit = sys.maxsize
    try:
        while True:
            try:
                csv.field_size_limit(field_limit)
                break
            except OverflowError:
                field_limit //= 10
        with open(path, encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(lines(stream), delimiter=delimiter, skipinitialspace=skipinitialspace,
                                escapechar="\\" if escaped_quotes else None, doublequote=not escaped_quotes)
            previous_line = 0
            for fields in reader:
                start = previous_line + 1
                previous_line = reader.line_num
                if not header_seen and start == previous_line and not last_line.strip(_whitespace(delimiter) + "\r\n"):
                    fields = []
                header_seen = header_seen or bool(fields)
                ending = last_line[len(last_line.rstrip("\r\n")):]
                rows.append((start, fields, "\r\n" if ending.endswith("\r\n") else ending[-1:]))
    finally:
        csv.field_size_limit(previous_limit)
    return rows


def _index_fields(rows):
    """Count the leading fields pandas takes as its index: the first data row's surplus over the header.

    The index itself cannot tell: pandas turns labels such as 0, 1, 2 into the same RangeIndex it uses by default.
    """
    widths = [len(fields) for _, fields, _ in rows if len(fields) > 1 or "".join(fields).strip() or fields == [""]]
    return max(widths[1] - widths[0], 0) if len(widths) > 1 else 0


def _dropped_field_lines(path, rows, delimiter):
    """Map the start line of each record whose empty first field pandas drops to whether anything is left of it.

    It does so when a CR line ending follows a blank line and the next record starts with the delimiter.
    pandas then skips a record with nothing left, such as a lone delimiter, as a blank line.
    """
    if not any(ending == "\r" for _, _, ending in rows):
        return {}
    starts = {start for start, _, _ in rows}
    spaces = _whitespace(delimiter)
    dropped = {}
    previous = ""
    with open(path, encoding="utf-8-sig", newline="") as stream:
        for number, line in enumerate(stream, 1):
            if (line.startswith(delimiter) and previous.endswith("\r") and not previous.strip(spaces + "\r")
                    and number in starts and number - 1 in starts):
                dropped[number] = bool(line[1:].strip(spaces + "\r\n"))
            previous = line
    return dropped


def _spaces_lines(path, rows):
    """Return the lines after the header that hold only unquoted spaces or tabs."""
    starts = {start for start, fields, _ in rows if len(fields) == 1 and fields[0] and not fields[0].strip(" \t")}
    if not starts:
        return []
    with open(path, encoding="utf-8-sig", newline="") as stream:
        return [number for number, line in enumerate(stream, 1) if number in starts and '"' not in line]


def _ignored_lines(path, rows, skipped_rows, comment, header_found, quote):
    """Return the start lines of the records DuckDB skipped as comments, and of those it skipped at the top.

    Also return the line DuckDB starts reading at after the skipped ones, or None if it skipped or reads none.
    skipped_rows, comment, quote: what DuckDB detected. pandas skips neither kind, only blank lines.
    """
    comments = []
    if comment == "#" and rows:
        starts = {start for start, _, _ in rows}
        with open(path, encoding="utf-8-sig", newline="") as stream:
            comments = [number for number, line in enumerate(stream, 1) if number in starts and line.lstrip(" ").startswith("#")]
    if not rows or not skipped_rows:
        return comments, [], None
    # DuckDB counts skipped records, so a quoted line break does not add to the count. If it did not detect
    # the double quote, every line is a record to it. It leaves out comments or, before 1.3, blank lines.
    lines = [start for start, _, _ in rows]
    comment_lines, blank = set(comments), {start for start, fields, _ in rows if not fields}
    if quote != '"':
        with open(path, encoding="utf-8-sig", newline="") as stream:
            lines = []
            for number, line in enumerate(stream, 1):
                lines.append(number)
                if not line.strip("\r\n"):
                    blank.add(number)
    uncounted = blank if tuple(map(int, duckdb.__version__.split(".")[:2])) < (1, 3) else comment_lines
    unskipped = [line for line in lines if line not in uncounted][skipped_rows:]
    first_line = next((line for line in unskipped if line not in blank and line not in comment_lines), None)
    skipped = [(start, fields[0]) for start, fields, _ in rows
               if fields and start not in comment_lines and (first_line is None or start < first_line)]
    # If DuckDB found no header, a skipped top line not written as a comment is the file's own header.
    # The later rows that do not fit it are then the cause to report.
    if skipped and not header_found and not skipped[0][1].lstrip(" ").startswith("#"):
        skipped = []
    return comments, [start for start, _ in skipped], first_line


def _trailing_comma_cause(rows, structure, first_line, ignored, delimiter):
    """Name the rows whose extra commas, or other delimiters, at the end make pandas fail, or return None.

    first_line, ignored: the line DuckDB starts reading at and the lines only it skips, from _ignored_lines.
    """
    records = [(start, fields) for start, fields, _ in rows if fields and start not in ignored]
    # pandas expects the width of the header or, if it is longer, of the first data row.
    expected = re.search(r"Expected (\d+) fields in line (\d+)", structure["pandas"]["error"])
    if not records or not expected or int(expected[1]) < len(records[0][1]):
        return None
    width, columns = int(expected[1]), len(structure["duckdb"]["columns"])
    # pandas counts records, not lines. Another cause, such as a non-empty extra field, may have stopped it first.
    stopped = next((start for start, _, _ in rows[int(expected[2]) - 1:]), None)
    longer = [(start, len(fields)) for start, fields in records if len(fields) > width and not any(fields[width:])]
    if stopped not in [start for start, _ in longer]:
        return None
    if columns == width:
        effect = "DuckDB drops it"
    elif columns == 1:
        effect = "DuckDB reads each line as one column"
    elif first_line is not None and first_line > records[0][0] and not ignored:
        effect = f"DuckDB skips the header and starts reading at line {first_line}"
    else:
        return None
    return (f"rows with extra {'commas' if delimiter == ',' else 'delimiters'} at the end: {len(longer)}, first at line {longer[0][0]} "
            f"({longer[0][1]} fields instead of {width}); pandas stops at the extra field, {effect}")


def _resplit_line(rows, other_rows, structure, header_found):
    """Return the first line whose fields split differently in other_rows, the same file read by another quote rule.

    Only when that reading has exactly DuckDB's rows and columns, so a stray quote is not blamed.
    """
    duckdb_side = structure["duckdb"]
    records = [fields for _, fields, _ in other_rows if fields]
    if len(records) != duckdb_side["rows"] + header_found or any(len(fields) != len(duckdb_side["columns"]) for fields in records):
        return None

    def shape(rows):
        following = [row[0] for row in rows[1:]] + [None]
        return [(start, len(fields), end) for (start, fields, _), end in zip(rows, following)]

    return next((plain[0] for plain, other in zip(shape(rows), shape(other_rows)) if plain != other), None)


def _add_quote_rule(path, rows, structure, header_found, escape, delimiter):
    """Name the quote rule that makes DuckDB split the fields differently from pandas; return whether one was found."""
    # csv.reader rejects a delimiter that is also its escape character, or a space together with skipinitialspace.
    if escape == "\\" and delimiter != "\\":
        line = _resplit_line(rows, _raw_rows(path, delimiter, escaped_quotes=True), structure, header_found)
        if line is not None:
            structure["problems"].append("backslash before a quote: DuckDB reads it as an escaped quote, "
                                         f"pandas ends the field there; first at line {line}")
            return True
    if delimiter == " ":
        return False
    line = _resplit_line(rows, _raw_rows(path, delimiter, skipinitialspace=True), structure, header_found)
    if line is not None:
        structure["problems"].append("spaces before an opening quote: pandas does not treat the field as quoted, "
                                     f"DuckDB does; first at line {line}")
    return line is not None


def _spaces_header_line(rows, structure):
    """Return the line before the header that a one-column DuckDB read took as its header, or None.

    DuckDB then returns every later line as a row, so its row count tells which line it was.
    """
    if len(structure["duckdb"]["columns"]) != 1:
        return None
    position = len(rows) - structure["duckdb"]["rows"] - 1
    header = next((index for index, row in enumerate(rows) if row[1]), 0)
    return rows[position][0] if 0 <= position < header else None


def _blocking_causes(path, rows, structure, resplit, header_found, quote_rule, comments, skipped, first_line):
    """Name the quote, line ending, skipped line, header or field count problems behind a blocked comparison.

    resplit: DuckDB split the fields by other rules, so field counts of the comma-separated rows explain nothing.
    quote_rule: a quote rule is already named, which also explains field counts and a quote only pandas leaves open.
    comments, skipped: the lines only DuckDB skips, from _ignored_lines. The header and field counts leave them out.
    first_line: the line DuckDB starts reading at, which can be inside a record if it did not detect the double quote.
    """
    causes = []
    records = [row for row in rows if row[1]]
    if records and not quote_rule and "EOF inside string" in (structure["pandas"]["error"] or ""):
        causes.append(f"unclosed quote: the record starting at line {records[-1][0]} runs to the end of the file")
    if structure["duckdb"]["error"]:
        endings = Counter(row[2] for row in rows)
        found = [f"{endings[ending]} {name}" for ending, name in (("\r\n", "CRLF"), ("\n", "LF"), ("\r", "CR")) if endings[ending]]
        if len(found) > 1:
            causes.append("mixed line endings: " + ", ".join(found))
    if comments:
        causes.append(f"lines starting with '#': {len(comments)}, first at line {comments[0]}; "
                      "DuckDB skips them as comments, pandas does not")
    ignored = {*comments, *skipped}
    records = [row for row in records if row[0] not in ignored]
    if skipped:
        first_read = f"starts reading at line {first_line}" if first_line is not None else "reads no line"
        causes.append(f"DuckDB {first_read}: it skips {len(skipped)} earlier line(s) that pandas does not skip, "
                      f"first at line {skipped[0]}")
    if not records or (skipped and records[0][0] != first_line):
        return causes
    header_line, header, _ = records[0]
    if "row counts differ" in structure["problems"]:
        spaces_line = _spaces_header_line(rows, structure) if header_found else None
        if spaces_line is not None:
            causes.append(f"line {spaces_line} holds only spaces or tabs: pandas skips it, DuckDB reads it as the header")
        elif not header_found:
            causes.append(f"DuckDB found no header and read line {header_line} as data")
    elif ignored and not header_found and structure["duckdb"]["rows"] == len(records):
        causes.append(f"DuckDB found no header and read line {header_line} as data")
    if resplit or quote_rule:
        return causes
    if "column counts differ" in structure["problems"]:
        for word, uneven in (("fewer", [row for row in records if len(row[1]) < len(header)]),
                             ("more", [row for row in records if len(row[1]) > len(header)])):
            if uneven:
                causes.append(f"rows with {word} fields than the header: {len(uneven)}, first at line {uneven[0][0]} "
                              f"({len(uneven[0][1])} instead of {len(header)})")
    elif "row counts differ" in structure["problems"] and len(header) == 1:
        blank = [row[0] for row in rows if not row[1] and row[0] > header_line]
        if blank:
            causes.append(f"blank lines: {len(blank)}, first at line {blank[0]}; "
                          "DuckDB reads each as a NULL row in a one-column file")
        spaces = _spaces_lines(path, rows)
        if spaces:
            causes.append(f"lines of only spaces or tabs: {len(spaces)}, first at line {spaces[0]}; "
                          "pandas skips them, DuckDB reads each as a row in a one-column file")
    return causes


def _encoding_problem(path):
    """Return where a file stops being valid UTF-8, or None.

    A compressed file is skipped: the engines decompress it, so positions in the file itself mean nothing.
    """
    if path.lower().endswith(COMPRESSED):
        return None
    try:
        with open(path, "rb") as stream:
            data = stream.read()
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = len(re.findall(rb"\r\n|\r|\n", data[:exc.start])) + 1
        problem = f"{NOT_UTF8}: the first invalid byte is 0x{data[exc.start]:02x} at byte offset {exc.start} (line {line})"
        # A UTF-32 mark also starts with FF FE.
        if data.startswith((b"\xff\xfe", b"\xfe\xff")) and not data.startswith(b"\xff\xfe\x00\x00"):
            problem += "; the file starts with a UTF-16 byte order mark, so it is UTF-16"
        return problem
    except OSError:
        pass
    return None


def _duckdb_path(path):
    if os.name == "nt":
        return glob.escape(PureWindowsPath(path).as_posix())
    return path if "\\" in path else glob.escape(path)


def _duckdb_read(path, given_delimiter):
    if os.name != "nt" and "\\" in path and any(char in path for char in "*?["):
        with tempfile.TemporaryDirectory() as directory:
            safe_path = os.path.join(directory, "source.csv")
            shutil.copyfile(path, safe_path)
            return _duckdb_read_pattern(safe_path, given_delimiter)
    return _duckdb_read_pattern(_duckdb_path(path), given_delimiter)


def _duckdb_read_pattern(pattern, given_delimiter):
    """Return the relation, its rows, and what DuckDB used: delimiter, header, escape, skipped records, comment, quote."""
    relation = duckdb.read_csv(pattern) if given_delimiter is None else duckdb.read_csv(pattern, delimiter=given_delimiter)
    rows = relation.fetchall()
    try:
        option, values = ("", [pattern]) if given_delimiter is None else (", delim = ?", [pattern, given_delimiter])
        delimiter, header_found, escape, skipped, comment, quote = duckdb.execute(
            f"SELECT Delimiter, HasHeader, Escape, SkipRows, Comment, Quote FROM sniff_csv(?{option})", values).fetchall()[0]
    except duckdb.Error:
        delimiter, header_found, escape, skipped, comment, quote = given_delimiter, True, None, 0, None, None
    return relation, rows, delimiter if len(relation.columns) > 1 else None, header_found, escape, skipped, comment, quote


def inspect(path, all_cells=False, delimiter=None):
    """Compare both reads of a file. delimiter: one character for both engines, or None to keep their defaults."""
    path = str(path)
    separator = "," if delimiter is None else delimiter
    report = {
        "file": path,
        "versions": {"pandas": pd.__version__, "duckdb": duckdb.__version__, "python": platform.python_version(), "twinread": __version__},
        "structure": {"blocking": False, "problems": [], "pandas": {"rows": None, "columns": [], "error": None}, "duckdb": {"rows": None, "columns": [], "error": None, "delimiter": None}},
        "columns": [],
        "summary": {"value_columns": 0, "missing_columns": 0, "type_columns": 0, "equal_columns": 0},
    }
    if delimiter is not None:
        report["delimiter"] = delimiter
    structure = report["structure"]
    frame = relation = None
    header_found = True
    escape = comment = quote = None
    skipped_rows = 0
    try:
        raw_rows = _raw_rows(path, separator)
    except (OSError, UnicodeError, csv.Error):
        raw_rows = []
    try:
        frame = pd.read_csv(path) if delimiter is None else pd.read_csv(path, sep=delimiter)
        structure["pandas"].update(rows=len(frame), columns=list(frame.columns))
    except Exception as exc:
        structure["pandas"]["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        structure["problems"].append("pandas read failed")
        if isinstance(exc, pd.errors.EmptyDataError) and not any(fields for _, fields, _ in raw_rows):
            structure["problems"].append("the file has no header and no data rows")
    try:
        relation, duck_rows, duck_delimiter, header_found, escape, skipped_rows, comment, quote = _duckdb_read(path, delimiter)
        duck_types = [str(t) for t in relation.types]
        structure["duckdb"].update(rows=len(duck_rows), columns=list(relation.columns), delimiter=duck_delimiter)
    except Exception as exc:
        structure["duckdb"]["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        structure["problems"].append("DuckDB read failed")
        relation = None  # read_csv 是延後執行，錯誤可能到 fetchall 才出現
    if structure["pandas"]["error"] or structure["duckdb"]["error"]:
        encoding_problem = _encoding_problem(path)
        if encoding_problem:
            structure["problems"].append(encoding_problem)
    if delimiter is not None and {len(side["columns"]) for side in (structure["pandas"], structure["duckdb"]) if not side["error"]} == {1}:
        structure["problems"].append(f"only one column was read with the delimiter {delimiter!r}; check that the file uses it")
    other_delimiter = structure["duckdb"]["delimiter"] not in {None, separator}
    comments, skipped, first_line = _ignored_lines(path, raw_rows, skipped_rows, comment, header_found, quote)
    dropped = _dropped_field_lines(path, raw_rows, separator)
    dropped_problem = (f"blank line before a row that starts with {'a comma' if separator == ',' else 'the delimiter'}: with CR line endings pandas drops "
                       f"the empty first field, DuckDB keeps it; rows: {len(dropped)}, first at line {next(iter(dropped))}") if dropped else None
    if frame is None or relation is None:
        structure["blocking"] = True
        if dropped_problem and relation is not None:
            structure["problems"].append(dropped_problem)
        quote_rule = False
        if raw_rows and relation is not None and not other_delimiter:
            quote_rule = _add_quote_rule(path, raw_rows, structure, header_found, escape, separator)
        structure["problems"] += _blocking_causes(path, raw_rows, structure, other_delimiter, header_found, quote_rule, comments, skipped, first_line)
        if frame is None and relation is not None and not other_delimiter and not quote_rule:
            trailing_comma = _trailing_comma_cause(raw_rows, structure, first_line, {*comments, *skipped}, separator)
            if trailing_comma:
                structure["problems"].append(trailing_comma)
        return report
    if len(frame.columns) != len(relation.columns):
        structure["problems"].append("column counts differ")
        structure["blocking"] = True
    elif other_delimiter:
        structure["problems"].append("delimiters differ")
        structure["blocking"] = True
    if len(frame) != len(duck_rows):
        structure["problems"].append("row counts differ")
        structure["blocking"] = True
    # Equal row counts do not line up when DuckDB drops a comment among the data but keeps the header as a row.
    if comments and comments[-1] > next(start for start, fields, _ in raw_rows if fields):
        structure["blocking"] = True
    shift = _index_fields([(start, fields if start not in dropped else fields[1:] if dropped[start] else [], ending)
                           for start, fields, ending in raw_rows])
    if shift:
        structure["problems"].append(f"pandas used the first {shift} field(s) of each row as its index, shifting its columns")
    if dropped_problem:
        structure["problems"].append(dropped_problem)
    quote_rule = False
    if raw_rows and (structure["blocking"] or shift) and not other_delimiter:
        quote_rule = _add_quote_rule(path, raw_rows, structure, header_found, escape, separator)
    if structure["blocking"]:
        structure["problems"] += _blocking_causes(path, raw_rows, structure, other_delimiter, header_found, quote_rule, comments, skipped, first_line)
        return report
    if list(frame.columns) != list(relation.columns):
        structure["problems"].append("column names differ")

    raw = [row for row in raw_rows if row[1]][1:]
    if len(raw) != len(frame):
        raw = None

    for col_index, (p_name, d_name) in enumerate(zip(frame.columns, relation.columns)):
        p_type, d_type = str(frame.dtypes.iloc[col_index]), duck_types[col_index]
        entry = {"index": col_index, "pandas_name": p_name, "duckdb_name": d_name,
                 "pandas_type": p_type, "duckdb_type": d_type, "kind": None,
                 "missing_cells": 0, "value_cells": 0, "cells": [] if all_cells else None, "first": None}
        for row_index, duck_row in enumerate(duck_rows):
            a, b = _plain(frame.iat[row_index, col_index]), _plain(duck_row[col_index])
            kind = compare_cell(a, b)
            if kind not in {"missing", "value"}:
                continue
            entry[f"{kind}_cells"] += 1
            line = raw[row_index][0] if raw else None
            text = raw[row_index][1][col_index] if raw and col_index < len(raw[row_index][1]) else None
            cell = {"row": row_index + 1, "line": line, "raw": text,
                    "pandas": None if bool(pd.isna(a)) else _repr_value(a), "duckdb": None if b is None else _repr_value(b),
                    "pandas_py_type": type(a).__name__, "duckdb_py_type": type(b).__name__, "kind": kind}
            if entry["first"] is None:
                entry["first"] = cell
            if all_cells:
                entry["cells"].append(cell)
        entry["kind"] = ("value" if entry["value_cells"] else "missing" if entry["missing_cells"]
                         else "type" if _category(p_type, "pandas") != _category(d_type, "duckdb") else "equal")
        report["summary"][f"{entry['kind']}_columns"] += 1
        report["columns"].append(entry)
    return report
