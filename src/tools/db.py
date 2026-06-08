"""Database access helpers for the AutoAnalyst SQL tools.

One job: hand out **read-only** DuckDB connections to the Kauri ERP and render query
results as markdown tables. Keeping this separate from the tool definitions means the
safety posture (read-only, timeout) lives in one auditable place.
"""
from __future__ import annotations

import os
import threading

import duckdb

# data/kauri.duckdb resolved relative to the repo root (this file is src/tools/db.py).
DEFAULT_DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "kauri.duckdb")
)


def connect(db_path: str | None = None, *, read_only: bool = True) -> duckdb.DuckDBPyConnection:
    """Open a connection to the Kauri ERP.

    Defaults to **read-only** - this is the DB-layer safety guarantee the agent's tools
    rely on. A read-only connection physically cannot run INSERT/UPDATE/DDL, so even if a
    prompt-injected query slips past the tool-code checks, DuckDB rejects it.
    """
    path = db_path or DEFAULT_DB_PATH
    if read_only and not os.path.exists(path):
        raise FileNotFoundError(
            f"Kauri DB not found at {path}. Run scripts/generate_kauri.py first."
        )
    return duckdb.connect(path, read_only=read_only)


def _fmt_cell(value) -> str:
    if value is None:
        return "NULL"
    return str(value).replace("|", "\\|").replace("\n", " ")


def rows_to_markdown(columns: list[str], rows: list[tuple], max_rows: int = 50) -> str:
    """Render a result set as a GitHub-flavoured markdown table (what the LLM reads)."""
    if not columns:
        return "(query returned no columns)"
    header = "| " + " | ".join(str(c) for c in columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    if not rows:
        return header + "\n" + sep + "\n_(0 rows)_"
    shown = rows[:max_rows]
    body = "\n".join("| " + " | ".join(_fmt_cell(v) for v in r) + " |" for r in shown)
    md = header + "\n" + sep + "\n" + body
    if len(rows) > max_rows:
        md += f"\n\n_...{len(rows) - max_rows} more rows omitted (showing first {max_rows})._"
    return md


def run_query(query: str, *, db_path: str | None = None, timeout_s: float = 5.0):
    """Execute a query on a fresh read-only connection with a hard timeout.

    Returns (columns, rows, error). On timeout we call ``interrupt()`` on the connection
    so a runaway query can't hang the agent run. Exactly one of (rows, error) is meaningful.
    """
    con = connect(db_path, read_only=True)
    result: dict = {}

    def target():
        try:
            cur = con.execute(query)
            result["columns"] = [d[0] for d in cur.description] if cur.description else []
            result["rows"] = cur.fetchall()
        except Exception as exc:  # noqa: BLE001 - surface any DB error to the agent as text
            result["error"] = exc

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(timeout_s)

    if worker.is_alive():
        con.interrupt()          # cancel the in-flight query
        worker.join(2.0)
        con.close()
        return None, None, TimeoutError(f"Query exceeded {timeout_s:g}s and was cancelled.")

    con.close()
    if "error" in result:
        return None, None, result["error"]
    return result["columns"], result["rows"], None
