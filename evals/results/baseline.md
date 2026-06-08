# AutoAnalyst eval results - `baseline`

- Pattern: `react+reflect`
- Tasks: 30
- Generated: 2026-06-05 09:50

## Success rate by difficulty

| Difficulty | Tasks | Success | Mean steps | Mean tool calls | Grounded | Table coverage | Mean cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| easy | 10 | 100% | 3.5 | 3.3 | 100% | 100% | $0.0278 |
| medium | 10 | 80% | 4.2 | 4.9 | 80% | 100% | $0.0342 |
| hard | 10 | 90% | 5.6 | 6.2 | 100% | 100% | $0.0456 |
| **all** | 30 | 90% | 4.4 | 4.8 | 93% | 100% | $0.0359 |

## Overall

- **Task success rate:** 90%
- **Tool error rate:** 0.0% (0/144 tool calls)
- **Mean trajectory length:** 4.4 planner turns
- **Grounded (hallucination proxy):** 93% grounded
- **Total spend:** $1.0765

## Failures

- `M05` (medium): facts 0/1. What was the average order value (total line amount divided by number of orders) in 2025, excluding cancelled orders?
- `M08` (medium): facts 0/1. What was the total gross margin (revenue minus quantity times unit cost) in 2025, excluding cancelled orders?
- `H04` (hard): facts 0/1. Who were the top 5 customers by total gross margin in 2025 (excluding cancelled orders)?
