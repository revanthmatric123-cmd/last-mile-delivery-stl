# St. Louis store-fleet baseline

https://last-mile-delivery-stl.streamlit.app/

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

## Phase 4 scenario and sensitivity comparison

From the repository root:

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python phase4.py --input-dir data --output-dir phase4_results --solve-seconds 25 --base-solve-seconds 60 --workers 2
```

The runner reads all scenarios from the checked-in `data/scenarios.csv`. It
uses the original `orders.csv` rows and the same 60-second per-solve limit as
Phase 3 for the base day. The synthetic scenarios each use the same
25-second limit per solve. The candidate search uses the Phase 3 defaults
of an 80-route beam and up to eight stops. CP-SAT uses one worker per solve
and the scenario seed. The outer runner processes two scenarios concurrently.
The solve limit excludes demand generation, candidate generation and plan
validation. The exported runtime includes the work for that plan, measured
as elapsed time. The base and synthetic budgets are distinct, and a
wall-clock cutoff can change the incumbent on another machine.

### Controlled demand generation

- Within a seed, sort the base orders by ID, then draw a seeded permutation.
  A 60-order sample uses its prefix, a 120-order sample uses the whole pool,
  and a 240-order sample uses two independently permuted passes. The second
  pass appends a cycle suffix to each ID and retains the template's item
  and tote counts, placement minute, and zone. Thus doubling volume
  replicates the base intraday profile and loads, including coincident
  orders. The base day itself comes directly from `orders.csv`.
- Use the template's window start and set the end to start plus the requested
  width. The generator moves the start earlier only when needed to fit
  within the 00:00–24:00 local day. It rejects a window that would start
  before placement. No checked-in scenario needed a day-boundary adjustment.
  Customer windows can extend beyond site operating hours.
- The clustered cases retain template coordinates. Dispersed cases scale
  latitude and longitude offsets from each source zone centroid by 1.65
  and clip each axis to the original zone's observed coordinate bounds.
  The zone labels and courier coverage are inherited from the template.
  The run manifest reports mean straight-line miles to the original zone
  centroid to quantify the change. Matched cases retain all non-geographic
  order attributes.
- The fee-shock scenario reuses the dispersed 240-order, 120-minute-window
  input and both in-house plans. It applies a 1.20 multiplier only to
  courier fees and resolves eligible overflow assignments. The source
  rate file and its block capacities and transit times are preserved.
  Reused in-house rows record zero new runtime and identify the source run.

The Phase 2 and Phase 3 commands remain available. Phase 4 uses the same
service, timing, eligibility and cost code, including the nearest-store
baseline as a store incumbent. All reported plans are independently audited.
The required on-time count is 57, 114, or 228 at the supplied order counts.
For each scenario, the findings compare the service-first plans by total
cost among those meeting the target. When no plan qualifies, the findings
show the closest observed result. Targets missed by a time-limited run are
observations under the model and search settings.

### Phase 4 outputs

- `phase4_results/scenario_run_manifest.csv` identifies input parameters,
  SHA-256 fingerprints of canonical order records, geographic dispersion,
  and fee-pair reuse.
- `phase4_results/scenario_comparison.csv` has one row per scenario and plan,
  with audited service and cost metrics, elapsed time, solve limit, status
  and fallback. An unvalidated run has an explicit status and error.
- `phase4_results/scenario_order_results.csv` and
  `phase4_results/scenario_trip_results.csv` carry the scenario and plan
  IDs with the detailed records for validated runs.
- `phase4_results/phase4_findings.md` includes the reproduced base benchmark,
  matched contrasts, overflow gains and costs, and recorded miss reasons.

## Phase 4B operational sensitivity

From the repository root:

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python phase4b.py --input-dir data --phase4-dir phase4_results --output-dir phase4b_results --recovery-seconds 30
```

The command regenerates the Phase 4 order fingerprints, reconciles saved
base and clustered high-volume order and trip records with their summary
and verifies the Phase 2 historical benchmark. It runs independently of an
app and uses a separate output directory.

Experiment A checks unused courier slots, then courier reallocation, then
a bounded local replan. It stops at the first validated schedule of at least
114 on-time orders that retains all 113 originally on-time orders. The
local scope comprises the missed orders' stores from the dispatch check at
or before two hours ahead of the earliest missed ready time. Trips loaded
earlier and couriers picked up earlier stay fixed, as do trips and courier
assignments at unaffected stores. The model considers original local trips,
Phase 3 route candidates (beam 80, up to eight stops), and eligible pickups
for moving orders. It minimizes mileage cost plus courier fees at the
required service floor. Solver proofs cover this bounded search only.

