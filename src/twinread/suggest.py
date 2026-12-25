"""Suggest pandas and DuckDB reads that agree, and check them by reading the file again."""

import os
import warnings

import duckdb
import pandas as pd

from .core import _duckdb_path, compare_cell


def _source(value):
    """Return Python source for a read argument."""
    if value is str:
        return "str"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_source(key)}: {_source(item)}" for key, item in value.items()) + "}"
    return repr(value)


def _code(module, alias, result, path, options):
    """Return a runnable snippet that calls the module's read_csv with exactly these arguments."""
    arguments = [_source(path), *(f"{name}={_source(value)}" for name, value in options.items())]
    statement = f"import {module}" if module == alias else f"import {module} as {alias}"
    return "\n".join([statement, "", f"{result} = {alias}.read_csv(", *(f"    {argument}," for argument in arguments), ")"])


def _repeated_names(path, delimiter):
    """Return the non-empty header names that occur more than once."""
    header = pd.read_csv(path, sep=delimiter, header=None, nrows=1, dtype=str, keep_default_na=False).iloc[0].tolist()
    return [name for name in dict.fromkeys(header) if name and header.count(name) > 1]


def _blockers(report):
    """Return what must be fixed in the file before read arguments can help."""
    path, structure = report["file"], report["structure"]
    delimiter, given_delimiter = structure["duckdb"]["delimiter"], report.get("delimiter", ",")
    blockers = [problem for problem in structure["problems"] if problem != "column names differ"]
    blockers += [f"{engine}: {structure[engine]['error']}" for engine in ("pandas", "duckdb") if structure[engine]["error"]]
    if delimiter not in {None, given_delimiter}:
        blockers.append(f"DuckDB split fields on {delimiter!r}, pandas on ','")
    if not structure["blocking"] and "column names differ" in structure["problems"]:
        repeated = _repeated_names(path, given_delimiter)
        if repeated:
            blockers.append("column names are repeated: " + ", ".join(map(repr, repeated)))
    return blockers


def _count_differences(pandas_path, pandas_options, duckdb_path, duckdb_options):
    """Read the file with both engines and return the number of differing cells per column position."""
    with warnings.catch_warnings():
        # The default read already warned about columns of mixed types.
        warnings.simplefilter("ignore", pd.errors.DtypeWarning)
        frame = pd.read_csv(pandas_path, **pandas_options)
    relation = duckdb.read_csv(duckdb_path, **duckdb_options)
    rows = relation.fetchall()
    if (len(frame), len(frame.columns)) != (len(rows), len(relation.columns)):
        raise ValueError("the engines returned different numbers of rows or columns")
    return [sum(compare_cell(a, row[index]) in {"missing", "value"} for a, row in zip(frame.iloc[:, index].tolist(), rows))
            for index in range(len(frame.columns))]


def suggest(report):
    """Return the suggestion for a report from inspect.

    status: "suggested" (both snippets ran; see verification), "nothing_to_fix", "blocked" (the file must be
    fixed first) or "failed" (the suggested reads did not work, so no code is given).
    """
    path = report["file"]
    result = {"status": "blocked", "reason": None, "columns": [], "pandas": None, "duckdb": None, "verification": None}
    blockers = _blockers(report)
    if blockers:
        result["reason"] = "; ".join(blockers)
        return result

    def names(column):
        return {"index": column["index"], "pandas_name": column["pandas_name"], "duckdb_name": column["duckdb_name"]}

    flagged = [column for column in report["columns"] if column["kind"] in {"value", "missing"}]
    if not flagged:
        result["status"] = "nothing_to_fix"
        if report["structure"]["problems"]:
            result["reason"] = "only the column names differ"
        return result
    if os.name != "nt" and "\\" in path and any(char in path for char in "*?["):
        result["reason"] = "DuckDB cannot open a path that has both a backslash and one of * ? [; rename the file"
        return result

    result["columns"] = [names(column) for column in flagged]
    # The snippets and the check below both use these, so the printed code is the code that was checked.
    duckdb_path = _duckdb_path(path)
    pandas_options = {"dtype": {column["pandas_name"]: str for column in flagged},
                      "keep_default_na": False, "na_values": [""]}
    duckdb_options = {"dtype": {column["duckdb_name"]: "VARCHAR" for column in flagged}}
    if "delimiter" in report:
        pandas_options = {"sep": report["delimiter"], **pandas_options}
        duckdb_options = {"delimiter": report["delimiter"], **duckdb_options}
    try:
        counts = _count_differences(path, pandas_options, duckdb_path, duckdb_options)
    except Exception as exc:
        message = (str(exc).splitlines() or [""])[0]
        result.update(status="failed", reason=f"{type(exc).__name__}: {message}")
        return result
    result.update(
        status="suggested",
        pandas=_code("pandas", "pd", "df", path, pandas_options),
        duckdb=_code("duckdb", "duckdb", "rel", duckdb_path, duckdb_options),
        verification={
            "cells_before": sum(column["missing_cells"] + column["value_cells"] for column in flagged),
            "cells_after": sum(counts),
            "columns_after": [{**names(column), "cells": count} for column, count in zip(report["columns"], counts) if count],
        })
    return result
