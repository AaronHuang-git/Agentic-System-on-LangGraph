"""AutoAnalyst eval harness.

Runs every golden task through the agent, records the trajectory, and scores the final answer with
an LLM-as-judge that checks whether each computed key fact is present. Reports the agent metrics
that actually matter, segmented by difficulty.

Usage:
    python evals/run_eval.py                      # full run (needs ANTHROPIC_API_KEY)
    python evals/run_eval.py --limit 5            # first 5 tasks only (cheap sanity check)
    python evals/run_eval.py --dry-run            # no API: validate the pipeline with stub models
    python evals/run_eval.py --name baseline      # output name -> evals/results/baseline.{json,md}

Metrics (per difficulty + overall):
    - task success rate   (all key facts present AND not aborted)   <- headline
    - trajectory length   (planner turns; tool calls)
    - tool error rate     (tool results that failed / total tool calls)
    - cost per task        (agent $ + judge $)
    - grounded rate        (answer reports real figures, not a refusal)  <- hallucination proxy
    - table coverage       (expected tables actually queried)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

TASKS_PATH = os.path.join(os.path.dirname(__file__), "golden_tasks.jsonl")
RESULTS_DIR = os.path.join(os.path.dirname(__file__), "results")
SONNET_IN, SONNET_OUT = 3.0 / 1_000_000, 15.0 / 1_000_000
JUDGE_MODEL = "claude-sonnet-4-6"
_ERR_PREFIXES = ("SQL ERROR", "REJECTED", "ERROR")


class Judgement(BaseModel):
    facts_present: list[bool] = Field(description="One boolean per expected key fact, IN ORDER: "
                                                  "true if that fact is present/supported in the answer.")
    grounded: bool = Field(description="True if the answer reports concrete figures/entities rather "
                                       "than refusing or hand-waving.")
    reasoning: str = Field(description="One sentence explaining the judgement.")


JUDGE_SYSTEM = """\
You grade an AI data analyst's answer to a business question. You receive the question, the answer, \
and a list of EXPECTED KEY FACTS a correct answer must contain. For each key fact decide if it is \
present and supported in the answer. Allow paraphrase, rounding within ~2%, and unit scaling (e.g. \
"about NZ$2.0 billion" matches "2,025,174,508"; "5,000" matches "5000"). Return facts_present as a \
list of booleans in the SAME ORDER as the key facts."""


# ----------------------------------------------------------------- judging
def make_real_judge(model: str):
    from langchain_anthropic import ChatAnthropic
    judge = ChatAnthropic(model=model, max_tokens=1024).with_structured_output(Judgement, include_raw=True)

    def judge_fn(task, answer):
        facts = task["expected_answer_key_facts"]
        enumerated = "\n".join(f"{i + 1}. {f}" for i, f in enumerate(facts))
        msgs = [SystemMessage(content=JUDGE_SYSTEM),
                HumanMessage(content=f"QUESTION:\n{task['question']}\n\nANSWER:\n{answer}\n\n"
                                     f"EXPECTED KEY FACTS ({len(facts)}):\n{enumerated}")]
        raw = judge.invoke(msgs)
        j: Judgement = raw["parsed"]
        usage = getattr(raw["raw"], "usage_metadata", None) or {}
        cost = usage.get("input_tokens", 0) * SONNET_IN + usage.get("output_tokens", 0) * SONNET_OUT
        present = (j.facts_present + [False] * len(facts))[:len(facts)]  # normalise length
        return present, j.grounded, j.reasoning, cost

    return judge_fn


def stub_judge(task, answer):
    """Offline judge: a fact 'counts' if its first distinctive token appears in the answer."""
    present = []
    for f in task["expected_answer_key_facts"]:
        key = next((w for w in f.replace(",", "").split() if any(ch.isdigit() for ch in w)
                    or w[:1].isupper()), f[:6])
        present.append(key.lower() in answer.lower())
    grounded = bool(answer) and "could not" not in answer.lower()
    return present, grounded, "stub judge", 0.0


# ----------------------------------------------------------------- running
def make_real_runner(pattern="react+reflect"):
    from langgraph.checkpoint.memory import MemorySaver
    from src.agent.graph import RUN_CONFIG, build_graph, initial_state
    graph = build_graph(pattern=pattern, checkpointer=MemorySaver())

    def run(task):
        cfg = {"configurable": {"thread_id": f"eval-{pattern}-{task['id']}"}, **RUN_CONFIG}
        return graph.invoke(initial_state(task["question"]), config=cfg)

    return run


