# Agentic System on LangGraph

**AutoAnalyst** — an autonomous "data investigator" agent that answers business questions against a
synthetic ERP database. Given a natural-language question, it explores the schema, writes and runs
SQL, validates the results, reflects on whether it actually answered the question, and returns a
final answer with the full SQL trace and a confidence note.

Built with **LangGraph** + **Claude** (Haiku planner, Sonnet reviewer) over an embedded **DuckDB**
warehouse. Three agent patterns are implemented and compared empirically; everything is evaluated on
30 golden tasks with reproducible, segmented metrics.

```bash
python -m autoanalyst -q "Who were the top 5 customers by revenue in 2025?"
```

---

## Problem

A single LLM call can't answer "what was last quarter's revenue trend by region" — the answer
depends on data the model doesn't have. You need a loop: look at the schema, write SQL, run it,
check the result, refine, and synthesise. That iterative, tool-using loop is what "agentic" means.

AutoAnalyst is a production-shaped take on **text-to-SQL with reasoning**: not a single tool call
dressed up as an agent, but a real multi-step investigator with safety rails, cost caps, self-review,
streaming, trace export, and an empirical evaluation of three different agent architectures.

## Architecture

Default pattern (`react+reflect`):

```mermaid
graph TD;
	__start__([__start__]):::first
	planner(planner)
	tool_executor(tool_executor)
	synthesiser(synthesiser)
	reflection(reflection)
	__end__([__end__]):::last
	__start__ --> planner;
	planner -.-> synthesiser;
	planner -.-> tool_executor;
	tool_executor --> planner;
	synthesiser -.-> reflection;
	synthesiser -.-> __end__;
	reflection -.-> planner;
	reflection -.-> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

- **planner** (Claude Haiku 4.5) — decides the next step: call a tool, or finish. Grounded by a
  schema overview injected into its system prompt.
- **tool_executor** — runs the requested SQL tool; records executed SQL; pauses for human approval
  on any abnormally long query (HITL interrupt).
- **synthesiser** — assembles the final answer + confidence from the evidence.
- **reflection** (Claude Sonnet 4.6) — reviews the draft against the SQL trace and either accepts,
  sends a critique back to the planner (replanning), or aborts. Bounded by a reflection cap.

**State** flows through the graph as a typed dict: `question`, `messages`, `sql_history`,
`iteration_count`, `total_cost_usd` (+ plan/step fields for plan-execute), each with an explicit
reducer (append vs sum vs overwrite). **Guardrails:** iteration cap, cost cap (checked *before* each
LLM call), 5-second query timeout, and a read-only DB connection.

## The data — "Kauri Manufacturing Co" (synthetic ERP)

A **fictional** mid-market NZ manufacturer; every value is fabricated with
[Faker](https://faker.readthedocs.io/) (no real data). [DuckDB](https://duckdb.org/) — embedded,
single-file, columnar — ships the whole ~12 MB database in the repo. Generation is fully seeded, so
the database is byte-identical on every build (which gives the eval stable ground truth).

| Table | Grain | Rows |
|---|---|---:|
| `customers` | one row per customer | 5,000 |
| `products` | one row per SKU | 1,000 |
| `orders` | one row per order header | 20,000 |
| `order_lines` | one row per order line | ~60,000 |
| `inventory_movements` | one row per stock movement | 30,000 |
| `production_runs` | one row per production run | 8,000 |
| `gl_journal` | one row per GL posting | 40,000 |

## The SQL tools (`src/tools/`)

The agent investigates through four small, composable tools — the LLM only knows each through its
docstring, so the docstrings are written for the model:

| Tool | Role | Rationale |
|---|---|---|
| `list_tables()` | discovery | what data exists |
| `describe_table(name)` | grounding | columns, types, row count, **3 sample rows** — the sample rows stop the model guessing column names/values, the biggest text-to-SQL reliability win |
| `execute_sql(query)` | action | one read-only `SELECT`, 5 s timeout, markdown result; rejects non-`SELECT`/multi-statement |
| `finalize_answer(answer, confidence)` | control | ends the investigation |

## Agent patterns (compared, not asserted)

Three patterns, all runnable via `--pattern`; only the control flow differs.

| Pattern | Shape | Strength | Weakness |
|---|---|---|---|
| `react` | planner ⇄ tools → answer | cheapest, fastest | nothing catches a confident mistake |
| `react+reflect` *(default)* | + Sonnet self-review & replanning | most reliable on hard tasks | extra cost/latency; overkill on easy tasks |
| `plan-execute` | plan up front, then execute steps | predictable, structured | can't adapt if the plan is wrong |

The point: **no single pattern wins everywhere** — you pick per task distribution. See
[`evals/results/comparison.md`](evals/results/comparison.md) for the head-to-head.

## Evaluation (`evals/`)

Most agent demos have no eval. This one does, and it segments by difficulty.

- **30 golden tasks** (`evals/golden_tasks.jsonl`), 10 easy / 10 medium / 10 hard. Each
  `expected_answer_key_facts` is **computed from the database** (`author_golden_tasks.py`), so the
  judge grades against real ground truth.
- **LLM-as-judge** (`run_eval.py`) — exact-match can't grade free text, so a judge LLM checks each
  key fact's presence (tolerating phrasing/rounding/units).
- **Metrics, per difficulty + overall:** task success rate, trajectory length, tool error rate,
  grounded rate (hallucination proxy), table coverage, cost, latency.

Results: [`evals/results/baseline.md`](evals/results/baseline.md) (single pattern) and
[`evals/results/comparison.md`](evals/results/comparison.md) (A/B across all three).

## How to reproduce

```bash
# 1. install
pip install -r requirements.txt
cp .env.example .env      # then put your ANTHROPIC_API_KEY in .env (and export it)

