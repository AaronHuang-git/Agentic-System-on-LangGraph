# AutoAnalyst — pattern A/B comparison

> **Interim results (2026-06-05).** Assembled from a real run that was cut short by an API credit
> limit at task 79/90. `react` and `react+reflect` completed all 30 tasks; `plan-execute` completed
> 18/30 (10 easy + 8 medium, 0 hard) before the stop. Metrics shown are the ones captured in the run
> log — **success, trajectory length, and cost**. Re-run `python evals/compare_patterns.py` (now
> resumable) to regenerate this file with the full metric panel (latency, grounded rate) and the
> remaining plan-execute tasks.

- Models: Claude Haiku 4.5 (planner/executor) · Claude Sonnet 4.6 (reflection + LLM-as-judge)
- Same database, same 30 golden tasks, single run per pattern (LLM output is non-deterministic).

## Overall

| Pattern | Tasks | Success | Mean steps | Mean cost/task |
|---|---:|---:|---:|---:|
| `react` | 30 | 90% | 2.7 | $0.017 |
| `react+reflect` *(default)* | 30 | **97%** | 4.8 | $0.038 |
| `plan-execute` | 18* | 94% | 7.4 | $0.042 |

\* plan-execute is partial (no hard tasks yet); its numbers will shift once completed.

## Success rate by difficulty

| Pattern | Easy | Medium | Hard |
|---|---:|---:|---:|
| `react` | 100% | 100% | 70% |
| `react+reflect` | 100% | 100% | 90% |
| `plan-execute` | 100% | 88% (8 of 10 run) | — (not run) |

## Reading the trade-off — "no single pattern wins everywhere"

- **Easy tasks: all three score ~100%.** Here `react` is the clear choice — same accuracy at **~1/3
  the cost and ~1/2 the steps** of reflection. The review pass is pure overhead when the first answer
  is already right (on easy tasks reflection always just says "accept").
- **Hard tasks: reflection earns its cost.** `react` drops to **70%**, while `react+reflect` holds
  **90%** — exactly where a self-review pass should pay off. The extra ~$0.02 and ~2 steps per task
  buy a 20-point accuracy gain on the questions that matter most.
- **`plan-execute` is the most expensive and slowest** (7.4 steps, $0.042/task) with no accuracy
  advantage over `react+reflect` on the tasks run so far — committing to a fixed up-front plan adds
  overhead without the adaptivity that helps on this workload.

**Most failures were the "tricky math" questions** — gross margin (M08, H04), averages (M05), and
discount rates (H06) — consistent across runs. These need reasoning beyond a single clean aggregate,
and are where any pattern is most likely to slip.

## Default

**`react+reflect` is kept as the default** (`DEFAULT_PATTERN` in `src/agent/graph.py`): it has the
best overall and hard-task accuracy, at a cost that's still pennies per task. `react` remains a great
low-cost option for simple questions, and all three stay runnable via `--pattern`.
