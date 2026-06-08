"""AutoAnalyst command-line interface.

    python -m autoanalyst --question "What was total revenue in 2025?"
    python -m autoanalyst --question "..." --pattern plan-execute
    python -m autoanalyst --question "..." --pattern react --no-trace

Streams the trajectory to the terminal, prints the final answer, and (unless --no-trace) saves a
JSONL trace under runs/.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.agent.graph import DEFAULT_PATTERN, PATTERNS, RUN_CONFIG, build_graph, initial_state
from src.agent.trace import export_trajectory


def _short(obj, n=160):
    s = str(obj).replace("\n", " ")
    return s if len(s) <= n else s[:n] + " ..."


def main():
    ap = argparse.ArgumentParser(prog="autoanalyst", description="ERP data investigator agent.")
    ap.add_argument("--question", "-q", required=True, help="the business question to investigate")
    ap.add_argument("--pattern", "-p", default=DEFAULT_PATTERN, choices=PATTERNS)
    ap.add_argument("--task-id", default="cli")
    ap.add_argument("--no-trace", action="store_true", help="don't write a trace file")
    ap.add_argument("--quiet", action="store_true", help="only print the final answer")
    args = ap.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ERROR: set ANTHROPIC_API_KEY in your environment (or a .env you've sourced).")

    from langgraph.checkpoint.memory import MemorySaver
    graph = build_graph(pattern=args.pattern, checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": args.task_id}, **RUN_CONFIG}

    if not args.quiet:
        print(f"pattern={args.pattern}\nQ: {args.question}\n" + "=" * 70)

    messages = list(initial_state(args.question)["messages"])
    acc = {"question": args.question, "final_answer": "", "confidence": "", "sql_history": [],
           "iteration_count": 0, "total_cost_usd": 0.0, "aborted": False, "abort_reason": "",
           "reflection_verdict": ""}

    for event in graph.stream(initial_state(args.question), config=cfg, stream_mode="updates"):
        for node, upd in event.items():
            messages.extend(upd.get("messages", []))
            acc["total_cost_usd"] += upd.get("total_cost_usd", 0.0)
            acc["sql_history"] += upd.get("sql_history", [])
            for k in ("iteration_count", "final_answer", "confidence", "aborted",
                      "abort_reason", "reflection_verdict"):
                if k in upd and upd[k] not in (None, ""):
                    acc[k] = upd[k]
            if args.quiet:
                continue
            if node in ("planner", "execute", "plan"):
                for m in upd.get("messages", []):
                    for c in getattr(m, "tool_calls", None) or []:
                        print(f"  [act ] {c['name']}({_short(c['args'], 100)})")
                    txt = getattr(m, "content", "")
                    if isinstance(txt, str) and txt.strip():
                        print(f"  [think] {_short(txt, 200)}")
            elif node == "tool_executor":
                for m in upd.get("messages", []):
                    print(f"  [obs ] {_short(m.content, 160)}")
            elif node == "reflection":
                print(f"  [reflect] {upd.get('reflection_verdict', '')}: "
                      f"{_short(upd.get('reflection_critique', ''), 120)}")

    acc["messages"] = messages
    if not args.quiet:
        print("=" * 70)
        print(f"iterations={acc['iteration_count']}  cost=${acc['total_cost_usd']:.4f}  "
              f"sql={len(acc['sql_history'])}  aborted={acc['aborted']}")
        print(f"CONFIDENCE: {acc['confidence']}")
    print(f"\n{acc['final_answer']}")

    if not args.no_trace:
        path = export_trajectory(acc, args.task_id)
        if not args.quiet:
            print(f"\ntrace saved -> {os.path.relpath(path)}")


if __name__ == "__main__":
    main()