def stub_runner(task):
    """Offline agent: echoes the key facts for even-indexed tasks, 'fails' the rest - so the report
    shows a realistic mix of pass/fail to validate the aggregation/formatting."""
    idx = int(task["id"][1:])
    if idx % 3 != 0:
        answer = " ".join(task["expected_answer_key_facts"])
    else:
        answer = "I could not determine the answer from the available data."
    return {"final_answer": answer, "confidence": "medium", "sql_history": ["SELECT 1"],
            "iteration_count": 3, "total_cost_usd": 0.0, "aborted": False,
            "messages": [ToolMessage(content="| ok |", tool_call_id="x")]}


def metrics_from_state(state, task):
    msgs = state.get("messages", [])
    tool_msgs = [m for m in msgs if isinstance(m, ToolMessage)]
    tool_errors = sum(1 for m in tool_msgs if str(m.content).strip().startswith(_ERR_PREFIXES))
    sql_blob = " ".join(state.get("sql_history", [])).lower()
    expected = task["expected_table_touched"]
    hit = [t for t in expected if t.lower() in sql_blob]
    return {
        "iteration_count": state.get("iteration_count", 0),
        "tool_calls": len(tool_msgs),
        "tool_errors": tool_errors,
        "sql_count": len(state.get("sql_history", [])),
        "agent_cost": state.get("total_cost_usd", 0.0),
        "aborted": bool(state.get("aborted")),
        "tables_hit": hit,
        "table_coverage": (len(hit) / len(expected)) if expected else 1.0,
    }


_FATAL = ("credit balance", "authentication_error", "invalid x-api-key", "permission_error")


def _error_record(task, exc):
    return {"id": task["id"], "difficulty": task["difficulty"], "question": task["question"],
            "answer": "", "facts_present": [], "success": False, "grounded": False,
            "judge_reasoning": f"run error: {exc}", "judge_cost": 0.0, "latency_s": 0.0,
            "iteration_count": 0, "tool_calls": 0, "tool_errors": 0, "sql_count": 0,
            "agent_cost": 0.0, "aborted": True, "tables_hit": [], "table_coverage": 0.0,
            "total_cost": 0.0, "error": str(exc)[:200]}


def run_eval(tasks, runner, judge_fn, cache_path=None):
    """Run every task. Resilient: a single failure can't kill the run, and successful records are
    cached to `cache_path` (jsonl) so re-running resumes instead of re-paying for completed tasks.
    Stops early (and saves) on a persistent error such as exhausted API credits."""
    import json as _json
    import time
    done = {}
    if cache_path and os.path.exists(cache_path):
        for line in open(cache_path, encoding="utf-8"):
            if line.strip():
                r = _json.loads(line)
                done[r["id"]] = r
    cache_f = open(cache_path, "a", encoding="utf-8") if cache_path else None

    records = []
    for i, task in enumerate(tasks, 1):
        if task["id"] in done:                       # resume: reuse a cached success
            records.append(done[task["id"]])
            print(f"  [{i:>2}/{len(tasks)}] .. {task['id']} ({task['difficulty']:<6}) cached")
            continue
        try:
            t0 = time.time()
            state = runner(task)
            latency_s = round(time.time() - t0, 2)
            answer = state.get("final_answer", "")
            m = metrics_from_state(state, task)
            present, grounded, reason, judge_cost = judge_fn(task, answer)
            success = (not m["aborted"]) and len(present) > 0 and all(present)
            rec = {**{"id": task["id"], "difficulty": task["difficulty"], "question": task["question"],
                      "answer": answer, "facts_present": present, "success": success,
                      "grounded": grounded, "judge_reasoning": reason, "judge_cost": judge_cost,
                      "latency_s": latency_s},
                   **m, "total_cost": m["agent_cost"] + judge_cost}
            records.append(rec)
            if cache_f:                              # only cache real completions (errors retry later)
                cache_f.write(_json.dumps(rec, ensure_ascii=False) + "\n"); cache_f.flush()
            print(f"  [{i:>2}/{len(tasks)}] {'OK ' if success else 'XX '}{task['id']} "
                  f"({task['difficulty']:<6}) facts={sum(present)}/{len(present)} "
                  f"steps={m['iteration_count']} cost=${rec['total_cost']:.4f}")
        except Exception as e:                        # noqa: BLE001
            records.append(_error_record(task, e))
            print(f"  [{i:>2}/{len(tasks)}] ER {task['id']} ({task['difficulty']:<6}) {str(e)[:80]}")
            if any(k in str(e).lower() for k in _FATAL):
                print(f"  !! stopping this pattern early (persistent error). Progress is cached.")
                break
    if cache_f:
        cache_f.close()
    return records


