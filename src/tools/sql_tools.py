"""The four SQL tools the AutoAnalyst agent uses to investigate the Kauri ERP.

Design philosophy (this is the Night 3 headline): **bad tool descriptions are the #1
cause of bad agents.** The agent only ever knows a tool through its name, docstring, and
parameter docs - so each docstring below is written for the *model*, telling it exactly
when to reach for the tool and what it gets back.

Tool catalogue
--------------
- ``list_tables()``        -> discovery: what tables exist
- ``describe_table(name)`` -> grounding: columns, types, row count, 3 sample rows
- ``execute_sql(query)``   -> action: run ONE read-only SELECT, 5s timeout, markdown table
- ``finalize_answer(...)`` -> control: signal the investigation is complete

Each function is a plain, directly-callable Python function (easy to unit-test by hand).
``get_langchain_tools()`` wraps them for the LangGraph agent in Night 4.
"""
from __future__ import annotations

import re

from . import db

# Statement types that must never run, even though the connection is already read-only.
# The read-only connection is the real guarantee; this list gives the model a *clear,
# early, explained* rejection instead of a cryptic DB error.
_FORBIDDEN = (
    "insert", "update", "delete", "drop", "create", "alter", "attach", "detach",
    "copy", "pragma", "truncate", "grant", "revoke", "install", "load", "export",
    "call", "vacuum",
)
_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


def _strip_comments(sql: str) -> str:
    return _COMMENT_RE.sub(" ", sql)


def _check_read_only_select(query: str) -> str | None:
    """Return an error string if the query is not a single read-only SELECT, else None."""
    q = _strip_comments(query).strip().rstrip(";").strip()
    if not q:
        return "Empty query."
    if ";" in q:
        return "Multiple statements are not allowed - submit a single SELECT."
    low = q.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return "Only SELECT (or WITH ... SELECT) queries are allowed."
    for kw in _FORBIDDEN:
        if re.search(r"\b" + kw + r"\b", low):
            return f"Statement type '{kw}' is not allowed - this tool is read-only."
    return None


# --------------------------------------------------------------------------- tools

def list_tables() -> list[str]:
    """List every table in the Kauri ERP database.

    Call this FIRST on any new question to discover what data exists. Returns a list of
    table names (strings) you can then inspect with describe_table.
    """
    cols, rows, err = db.run_query("SHOW TABLES")
    if err:
        return [f"ERROR: {err}"]
    return [r[0] for r in rows]


def describe_table(name: str) -> str:
    """Describe one table: its columns, their types, the row count, and 3 sample rows.

    Call this BEFORE writing SQL against a table you haven't seen. The sample rows are the
    key to correct queries - they show you the actual values in each column (e.g. that
    `region` holds 'Waikato', not 'WK'), which prevents guessing wrong filters or columns.

    Args:
        name: exact table name from list_tables().
    """
    valid = list_tables()
    if name not in valid:
        return f"Table '{name}' not found. Available tables: {', '.join(valid)}."

    cols, rows, err = db.run_query(f"DESCRIBE {name}")
    if err:
        return f"ERROR describing {name}: {err}"
    schema_lines = [f"  - {r[0]} ({r[1]})" for r in rows]

    _, count_rows, _ = db.run_query(f"SELECT COUNT(*) FROM {name}")
    row_count = count_rows[0][0] if count_rows else "?"

    s_cols, s_rows, s_err = db.run_query(f"SELECT * FROM {name} LIMIT 3")
    sample = db.rows_to_markdown(s_cols, s_rows) if not s_err else f"(sample error: {s_err})"

    return (
        f"Table: {name}  ({row_count:,} rows)\n"
        f"Columns:\n" + "\n".join(schema_lines) + "\n\n"
        f"Sample rows:\n" + sample
    )


def execute_sql(query: str) -> str:
    """Run ONE read-only SQL SELECT against the Kauri ERP and return the result.

    Use this to test a hypothesis once you understand the schema. Rules enforced:
      - SELECT (or WITH ... SELECT) only; INSERT/UPDATE/DDL are rejected.
      - a single statement only (no semicolon-chaining);
      - a 5-second timeout (rewrite slow queries to be more selective).
    Returns the rows as a markdown table, or a clear error message you can learn from.

    Args:
        query: a single SQL SELECT statement.
    """
    err = _check_read_only_select(query)
    if err:
        return f"REJECTED: {err}"
    cols, rows, run_err = db.run_query(query, timeout_s=5.0)
    if run_err:
        return f"SQL ERROR: {run_err}"
    return db.rows_to_markdown(cols, rows)


def finalize_answer(answer: str, confidence: str) -> dict:
    """Signal that the investigation is complete and submit the final answer.

    Call this ONLY when you can answer the user's question from SQL evidence you have
    already gathered. Calling it ends the run.

    Args:
        answer: the complete natural-language answer, citing the figures you found.
        confidence: one of 'high', 'medium', 'low' - your confidence the answer is correct
            and fully grounded in the query results.
    """
    return {"final_answer": answer, "confidence": confidence}


# --------------------------------------------------------------- LangGraph adapter

def get_langchain_tools():
    """Wrap the four functions as LangChain tools for the LangGraph agent (Night 4)."""
    from langchain_core.tools import tool

    return [tool(fn) for fn in (list_tables, describe_table, execute_sql, finalize_answer)]


ALL_TOOLS = [list_tables, describe_table, execute_sql, finalize_answer]
