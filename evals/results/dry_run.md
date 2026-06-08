# AutoAnalyst eval results - `dry_run`

> **DRY RUN (mechanics check):** produced with stub models, NOT real LLM calls. Re-run `python evals/run_eval.py` with an API key to populate real metrics.

- Pattern: `react+reflect`
- Tasks: 30
- Generated: 2026-06-03 12:02

## Success rate by difficulty

| Difficulty | Tasks | Success | Mean steps | Mean tool calls | Grounded | Table coverage | Mean cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| easy | 10 | 70% | 3.0 | 1.0 | 70% | 0% | $0.0000 |
| medium | 10 | 60% | 3.0 | 1.0 | 70% | 0% | $0.0000 |
| hard | 10 | 90% | 3.0 | 1.0 | 70% | 0% | $0.0000 |
| **all** | 30 | 73% | 3.0 | 1.0 | 70% | 0% | $0.0000 |

## Overall

- **Task success rate:** 73%
- **Tool error rate:** 0.0% (0/30 tool calls)
- **Mean trajectory length:** 3.0 planner turns
- **Grounded (hallucination proxy):** 70% grounded
- **Total spend:** $0.0000

## Failures

- `E03` (easy): facts 0/1. How many orders have a status of 'cancelled'?
- `E07` (easy): facts 0/1. How many orders were placed in 2025?
- `E08` (easy): facts 0/1. How many production runs have status 'complete'?
- `M03` (medium): facts 0/1. What was the total revenue from the 'online' channel in 2025 (excluding cancelled orders)?
- `M06` (medium): facts 0/1. How many orders had status 'invoiced' in 2025?
- `M09` (medium): facts 0/1. What was the total 2025 revenue from customers in the 'Wholesale' segment (excluding cancelled orders)?
- `M10` (medium): facts 0/1. How many orders were placed through the 'distributor' channel (all time)?
- `H03` (hard): facts 0/1. How many products have a total issued inventory quantity that exceeds their total received quantity?
