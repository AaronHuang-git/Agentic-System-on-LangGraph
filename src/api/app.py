"""FastAPI streaming endpoint for AutoAnalyst.

POST /investigate {question}  ->  Server-Sent Events: one event per node as the agent runs
(planner / tool_executor / synthesiser / reflection), then a final event with the answer and the
path to the saved trajectory trace. Streaming means the caller sees progress live instead of
waiting for the whole run.

Run:  uvicorn src.api.app:app --reload
Try:  curl -N -X POST localhost:8000/investigate -H "Content-Type: application/json" \\
           -d '{"question": "What was total revenue in 2025?"}'
"""
from __future__ import annotations

import json
import os

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.agent.graph import RUN_CONFIG, initial_state
from src.agent.trace import export_trajectory


class InvestigateRequest(BaseModel):
    question: str
    task_id: str | None = None


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


def _node_summary(node: str, upd: dict) -> dict:
    if node == "planner":
        actions, thought = [], ""
        for m in upd.get("messages", []):
            for c in getattr(m, "tool_calls", None) or []:
                actions.append(c["name"])
            content = getattr(m, "content", "")
            if isinstance(content, str) and content.strip():
                thought = content.strip()[:200]
        if upd.get("aborted"):
            return {"aborted": True, "reason": upd.get("abort_reason", "")}
        return {"actions": actions, "thought": thought}
    if node == "tool_executor":
        return {"observations": [str(m.content)[:160] for m in upd.get("messages", [])]}
    if node == "synthesiser":
        return {"draft": (upd.get("final_answer", "") or "")[:200]}
    if node == "reflection":
        return {"verdict": upd.get("reflection_verdict", ""),
                "critique": (upd.get("reflection_critique", "") or "")[:200]}
    return {}


def build_app(graph=None) -> FastAPI:
    """Build the FastAPI app. Inject ``graph`` for tests; otherwise a real graph is built lazily."""
    app = FastAPI(title="AutoAnalyst", summary="ERP data investigator agent")
    _graph_holder: dict = {"graph": graph}

    def get_graph():
        if _graph_holder["graph"] is None:
            from langgraph.checkpoint.memory import MemorySaver
            from src.agent.graph import build_graph
            _graph_holder["graph"] = build_graph(checkpointer=MemorySaver())
        return _graph_holder["graph"]

    @app.get("/")
    def health():
        return {"status": "ok", "service": "AutoAnalyst"}

    @app.post("/investigate")
    def investigate(req: InvestigateRequest):
        graph = get_graph()

        def stream():
            tid = req.task_id or "api"
            cfg = {"configurable": {"thread_id": tid}, **RUN_CONFIG}
            yield _sse({"type": "start", "question": req.question})

            messages = list(initial_state(req.question)["messages"])
            acc = {"question": req.question, "final_answer": "", "confidence": "",
                   "sql_history": [], "iteration_count": 0, "total_cost_usd": 0.0,
                   "aborted": False, "abort_reason": "", "reflection_verdict": ""}

            for event in graph.stream(initial_state(req.question), config=cfg, stream_mode="updates"):
                for node, upd in event.items():
                    messages.extend(upd.get("messages", []))
                    acc["total_cost_usd"] += upd.get("total_cost_usd", 0.0)
                    acc["sql_history"] += upd.get("sql_history", [])
                    for k in ("iteration_count", "final_answer", "confidence", "aborted",
                              "abort_reason", "reflection_verdict"):
                        if k in upd and upd[k] not in (None, ""):
                            acc[k] = upd[k]
                    yield _sse({"type": "node", "node": node, **_node_summary(node, upd)})

            acc["messages"] = messages
            trace_path = export_trajectory(acc, tid)
            yield _sse({"type": "final", "final_answer": acc["final_answer"],
                        "confidence": acc["confidence"], "cost_usd": round(acc["total_cost_usd"], 4),
                        "iterations": acc["iteration_count"], "sql_count": len(acc["sql_history"]),
                        "aborted": acc["aborted"], "trace_file": os.path.relpath(trace_path)})

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app


app = build_app()
