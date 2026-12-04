# Phase 4 scenario findings

These are service-first results under the modeled demand, timing, and resource assumptions. Each comparison uses the same orders across its three plans. The required count rounds the scenario target up to the next whole order. A cutoff can leave room for a better feasible plan.

## Base-day verification

Phase 2 benchmark: 94/120 on time, 26 unserved, 40 trips, 264.35 estimated miles, $3,511.50. The original 120 orders contain 4,007 items and 305 totes.
The fresh base matched the saved Phase 3 metrics and available order and trip exports.

## Lowest-cost evaluated plan meeting target, or closest observed plan

| Scenario | Plan | On time | Gap | Total cost | Overflow gain vs. store | Overflow cost vs. store |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| BASE_120_CLUSTERED_W120 | Store + courier | 113/120 | 1 | $3,635.33 | +15 | $+184.05 |
| LOW_60_CLUSTERED_W120 | Hub | 57/60 | 0 | $2,734.23 | +2 | $+25.60 |
| HIGH_240_CLUSTERED_W120 | Store + courier | 124/240 | 104 | $3,685.17 | +24 | $+263.65 |
| TIGHT_120_CLUSTERED_W60 | Store + courier | 97/120 | 17 | $3,627.30 | +14 | $+173.35 |
| WIDE_120_CLUSTERED_W180 | Store + courier | 119/120 | 0 | $3,754.84 | +23 | $+253.45 |
| BASE_120_DISPERSED_W120 | Store + courier | 113/120 | 1 | $3,692.68 | +20 | $+225.95 |
| LOW_60_DISPERSED_W180 | Store + courier | 60/60 | 0 | $3,517.48 | +4 | $+47.65 |
| HIGH_240_DISPERSED_W60 | Store + courier | 51/240 | 177 | $3,560.85 | +16 | $+175.20 |
| HIGH_240_DISPERSED_W120 | Store + courier | 124/240 | 104 | $3,698.85 | +25 | $+273.55 |
| SHIFT_240_DISPERSED_W120_COURIER_FEE_UP20PCT | Store + courier | 124/240 | 104 | $3,753.56 | +25 | $+328.26 |

## Matched comparisons

- **Volume, clustered and 120-minute windows.** Store 58/60 (96.7%) → 98/120 (81.7%), cost $3,442.75 → $3,451.28. Hub 57/60 (95.0%) → 93/120 (77.5%), cost $2,734.23 → $2,791.82. Store + courier 60/60 (100.0%) → 113/120 (94.2%), cost $3,468.35 → $3,635.33.
- **Volume, clustered and 120-minute windows.** Store 98/120 (81.7%) → 100/240 (41.7%), cost $3,451.28 → $3,421.52. Hub 93/120 (77.5%) → 66/240 (27.5%), cost $2,791.82 → $2,689.08. Store + courier 113/120 (94.2%) → 124/240 (51.7%), cost $3,635.33 → $3,685.17.
- **Narrower windows at 120 clustered orders.** Store 98/120 (81.7%) → 83/120 (69.2%), cost $3,451.28 → $3,453.95. Hub 93/120 (77.5%) → 79/120 (65.8%), cost $2,791.82 → $2,772.91. Store + courier 113/120 (94.2%) → 97/120 (80.8%), cost $3,635.33 → $3,627.30.
- **Wider windows at 120 clustered orders.** Store 98/120 (81.7%) → 96/120 (80.0%), cost $3,451.28 → $3,501.39. Hub 93/120 (77.5%) → 85/120 (70.8%), cost $2,791.82 → $2,794.46. Store + courier 113/120 (94.2%) → 119/120 (99.2%), cost $3,635.33 → $3,754.84.
- **Narrower windows at 240 dispersed orders.** Store 99/240 (41.2%) → 35/240 (14.6%), cost $3,425.30 → $3,385.65. Hub 67/240 (27.9%) → 29/240 (12.1%), cost $2,697.63 → $2,660.05. Store + courier 124/240 (51.7%) → 51/240 (21.2%), cost $3,698.85 → $3,560.85.
- **Dispersed geography at 120 orders.** Store 98/120 (81.7%) → 93/120 (77.5%), cost $3,451.28 → $3,466.73. Hub 93/120 (77.5%) → 93/120 (77.5%), cost $2,791.82 → $2,812.46. Store + courier 113/120 (94.2%) → 113/120 (94.2%), cost $3,635.33 → $3,692.68. mean distance from source zone centroid 0.430 → 0.556 miles.
- **Dispersed geography at 240 orders.** Store 100/240 (41.7%) → 99/240 (41.2%), cost $3,421.52 → $3,425.30. Hub 66/240 (27.5%) → 67/240 (27.9%), cost $2,689.08 → $2,697.63. Store + courier 124/240 (51.7%) → 124/240 (51.7%), cost $3,685.17 → $3,698.85. mean distance from source zone centroid 0.430 → 0.556 miles.

