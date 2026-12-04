# Phase 2 verification

```sh
python baseline.py --input-dir data --output-dir phase3_results/phase2_fresh --audit-sample
python -m pytest -q tests/test_baseline.py
```

All three committed Phase 2 CSVs match the fresh exports byte for byte.

The previously delivered Phase 2 CLI, README, and four tests were restored from the prior workspace. The repository initially contained only the input CSVs and committed Phase 2 result CSVs. The independent audit found no Phase 2 correctness issue on the base day.

| Audit check | Result |
| --- | --- |
| 120 unique orders, 4,007 items, 305 totes, five zones, three stores, one HUB01, six store vehicles, five hub vehicles, all windows 120 minutes | Pass |
| Exactly one row per original order, original order fields, unique assigned stops and trip linkage | Pass |
| Nearest-store assignment, vehicle home sites and return legs | Pass |
| Independent FIFO picking-ready times, load readiness, and 15-minute loading | Pass |
| Rounded drive times, early waiting, 10-minute handoffs, and inclusive window deadline | Pass |
| Tote capacity, site and shift limits, dispatch grid, no overlap, and eligible reloads | Pass |
| Recomputed status counts, zero late deliveries, and 114 orders required at 95% | Pass |
| Return-inclusive miles and every Phase 2 cost and summary metric | Pass |
| One repeated Phase 2 run with byte-identical outputs | Pass |

| Metric | Recomputed value |
| --- | ---: |
| On time | 94 (78.33%) |
| Late | 0 |
| Unserved | 26 |
| Required on time | 114 |
| In-house trips | 40 |
| Estimated road miles | 264.345188 |
| driver wages | $1,219.83 |
| picker wages | $2,043.55 |
| store fixed cost | $104.00 |
| vehicle mileage cost | $144.13 |
| total cost | $3,511.50 |
| cost per delivered order | $37.36 |

The audit recalculates assignments, picking, timing, and costs from the source inputs and exported stop sequences. The reported service rate falls short of the business target.
