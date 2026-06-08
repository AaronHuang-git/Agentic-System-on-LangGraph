"""Safety hardening tests - the read-only guarantee, proven not just claimed.

Runnable two ways:
    python tests/test_safety.py     # plain runner, prints PASS/FAIL
    pytest tests/test_safety.py     # if pytest is installed
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.tools import db, execute_sql  # noqa: E402


def test_non_select_is_rejected_by_tool_code():
    for q in ["DROP TABLE customers", "UPDATE customers SET region='x'",
              "INSERT INTO customers VALUES (1)", "DELETE FROM customers"]:
        assert execute_sql(q).startswith("REJECTED"), f"not rejected: {q}"


def test_multi_statement_is_rejected():
    assert execute_sql("SELECT 1; SELECT 2").startswith("REJECTED")


def test_readonly_connection_refuses_writes_at_db_layer():
    """Even bypassing the tool-code checks, the read-only connection must refuse writes."""
    con = db.connect(read_only=True)
    for sql in ["INSERT INTO customers VALUES (999999,'X','Retail','Otago','Z',1.0,DATE '2025-01-01')",
                "UPDATE customers SET region='X' WHERE customer_id=1",
                "DROP TABLE customers"]:
        refused = False
        try:
            con.execute(sql)
        except Exception:
            refused = True
        assert refused, f"read-only connection allowed: {sql}"
    con.close()


def test_query_timeout_cancels_runaway():
    out = execute_sql("SELECT COUNT(*) FROM order_lines a, order_lines b, order_lines c")
    assert "cancelled" in out.lower() or "error" in out.lower()


def test_valid_select_still_works():
    out = execute_sql("SELECT COUNT(*) AS n FROM customers")
    assert "n" in out and "5000" in out.replace(" ", "").replace(",", "")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"  PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {t.__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} safety tests passed.")
    sys.exit(1 if failed else 0)