## Courier fee shock

The pair shares the order fingerprint and all in-house routes. Store-only and hub-only records and costs are identical. Courier assignments are identical, and overflow service went from 124 to 124 on time. Courier fees rose from $273.55 to $328.26 and total spend changed by $54.71.

## Recorded misses

Unserved reasons reflect the recorded picking schedule, generated candidates and courier eligibility. Candidate omissions can reflect search limits or competing trips. An eligible courier option omitted from a proved maximum-cardinality assignment indicates competition for the eligible blocks.

| Scenario | Plan | Recorded unserved reasons |
| --- | --- | --- |
| LOW_60_CLUSTERED_W120 | Store | feasible trip candidate not selected (2) |
| LOW_60_CLUSTERED_W120 | Hub | feasible trip candidate not selected (3) |
| LOW_60_CLUSTERED_W120 | Store + courier | None |
| HIGH_240_CLUSTERED_W120 | Store | not picked within site hours (70), no feasible trip candidate generated (49), feasible trip candidate not selected (21) |
| HIGH_240_CLUSTERED_W120 | Hub | not picked within site hours (82), no feasible trip candidate generated (74), feasible trip candidate not selected (18) |
| HIGH_240_CLUSTERED_W120 | Store + courier | not picked within site hours (70), no eligible courier pickup (46) |
| BASE_120_CLUSTERED_W120 | Store | feasible trip candidate not selected (14), no feasible trip candidate generated (8) |
| BASE_120_CLUSTERED_W120 | Hub | feasible trip candidate not selected (22), no feasible trip candidate generated (5) |
| BASE_120_CLUSTERED_W120 | Store + courier | no eligible courier pickup (7) |
| TIGHT_120_CLUSTERED_W60 | Store | no feasible trip candidate generated (21), feasible trip candidate not selected (16) |
| TIGHT_120_CLUSTERED_W60 | Hub | no feasible trip candidate generated (28), feasible trip candidate not selected (13) |
| TIGHT_120_CLUSTERED_W60 | Store + courier | no eligible courier pickup (23) |
| WIDE_120_CLUSTERED_W180 | Store | feasible trip candidate not selected (17), no feasible trip candidate generated (7) |
| WIDE_120_CLUSTERED_W180 | Hub | feasible trip candidate not selected (34), no feasible trip candidate generated (1) |
| WIDE_120_CLUSTERED_W180 | Store + courier | eligible courier not selected (1) |
| BASE_120_DISPERSED_W120 | Store | feasible trip candidate not selected (19), no feasible trip candidate generated (8) |
| BASE_120_DISPERSED_W120 | Hub | feasible trip candidate not selected (22), no feasible trip candidate generated (5) |
| BASE_120_DISPERSED_W120 | Store + courier | no eligible courier pickup (7) |
| HIGH_240_DISPERSED_W60 | Store | no feasible trip candidate generated (121), not picked within site hours (70), feasible trip candidate not selected (14) |
| HIGH_240_DISPERSED_W60 | Hub | no feasible trip candidate generated (108), not picked within site hours (82), feasible trip candidate not selected (21) |
| HIGH_240_DISPERSED_W60 | Store + courier | no eligible courier pickup (119), not picked within site hours (70) |
| LOW_60_DISPERSED_W180 | Store | feasible trip candidate not selected (4) |
| LOW_60_DISPERSED_W180 | Hub | feasible trip candidate not selected (4) |
| LOW_60_DISPERSED_W180 | Store + courier | None |
| HIGH_240_DISPERSED_W120 | Store | not picked within site hours (70), no feasible trip candidate generated (49), feasible trip candidate not selected (22) |
| HIGH_240_DISPERSED_W120 | Hub | not picked within site hours (82), no feasible trip candidate generated (74), feasible trip candidate not selected (17) |
| HIGH_240_DISPERSED_W120 | Store + courier | not picked within site hours (70), no eligible courier pickup (46) |
| SHIFT_240_DISPERSED_W120_COURIER_FEE_UP20PCT | Store | not picked within site hours (70), no feasible trip candidate generated (49), feasible trip candidate not selected (22) |
| SHIFT_240_DISPERSED_W120_COURIER_FEE_UP20PCT | Hub | not picked within site hours (82), no feasible trip candidate generated (74), feasible trip candidate not selected (17) |
| SHIFT_240_DISPERSED_W120_COURIER_FEE_UP20PCT | Store + courier | not picked within site hours (70), no eligible courier pickup (46) |
