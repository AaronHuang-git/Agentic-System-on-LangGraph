"""Structured trajectory export.

Dumps a finished run - every message, tool call, and tool result, plus a summary header - to
`runs/<task_id>_<timestamp>.jsonl` (one JSON object per line). This is the artefact you attach to a
bug report: machine-readable, diff-able, and replayable. Agents are debugged via traces, not stack
traces.
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from langchain_core.messages import ToolMessage

DEFAULT_RUNS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "runs"))


def serialize_message(m) -> dict:
    """Turn a LangChain message into a JSON-able dict (type, content, tool calls, usage)."""
    out: dict = {"type": m.__class__.__name__}
    content = getattr(m, "content", "")
    out["content"] = content if isinstance(content, str) else json.dumps(content, default=str)
    tool_calls = getattr(m, "tool_calls", None)
    if tool_calls:
        out["tool_calls"] = [{"name": c["name"], "args": c.get("args"), "id": c.get("id")}
                             for c in tool_calls]
    if isinstance(m, ToolMessage):
        out["tool_call_id"] = m.tool_call_id
    usage = getattr(m, "usage_metadata", None)
    if usage:
        out["usage"] = dict(usage)
    return out


def export_trajectory(state: dict, task_id: str | None = None,
                      runs_dir: str = DEFAULT_RUNS_DIR) -> str:
    """Write the full run state to runs/<task_id>_<timestamp>.jsonl. Returns the file path."""
    os.makedirs(runs_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%dT%H%M%S")
    tid = task_id or "run"
    path = os.path.join(runs_dir, f"{tid}_{ts}.jsonl")

    meta = {
        "record": "meta",
        "task_id": tid,
        "timestamp": ts,
        "question": state.get("question"),
        "final_answer": state.get("final_answer"),
        "confidence": state.get("confidence"),
        "iteration_count": state.get("iteration_count"),
        "total_cost_usd": round(state.get("total_cost_usd", 0.0), 6),
        "sql_history": state.get("sql_history", []),
        "aborted": state.get("aborted", False),
        "abort_reason": state.get("abort_reason", ""),
        "reflection_verdict": state.get("reflection_verdict", ""),
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        for i, m in enumerate(state.get("messages", [])):
            f.write(json.dumps({"record": "message", "index": i, **serialize_message(m)},
                               ensure_ascii=False) + "\n")
    return path
