# St. Louis store-fleet baseline

Phase 2 models a single delivery day using the attached orders and the six
store vehicles. The base run uses `BASE_120_CLUSTERED_W120` from
`scenarios.csv`. Its 95% target is measured across all 120 orders, so at least
114 must finish on time.

## Run from the project root

Use Python 3.10 or newer. Install dependencies, then run the baseline.

```sh
python -m pip install -r requirements.txt
python baseline.py --input-dir data --output-dir results --audit-sample
python -m pytest -q
```

The input directory must contain `orders.csv`, `sites.csv`, `fleet.csv`, and
`scenarios.csv`. The CLI reports required files at their expected paths if
they are missing. `data/` includes the five original CSVs, including
`courier_rates.csv` for later overflow planning. The agreed S55 pickup
blackout is 16:00 inclusive through 19:00 exclusive.

`--audit-sample` checks the uploaded sample against the Phase 1 counts and
reports discrepancies by field. For another valid input set, omit the flag.
The target comes from the row selected by `--scenario-id` and the required
count is rounded up from the actual order count. Orders and windows always
come from `orders.csv`.

## Operating assumptions

- All clock values are local minutes after midnight. Each order stays with
  its nearest store by Haversine distance, with site ID breaking ties.
- Each store uses independent pickers for its full operating hours. Sort the
  queue by placement minute and order ID. Assign each order to the earliest
  available picker, using picker index to break ties. Round each pick duration
  up to whole minutes. The FIFO queue stops for the day when its first
  remaining order cannot finish by closing. Ready times may equal the load
  start minute.
- Dispatch checks share a 15-minute grid anchored at midnight. An idle
  vehicle can start loading at the first check at or after its return, within
  its shift and the site's hours. Loading takes 15 minutes. Vehicle ID
  determines check order. Orders are considered by earliest window end and
  order ID, appended when the resulting trip is feasible, and reserved once
  scheduled.
- Each trip starts and returns at its vehicle's store. Apply a 1.25 road
  multiplier to Haversine miles and estimate travel at 25 mph, rounding each
  leg up to whole minutes. Wait until the window opens when early, then allow
  10 minutes for handoff. A finish at the window end is on time.
- Scheduled driver wages cover full store-vehicle shifts. The sample has no
  separate picker shift schedule, so scheduled picker wages cover the full
  staffed store hours. Both wages include idle time. Charge store fixed costs
  once per store and mileage costs per vehicle on all legs, including
  returns. Calculations use unrounded amounts before CSV formatting.

## Results

- `results/order_results.csv` contains one row per order, in source order.
  Unserved orders have blank trip and delivery events. Picking-ready time is
  blank when picking did not finish.
- `results/trip_results.csv` contains one row per trip. `stop_ids` lists the
  orders in visit order, separated by a pipe. The site column identifies both
  the origin and the return site.
- `results/baseline_summary.csv` contains the service and cost totals. Late
  orders are zero because dispatch requires on-time completion. Cost per
  delivered order is blank for zero deliveries. An empty order file leaves
  the on-time percentage blank and sets the target result to
  `not_applicable`.

Exception reasons describe the recorded dispatch and picking schedule:

| Reason | Evidence |
| --- | --- |
| `not_picked_within_store_hours` | The FIFO picking schedule produced no ready time. |
| `no_vehicle_assigned_to_store` | The assigned store had no vehicle. |
| `exceeds_store_vehicle_tote_capacity` | The order exceeded every assigned vehicle's tote capacity. |
| `greedy_batch_omission` | At some check an idle vehicle could take the order alone, but the greedy sequence omitted it. |
| `vehicles_busy_at_feasible_checks` | Some check allowed a solo trip on paper, but the eligible vehicles were busy at every such check. |
| `picked_too_late_for_window` | Loading and a direct handoff from the recorded ready time would already finish after the deadline. |
| `no_feasible_single_order_dispatch_check` | No grid check could accommodate a solo trip under the modeled shift, return, and window constraints. |

Solo-trip checks diagnose misses under the recorded ready times and modeled
rules. They do not establish what a different picking or routing plan could
serve.