# ----------------------------------------------------------------- reporting
def _rate(items, pred):
    items = list(items)
    return (sum(1 for x in items if pred(x)) / len(items)) if items else 0.0


def _mean(items, key):
    items = list(items)
    return (sum(x[key] for x in items) / len(items)) if items else 0.0


def build_report(records, *, name, pattern, dry_run):
    diffs = ["easy", "medium", "hard"]
    lines = [f"# AutoAnalyst eval results - `{name}`", ""]
    if dry_run:
        lines += ["> **DRY RUN (mechanics check):** produced with stub models, NOT real LLM calls. "
                  "Re-run `python evals/run_eval.py` with an API key to populate real metrics.", ""]
    lines += [f"- Pattern: `{pattern}`", f"- Tasks: {len(records)}",
              f"- Generated: {dt.datetime.now():%Y-%m-%d %H:%M}", "",
              "## Success rate by difficulty", "",
              "| Difficulty | Tasks | Success | Mean steps | Mean tool calls | Grounded | Table coverage | Mean cost |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for d in diffs:
        sub = [r for r in records if r["difficulty"] == d]
        if not sub:
            continue
        lines.append(
            f"| {d} | {len(sub)} | {_rate(sub, lambda r: r['success']):.0%} | "
            f"{_mean(sub, 'iteration_count'):.1f} | {_mean(sub, 'tool_calls'):.1f} | "
            f"{_rate(sub, lambda r: r['grounded']):.0%} | {_mean(sub, 'table_coverage'):.0%} | "
            f"${_mean(sub, 'total_cost'):.4f} |")
    total_calls = sum(r["tool_calls"] for r in records)
    total_errors = sum(r["tool_errors"] for r in records)
    lines += [
        f"| **all** | {len(records)} | {_rate(records, lambda r: r['success']):.0%} | "
        f"{_mean(records, 'iteration_count'):.1f} | {_mean(records, 'tool_calls'):.1f} | "
        f"{_rate(records, lambda r: r['grounded']):.0%} | {_mean(records, 'table_coverage'):.0%} | "
        f"${_mean(records, 'total_cost'):.4f} |", "",
        "## Overall", "",
        f"- **Task success rate:** {_rate(records, lambda r: r['success']):.0%}",
        f"- **Tool error rate:** {(total_errors / total_calls if total_calls else 0):.1%} "
        f"({total_errors}/{total_calls} tool calls)",
        f"- **Mean trajectory length:** {_mean(records, 'iteration_count'):.1f} planner turns",
        f"- **Grounded (hallucination proxy):** {_rate(records, lambda r: r['grounded']):.0%} grounded",
        f"- **Total spend:** ${sum(r['total_cost'] for r in records):.4f}", "",
        "## Failures", "",
    ]
    fails = [r for r in records if not r["success"]]
    if not fails:
        lines.append("None - all tasks passed.")
    else:
        for r in fails:
            lines.append(f"- `{r['id']}` ({r['difficulty']}): facts "
                         f"{sum(r['facts_present'])}/{len(r['facts_present'])}. {r['question']}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pattern", default="react+reflect")
    ap.add_argument("--name", default="baseline")
    ap.add_argument("--judge-model", default=JUDGE_MODEL)
    args = ap.parse_args()

    tasks = [json.loads(line) for line in open(TASKS_PATH, encoding="utf-8")]
    if args.limit:
        tasks = tasks[:args.limit]

    print(f"Running {len(tasks)} tasks | pattern={args.pattern} | dry_run={args.dry_run}")
    if args.dry_run:
        runner, judge_fn = stub_runner, stub_judge
    else:
        assert os.environ.get("ANTHROPIC_API_KEY"), "Set ANTHROPIC_API_KEY (or use --dry-run)."
        runner, judge_fn = make_real_runner(args.pattern), make_real_judge(args.judge_model)

    records = run_eval(tasks, runner, judge_fn)

    os.makedirs(RESULTS_DIR, exist_ok=True)
    json_path = os.path.join(RESULTS_DIR, f"{args.name}.json")
    md_path = os.path.join(RESULTS_DIR, f"{args.name}.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"pattern": args.pattern, "dry_run": args.dry_run, "records": records}, f, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(build_report(records, name=args.name, pattern=args.pattern, dry_run=args.dry_run))
    print(f"\nWrote {json_path}\nWrote {md_path}")


if __name__ == "__main__":
    main()