Experiment B adds one picker to the store with the most unfinished orders
in the saved clustered benchmark, charging its hourly wage over full staffed
site hours. The paired run recomputes picking, solves store-only at the
saved 25-second budget, then applies Phase 3 courier overflow to those
same trips. All other resources, demand, and operating and costing rules
carry over. Wall-clock solver limits can affect which incumbent is returned.

- `phase4b_results/phase4b_comparison.csv` records the benchmarks,
  attempted interventions, service, costs, and validation and solver status.
- `phase4b_results/base_day_miss_audit.csv` documents the seven misses,
  eligible pickup intervals and residual capacity, and in-house feasibility
  checks against saved routes. The audit checks solo departures and insertion
  into saved stop sequences without rescheduling other trips.
- `phase4b_results/picking_intervention_order_deltas.csv` pairs each order
  before and after by plan, with picking-ready times, delivery mode and
  outcome flags.
- `phase4b_results/phase4b_findings.md` summarizes recovery, route changes,
  and the incremental picker costs and service effects. A successful recovery
  also exports independently validated `base_day_recovery_orders.csv` and
  `base_day_recovery_trips.csv`.

## Phase 5 Streamlit dashboard

From the repository root, preferably in a fresh virtual environment:

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python -m streamlit run app.py
```

Open the local URL Streamlit prints. The entry point is `app.py`.
`dashboard_data.py` adapts saved exports, validates uploads and invokes the
Phase 3 planner with the independent schedule audit. `dashboard_views.py`
handles comparisons, filters, maps and downloads.

### Explore the St. Louis Demo

The base-day view opens from saved Phase 4 and 4B results. It has no solver
startup step. Choose one of the ten Phase 4 scenarios and use the tabs for
plan comparison, Phase 4B interventions, route and order details, or CSV
downloads for that scenario. The route view can filter by plan, site,
vehicle, trip and delivery status, and search by order, zone or exception.
Select a single trip to show numbered stops. Dashed route lines show
estimated schematic paths, including return to site. The optional Street basemap requires
network access. The order table and CSVs remain available separately.

### Run My Own Data

Use **Replace orders.csv only** to run new orders against the St. Louis
sites, fleet and courier rates. **Upload complete operating dataset**
requires all four files. Configure the target and per-solve limit, review
validation, select a hub when more than one is available, then click
**Run Optimization**. Changing uploads, target, hub or solve limit marks
the previous results stale. Upload validation uses a private temporary
directory that is removed immediately. Uploaded inputs and calculated
results are never written to the repository or put in the shared demo
cache. Results stay in the current browser session.

| File | Required headers |
| --- | --- |
| `orders.csv` | `order_id,zone_id,latitude,longitude,order_minute,window_start_minute,window_end_minute,item_count,tote_count` |
| `sites.csv` | `site_id,site_type,latitude,longitude,open_minute,close_minute,picks_per_worker_hour,pickers_on_shift,picker_wage_per_hour,incremental_fixed_cost_per_day` |
| `fleet.csv` | `vehicle_id,site_id,shift_start_minute,shift_end_minute,capacity_totes,driver_wage_per_hour,vehicle_cost_per_mile` |
| `courier_rates.csv` | `zone_id,block_start_minute,block_end_minute,fee_per_order,max_orders_per_block,pickup_to_delivery_minutes` |

Use unique order, site and vehicle IDs. Exclude pipe characters from order
IDs because trip exports use them as stop separators. Use `store` and
`hub` as site types, decimal degrees for coordinates, and whole local
minutes from midnight. Place orders by window start and set each end
after its start. Vehicles reference an uploaded site. Courier blocks are
half-open and must not overlap within a zone. A header-only rate file
disables couriers. Zones or time blocks without rates are unavailable for
courier pickup, and the S55 16:00–19:00 pickup gap still applies.

The planner uses the Phase 3 service-first objective, nearest-store and
selected-hub assignments, fixed in-house trips for overflow, and shared
zone/block courier capacity. Modeled costs include scheduled labor, site
fixed costs, road mileage and eligible courier fees. Each CP-SAT solve
has the configured time budget. Generating route candidates and auditing
results add runtime. A feasible status means the displayed schedule passed
validation within the bounded search.