# 2. build the synthetic ERP (one-off; already committed, regenerate if you like)
python scripts/generate_kauri.py

# 3. ask a question
python -m autoanalyst -q "What was total revenue in 2025, excluding cancelled orders?"
python -m autoanalyst -q "..." --pattern plan-execute

# 4. run the eval (needs API key; ~$7-12 for the full A/B on Haiku + Sonnet)
python evals/author_golden_tasks.py     # (re)compute ground truth
python evals/run_eval.py                 # baseline (default pattern)
python evals/compare_patterns.py         # A/B across all three patterns

# offline mechanics check (no API key):
python evals/run_eval.py --dry-run
python tests/test_safety.py
```

### Streaming API

```bash
uvicorn src.api.app:app --reload
curl -N -X POST localhost:8000/investigate -H "Content-Type: application/json" \
     -d '{"question": "Which product category generated the most revenue in 2025?"}'
```

One Server-Sent Event per node as the agent runs, then a `final` event with the answer, cost, and
the path to a saved trajectory trace under `runs/`.

## Safety (defence in depth, tested)

1. **Statement allowlist** — `execute_sql` accepts only a single `SELECT`/`WITH`.
2. **Query timeout** — 5 s cooperative cancel on runaway queries.
3. **Read-only DB role** — the DuckDB connection physically cannot write; a mutating query that
   bypassed layer 1 is refused by the engine. `python tests/test_safety.py` proves all three.

## Limitations

- Synthetic data is drawn from uniform distributions, so "which is highest" answers across
  regions/categories are close calls (rankings of distinct entities like customers are well separated).
- The schema overview is re-injected each run (no prompt caching yet) — a cost optimisation for later.
- `plan-execute` commits to its plan; it won't recover if an early step invalidates the plan (by design).
- Eval is 30 tasks — enough to compare patterns, not a statistical guarantee.

## Repo layout

```
autoanalyst/        # CLI: python -m autoanalyst
src/tools/          # list_tables, describe_table, execute_sql, finalize_answer
src/agent/          # graph.py (3 patterns), prompts.py, trace.py
src/api/            # FastAPI streaming endpoint
data/kauri.duckdb   # synthetic ERP (committed)
evals/              # golden tasks, harness, A/B comparison, results
runs/               # exported trajectory traces (examples committed)
notebooks/          # 01-05 teaching + demo notebooks (the build narrative)
tests/test_safety.py
```

## Build log

| Night | Topic | Status |
|---|---|---|
| 1 | Tool calling from scratch (raw SDK) | ✅ |
| 2 | LangGraph hello-world | ✅ |
| 3 | Synthetic ERP + SQL tools | ✅ |
| 4 | First end-to-end AutoAnalyst | ✅ |
| 5 | Reflection, replanning, checkpoints | ✅ |
| 6 | Eval harness (30 golden tasks) | ✅ |
| 7 | Production polish (FastAPI streaming, trace export, safety) | ✅ |
| 8 | A/B comparison of 3 patterns + publish | ✅ |

## Stack

LangGraph · LangChain · Anthropic Claude (Haiku 4.5 + Sonnet 4.6) · DuckDB · FastAPI · Faker · Python 3.12
