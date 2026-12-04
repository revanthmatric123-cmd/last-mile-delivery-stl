# Phase 4B operational sensitivity

## Verified references

The saved Phase 4 order and trip records reconcile to their input fingerprints, service counts and costs. The base store-only plan delivers 98/120. Overflow adds 15 on-time orders for $184.05 and delivers 113/120 at $3,635.33. Phase 2 independently reproduces 94/120.

The clustered 240-order overflow benchmark delivers 124/240 at $3,685.17. Its 116 misses split into 70 orders without a picking-ready time and 46 picked orders without an on-time courier option. Those categories are disjoint.

## A. Base-day recovery

| Attempt | Result | What was allowed to change |
| --- | --- | --- |
| A1_fixed_assignments | NO_ELIGIBLE_UNUSED_SLOT | Original trips and courier assignments locked. |
| A2_reallocate_couriers | NO_ELIGIBLE_PICKUP | In-house trips locked. Previously served couriers retained. |
| A3_local_replan | FEASIBLE | TGS01 from minute 870. 2,446 timed trip candidates and 37 eligible courier options. Beam 80, maximum 8 stops and 30 seconds per solve. |

The first successful intervention tested delivers **114/120** for **$3,647.22**. The incremental cost is **$11.89** against the unrounded benchmark. All 113 originally on-time orders remain on time. The solver status applies only to the enumerated routes and allowed changes.

Recovered order evidence

- STL071 via in_house, completion minute 1110, window 1030–1150.

- Removed TGS-V1 load 960, stops STL065 → STL050.
- Removed TGS-V2 load 960, stops STL057 → STL053 → STL059.
- Removed TGS-V2 load 1050, stops STL075.
- Removed TGS-V2 load 1080, stops STL076 → STL068 → STL082.
- Removed TGS-V2 load 1140, stops STL092 → STL084 → STL088 → STL096 → STL085.
- Added TGS-V1 load 960, stops STL050 → STL065, return 998.
- Added TGS-V2 load 960, stops STL059 → STL053 → STL057, return 1050.
- Added TGS-V2 load 1050, stops STL068 → STL075 → STL071 → STL074, return 1133.
- Added TGS-V2 load 1140, stops STL082 → STL084 → STL088 → STL096 → STL085, return 1211.
- Courier STL074 changed from pickup 1140, delivery 1180, fee $12.55 to none.
- Courier STL076 changed from none to pickup 1140, delivery 1171, fee $10.05.
- Courier STL092 changed from none to pickup 1140, delivery 1171, fee $10.05.

## B. One extra picker

TGS01 had the most unfinished orders in the clustered benchmark (TGS01 36, CWE01 22, CLAY01 12). One picker for all staffed hours adds **$245.70** to scheduled labor.

| Plan | On time before → after | Gap after | Unfinished picking before → after | Trips before → after | Road miles before → after | Courier orders before → after | Courier fees before → after | Total cost before → after | Cost per net gain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| store_only | 100 (41.67%) → 111 (46.25%) | 117 | 70 → 56 | 37 → 40 | 100.24 → 101.45 | 0 → 0 | $0.00 → $0.00 | $3,421.52 → $3,668.35 | $22.44 |
| store_courier | 124 (51.67%) → 144 (60.00%) | 84 | 70 → 56 | 37 → 40 | 100.24 → 101.45 | 24 → 33 | $263.65 → $362.25 | $3,685.17 → $4,030.60 | $17.27 |

- store_only had 14 newly ready orders, of which 0 were on time. Across all orders, 17 gained and 6 lost on-time service. The newly ready misses recorded no feasible trip candidate generated (12), feasible trip candidate not selected (2). Solver status went from FEASIBLE_CANDIDATES to FEASIBLE_CANDIDATES with a 25-second budget per solve.
- store_courier had 14 newly ready orders, of which 2 were on time. Across all orders, 20 gained and 0 lost on-time service. The newly ready misses recorded no eligible courier pickup (12). Solver status went from FEASIBLE_CANDIDATES / OPTIMAL_COURIER to FEASIBLE_CANDIDATES / OPTIMAL_COURIER with a 25-second budget per solve.

Service gains and misses describe the validated schedules found within those limits.
