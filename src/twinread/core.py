"""Compare the two engines' unmodified CSV reads."""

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


def _raw_rows(path):
    rows = []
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
            reader = csv.reader(stream)
            previous_line = 0
            for fields in reader:
                start = previous_line + 1
                previous_line = reader.line_num
                if fields:
                    rows.append((start, fields))
    finally:
        csv.field_size_limit(previous_limit)
    return rows


def _duckdb_path(path):
    if os.name == "nt":
        return glob.escape(PureWindowsPath(path).as_posix())
    return path if "\\" in path else glob.escape(path)


def _duckdb_read(path):
    if os.name != "nt" and "\\" in path and any(char in path for char in "*?["):
        with tempfile.TemporaryDirectory() as directory:
            safe_path = os.path.join(directory, "source.csv")
            shutil.copyfile(path, safe_path)
            relation = duckdb.read_csv(safe_path)
            return relation, relation.fetchall()
    relation = duckdb.read_csv(_duckdb_path(path))
    return relation, relation.fetchall()


def inspect(path, all_cells=False):
    path = str(path)
    report = {
        "file": path,
        "versions": {"pandas": pd.__version__, "duckdb": duckdb.__version__, "python": platform.python_version(), "twinread": __version__},
        "structure": {"blocking": False, "problems": [], "pandas": {"rows": None, "columns": [], "error": None}, "duckdb": {"rows": None, "columns": [], "error": None}},
        "columns": [],
        "summary": {"value_columns": 0, "missing_columns": 0, "type_columns": 0, "equal_columns": 0},
    }
    structure = report["structure"]
    frame = relation = None
    try:
        frame = pd.read_csv(path)
        structure["pandas"].update(rows=len(frame), columns=list(frame.columns))
    except Exception as exc:
        structure["pandas"]["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        structure["problems"].append("pandas read failed")
    try:
        relation, duck_rows = _duckdb_read(path)
        duck_types = [str(t) for t in relation.types]
        structure["duckdb"].update(rows=len(duck_rows), columns=list(relation.columns))
    except Exception as exc:
        structure["duckdb"]["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        structure["problems"].append("DuckDB read failed")
        relation = None  # read_csv 是延後執行，錯誤可能到 fetchall 才出現
    if frame is None or relation is None:
        structure["blocking"] = True
        return report
    if len(frame.columns) != len(relation.columns):
        structure["problems"].append("column counts differ")
        structure["blocking"] = True
    if len(frame) != len(duck_rows):
        structure["problems"].append("row counts differ")
        structure["blocking"] = True
    if structure["blocking"]:
        return report
    if list(frame.columns) != list(relation.columns):
        structure["problems"].append("column names differ")

    raw = None
    try:
        raw = _raw_rows(path)[1:]
        if len(raw) != len(frame):
            raw = None
    except (OSError, UnicodeError, csv.Error):
        pass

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