The supplied day reconciles to 120 orders, 4,007 items, 305 totes, five
zones, four sites, and 11 vehicles. All 120 windows are 120 minutes. The
modeled store fleet delivers 94 orders on time (78.33%), leaving 26 unserved
and falling 20 orders short of the target. The 40 trips cover 264.35 estimated
road miles at a total modeled cost of $3,511.50, or $37.36 per delivered order.

## Phase 3 plan comparison

From the repository root, install dependencies and run the checks and base case.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python phase3.py --input-dir data --output-dir phase3_results --solve-seconds 60
```

The five checked-in CSVs supply the base-day inputs. The CLI reruns Phase 2,
checks a repeated run for byte equality, compares with the committed results
in `results/`, and independently reconstructs the baseline from the order and
trip exports. The fresh copies stay in `phase3_results/phase2_fresh/`. The
Phase 3 comparison proceeds when that audit passes.

The store-only plan retains the nearest-store assignment and starts with the
verified Phase 2 schedule as a fallback. The hub-only plan assigns all orders
to HUB01 and recomputes its FIFO picking queue. The store-plus-courier plan
holds the store-only picking and trip schedules fixed and considers only its
unserved orders for courier delivery.

### Search and costing

For each site and eligible 15-minute load start, the planner caches road
legs and builds feasible stop sequences by appending orders. It keeps all
feasible singleton departures. For longer sequences, it alternates candidates
ranked by return time and by mileage, preserving up to `--beam-width`
(default 80) partial routes per order-count depth. It drops dominated
sequences with the same order set and final stop before ranking. It searches
up to `--max-stops` (default 8), and always includes the Phase 2 incumbent
trips for the store plan. Trip candidates are tied to a physical vehicle.
CP-SAT selects fixed time intervals with at most one trip per occupied
vehicle/grid slot and per order. Every overlap contains the later load start,
so the grid-slot constraint catches all overlaps. A vehicle can load on an eligible check
at or after its prior return.

The objective maximizes on-time orders first, then minimizes mileage cost
among solutions with the same count. Mileage costs are rounded to
millionths of a dollar for CP-SAT. The exports and the independent audit use
unrounded costs. Shift wages, staffed picking wages and fixed costs are
charged once for each plan's scheduled resources, including idle time.
The hub plan uses only hub resources and its daily fixed cost. Overflow
adds fees only for actual courier orders.

Courier pickup options use the earliest feasible local minute for each
eligible order and rate block. This suffices because capacity and fees
apply to the whole destination-zone block. Ready time and opening time
are inclusive, as is the delivery deadline. Closing time and block end
are exclusive for pickup. Capacities are shared across pickup stores in
the same destination zone and block. For S55, 16:00 is excluded and 19:00
is eligible when a rate block and the delivery window allow it. Couriers
already en route may finish during the blackout. CP-SAT maximizes additional
on-time orders and then minimizes fees.

The time limit is per solve and excludes candidate generation and the audit.
The solver uses one worker, a fixed `--seed` (default 64155), and stable model
ordering. A wall-clock cutoff can affect which feasible solution finishes
before the limit. `OPTIMAL_CANDIDATES` proves the objective only over the
generated trip set, `FEASIBLE_CANDIDATES` reports the incumbent at cutoff,
and a `FALLBACK` status identifies a retained fallback. The courier solver
searches all eligible order/block pairs for the fixed store trips.
The run validates the chosen trips and courier pickups independently of CP-SAT.

### Phase 3 outputs

- `phase3_results/phase2_verification.md` records the reproduction, observed
  baseline metrics, and audit checks.
- `phase3_results/plan_comparison.csv` reports the verified baseline and
  three service-first plans, with the 95% threshold evaluated separately
  for each. The gap column counts additional on-time orders needed.
- `phase3_results/order_results.csv` has 120 rows per Phase 3 plan. Mode and
  relevant trip or courier fields identify how each order was delivered.
  An unserved explanation describes candidate or pickup eligibility under
  the evaluated plan and search.
- `phase3_results/trip_results.csv` lists in-house trips by plan and physical
  vehicle. Stop IDs are in visit order. Times are local minutes after
  midnight. The trip site identifies both origin and return.
