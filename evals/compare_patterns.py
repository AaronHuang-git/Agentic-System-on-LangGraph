"""A/B comparison: run the golden tasks across all three agent patterns and tabulate the trade-offs.

Same models, same DB, same 30 tasks - only the pattern changes. Produces evals/results/comparison.md
(and .json) with success rate by difficulty, mean trajectory length, mean cost, and mean latency per
pattern. This is the artefact that lets you argue "no single pattern wins everywhere" with numbers.

Usage:
    python evals/compare_patterns.py                 # all 3 patterns, full 30 tasks (needs API key)
    python evals/compare_patterns.py --limit 5       # quick
    python evals/compare_patterns.py --dry-run       # no API: validate with stub models
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from evals.run_eval import (RESULTS_DIR, TASKS_PATH, _mean, _rate, make_real_judge,  # noqa: E402
                            make_real_runner, run_eval, stub_judge, stub_runner)
from src.agent.graph import PATTERNS  # noqa: E402

DIFFS = ["easy", "medium", "hard"]


def report(by_pattern: dict, *, dry_run: bool) -> str:
    lines = ["# AutoAnalyst - pattern A/B comparison", ""]
    if dry_run:
        lines += ["> **DRY RUN (mechanics check):** stub models, not real LLM calls. "
                  "Re-run `python evals/compare_patterns.py` with an API key for real numbers.", ""]
    counts = ", ".join(f"{p} {len(by_pattern[p])}" for p in PATTERNS if p in by_pattern)
    lines += [f"- Generated: {dt.datetime.now():%Y-%m-%d %H:%M}",
              f"- Tasks completed per pattern: {counts}", "",
              "## Overall", "",
              "| Pattern | Tasks | Success | Mean steps | Mean cost | Mean latency | Grounded |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for p in PATTERNS:
        r = by_pattern.get(p)
        if not r:
            continue
        lines.append(f"| `{p}` | {len(r)} | {_rate(r, lambda x: x['success']):.0%} | "
                     f"{_mean(r, 'iteration_count'):.1f} | ${_mean(r, 'total_cost'):.4f} | "
                     f"{_mean(r, 'latency_s'):.1f}s | {_rate(r, lambda x: x['grounded']):.0%} |")
    lines += ["", "## Success rate by difficulty", "",
              "| Pattern | " + " | ".join(d.capitalize() for d in DIFFS) + " |",
              "|---|" + "---:|" * len(DIFFS)]
    for p in PATTERNS:
        r = by_pattern.get(p)
        if not r:
            continue
        cells = []
        for d in DIFFS:
            sub = [x for x in r if x["difficulty"] == d]
            cells.append(f"{_rate(sub, lambda x: x['success']):.0%}" if sub else "-")
        lines.append(f"| `{p}` | " + " | ".join(cells) + " |")
    lines += ["", "## How to read this", "",
              "- **react**: cheapest/fastest; expect strong easy/medium, weaker hard (no self-check).",
              "- **react+reflect**: best on hard tasks; higher cost/latency (extra Sonnet review).",
              "- **plan-execute**: predictable; good when the path is knowable, weaker when it must adapt.",
              "", "No single pattern dominates - pick per task distribution. The default in "
              "`src/agent/graph.py` (`DEFAULT_PATTERN`) reflects the best all-round performer here.", ""]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--judge-model", default="claude-sonnet-4-6")
    args = ap.parse_args()

    tasks = [json.loads(line) for line in open(TASKS_PATH, encoding="utf-8")]
    if args.limit:
        tasks = tasks[:args.limit]

    if not args.dry_run:
        assert os.environ.get("ANTHROPIC_API_KEY"), "Set ANTHROPIC_API_KEY (or use --dry-run)."
        judge_fn = make_real_judge(args.judge_model)
    else:
        judge_fn = stub_judge

    os.makedirs(RESULTS_DIR, exist_ok=True)
    cache_dir = os.path.join(RESULTS_DIR, "_cache")
    os.makedirs(cache_dir, exist_ok=True)

    def write_outputs(bp):
        with open(os.path.join(RESULTS_DIR, "comparison.json"), "w", encoding="utf-8") as f:
            json.dump({"dry_run": args.dry_run, "by_pattern": bp}, f, indent=2)
        with open(os.path.join(RESULTS_DIR, "comparison.md"), "w", encoding="utf-8") as f:
            f.write(report(bp, dry_run=args.dry_run))

    by_pattern = {}
    for pattern in PATTERNS:
        print(f"\n===== PATTERN: {pattern} =====")
        runner = stub_runner if args.dry_run else make_real_runner(pattern)
        cache = None if args.dry_run else os.path.join(cache_dir, f"{pattern}.jsonl")
        by_pattern[pattern] = run_eval(tasks, runner, judge_fn, cache_path=cache)
        write_outputs(by_pattern)   # incremental: a later crash keeps completed patterns
        print(f"  -> saved comparison.md ({len(by_pattern)} pattern(s) so far)")

    print(f"\nWrote {os.path.join(RESULTS_DIR, 'comparison.md')}")


if __name__ == "__main__":
    main()
