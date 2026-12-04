# St. Louis Last-Mile Delivery Planner

[**Open the live Streamlit app**](https://last-mile-delivery-stl.streamlit.app/)

A delivery planner for comparing store fleets, a central hub, and courier overflow under the same demand and operating constraints. The app shows which orders each plan delivers on time, what the day costs to operate, and where service falls short.

## The problem

A retailer promises delivery windows, but each order must be picked, loaded, driven to the customer, and handed off before its deadline. Pickers and vehicles work scheduled hours, vehicles have tote limits, and couriers accept pickups only in eligible time blocks with available capacity. A plan that looks inexpensive can still leave customers unserved. Adding capacity at one stage may leave a bottleneck elsewhere.

This project asks three questions:

1. Which delivery policies achieve the service target, and what does each cost?
2. How do those policies behave when volume, delivery windows, geography, or courier prices change?
3. Can a targeted route or staffing change recover deliveries that the original plan missed?

The base case uses **120 orders, 4,007 items, 305 totes, five delivery zones, three stores, one hub, and 11 vehicles**. Every order has a 120-minute delivery window. The **95% on-time target requires 114 deliveries**.

## What we found

The base-day comparison and the later recovery use the same original orders. Each cost is the modeled operating cost for that plan.

| Base-day plan | On time | Orders short of 95% | Modeled cost |
| --- | ---: | ---: | ---: |
| Rule-based store fleet | 94/120 (78.33%) | 20 | $3,511.50 |
| Optimized store fleet | 98/120 (81.67%) | 16 | $3,451.28 |
| Hub fleet | 93/120 (77.50%) | 21 | $2,791.82 |
| Optimized store fleet + courier overflow | 113/120 (94.17%) | 1 | $3,635.33 |
| Store fleet + courier overflow after local replan | **114/120 (95.00%)** | **0** | **$3,647.22** |

- **Routing alone helped.** Store optimization served four more orders on time and reduced modeled cost by $60.23 relative to the rule-based baseline.
- **Overflow nearly closed the gap.** Keeping the optimized store routes fixed, couriers added 15 on-time orders for $184.05.
- **A local replan reached 95%.** Neither unused courier slots nor courier reassignment could recover one of the remaining orders. Replanning at TGS01 recovered `STL071`, which was handed off at 18:30, and preserved all 113 previously on-time deliveries. The added modeled cost was $11.89.
- **The same resources struggled at higher volume.** At 240 clustered orders, store fleet plus courier overflow reached 124/240. One extra picker at TGS01 raised that to **144/240**, still 84 orders short of the 228-order target.

## How the project progressed

### Phase 1 · Define the data and operating rules

Established the input files, service metric, cost model, and sample reconciliation checks. Orders contain placement times, promised windows, locations, and item and tote counts. The operating inputs define store and hub hours, picking resources, vehicle shifts and capacities, and courier rates by destination zone and pickup block. The baseline audit checks the supplied sample against those reference counts.

### Phase 2 · Build a rule-based store baseline

Assigned orders to the nearest store and simulated picking and dispatch. At each eligible dispatch check, an idle vehicle builds a trip by trying ready orders in deadline order. It accepts a stop when the trip still fits vehicle capacity, delivery windows, and return limits. The baseline delivered **94/120** on time across **40 trips** and **264.35 estimated road miles**. Its order and trip records provide a benchmark for the optimizer. [Baseline summary](results/baseline_summary.csv) · [Independent verification](phase3_results/phase2_verification.md)

### Phase 3 · Compare three optimized delivery policies

| Policy | How it works |
| --- | --- |
| Optimized store fleet | Preserve nearest-store assignment and optimize routes for the store vehicles. |
| Hub fleet | Send all orders to the selected hub and recompute picking and routes using hub resources. The St. Louis demo uses `HUB01`. |
| Store fleet + courier overflow | Keep the optimized store trips fixed, then assign eligible remaining orders to couriers. |

The planner generates feasible timed trips and uses **Google OR-Tools CP-SAT** to select trips without overlapping vehicle use or duplicating orders. It prioritizes the most on-time deliveries found, then lower modeled cost at that service count. Courier allocation follows the same service-first approach using pickup block capacity and fees. An independent audit checks the selected schedules against the inputs. [Plan comparison](phase3_results/plan_comparison.csv)

### Phase 4 · Stress-test the policies across 10 scenarios

Ran all three policies for each scenario, producing **30 validated comparisons**. Scenarios vary order volume from 60 to 240, clustered or dispersed geography, and delivery windows from 60 to 180 minutes. Seeded samples preserve order attributes across matched cases where possible. The manifest records input fingerprints, parameters, and paired-input reuse.

- At **60 clustered orders with 120-minute windows**, the hub was the lowest-cost evaluated plan that met the target, delivering **57/60** on time for **$2,734.23**.
- For **120 clustered orders**, widening the window to 180 minutes raised the best observed result to **119/120**. Tightening it to 60 minutes reduced the result to **97/120**.
- For **240 dispersed orders**, shortening the window from 120 to 60 minutes reduced the best observed result from **124/240 to 51/240**.
- In the paired **20% courier fee increase**, orders, routes, courier assignments, and service were identical. Courier fees rose from **$273.55 to $328.26**, adding **$54.71**.

[Scenario findings](phase4_results/phase4_findings.md) · [Run manifest](phase4_results/scenario_run_manifest.csv) · [Scenario comparison](phase4_results/scenario_comparison.csv)

### Phase 4B · Test targeted operational changes

**Recover one base-day order.** Audited the seven original misses, checked unused courier capacity, and considered courier reassignment before allowing a bounded local route replan. The TGS01 replan was the first tested intervention to reach the target.

**Add one picker at high volume.** TGS01 had the most unfinished orders in the 240-order clustered benchmark. Adding one picker to the site's full staffed schedule cost **$245.70** in labor and reduced unfinished picking from **70 to 56** across the network. Store-only service rose from **100 to 111**, and store plus courier rose from **124 to 144**. Only **two of the 14 newly ready orders** were delivered on time with overflow. The other 12 had no eligible courier pickup in the recorded schedules. The combined plan cost **$4,030.60**, up **$345.43**, or **$17.27 per net additional on-time order**. [Intervention findings](phase4b_results/phase4b_findings.md) · [Base-day miss audit](phase4b_results/base_day_miss_audit.csv) · [Picking results by order](phase4b_results/picking_intervention_order_deltas.csv)

### Phase 5 · Turn the analysis into a Streamlit app

- **Explore the St. Louis Demo** opens the saved, validated results without running the solver. Compare all 10 scenarios, inspect the operational interventions, filter routes and orders, and download the selected scenario's CSVs.
- **Run My Own Data** accepts a replacement orders file against the St. Louis network or a complete operating dataset. Configure the target and solve limit, validate files, select a hub if needed, and run the same three policies. The app marks displayed results stale when their inputs or settings change.

## How to interpret the numbers

- **On time** means completion by the order's window end, inclusive. The denominator is every order, including unserved orders. The required count is the service target times the order count, rounded up.
- **Picking and dispatch** use site hours and picker rates, FIFO order picking, vehicle shifts and tote limits, a 15-minute dispatch grid, and 15 minutes for loading. The model waits until the window opens when needed and allows 10 minutes for an in-house handoff. Trips return to their origin.
- **Travel** uses straight-line Haversine distance multiplied by 1.25, a modeled speed of 25 mph, and travel minutes rounded up by leg. Map lines show estimated paths in stop order. The optional street basemap requires network access.
- **Couriers** use destination-zone and pickup-time blocks with shared capacity, fees, and pickup-to-delivery times. Missing blocks are unavailable. S55 pickups are unavailable from 16:00 up to 19:00.
- **Cost** includes scheduled driver and picker labor, site fixed costs, vehicle mileage including returns, and fees for assigned couriers. Cost per delivered order divides total modeled cost by completed deliveries.
- **Solver limits** matter. A feasible schedule has passed validation. Any optimality claim applies to the candidate set and objective the solver actually proved. Scenario results are modeled estimates under the supplied assumptions.

## Run locally or deploy

From a terminal, use Python 3.11 or newer. Python 3.12 was used for verification.

```bash
git clone https://github.com/revanthmatric123-cmd/last-mile-delivery-stl.git
cd last-mile-delivery-stl
python -m pip install -r requirements.txt
python -m pytest -q
python -m streamlit run app.py
```

Open the local URL Streamlit prints, usually `http://localhost:8501`. The project was verified with **21 passing tests** and browser checks for scenario switching, route and order filters, CSV downloads, custom-data solving, invalid uploads, and stale results.

To deploy a copy on [Streamlit Community Cloud](https://share.streamlit.io/), use branch `main` and entry point `app.py`. The platform installs the packages in `requirements.txt`.

### Bring your own data

Use the [sample CSVs](data/) as templates. The app's **Required CSV schemas** panel lists every exact header.

| File | Contains |
| --- | --- |
| [`orders.csv`](data/orders.csv) | Order ID, destination zone, latitude and longitude, placement time, window start and end, items, and totes |
| [`sites.csv`](data/sites.csv) | Site ID and type, coordinates, opening and closing times, picker staffing and rate, wages, and daily fixed cost |
| [`fleet.csv`](data/fleet.csv) | Vehicle ID, assigned site, shift times, tote capacity, wage, and per-mile cost |
| [`courier_rates.csv`](data/courier_rates.csv) | Destination zone, pickup block, fee, order capacity, and delivery time |
| [`scenarios.csv`](data/scenarios.csv) | Scenario seeds, volumes, demand patterns, window widths, and targets for the batch experiments |

Use local minutes after midnight, decimal degrees, and unique IDs. Site types are `store` and `hub`. Vehicles must reference an existing site. Courier blocks include the start and exclude the end and cannot overlap within a zone. A header-only rates file disables couriers. Exclude pipe characters from order IDs because trip exports use pipes to separate stops. The app requests the first four files for a complete upload. The scenario file is for the command-line experiments.

## Reproduce the analysis

Run from the repository root. These commands write to `reproduced/` so the checked-in results remain available for comparison. Phase 4B uses the checked-in Phase 4 benchmarks for its paired experiments.

```bash
python baseline.py --input-dir data --output-dir reproduced/phase2 --audit-sample
python phase3.py --input-dir data --output-dir reproduced/phase3 --solve-seconds 60
python phase4.py --input-dir data --output-dir reproduced/phase4 --solve-seconds 25 --base-solve-seconds 60 --workers 2
python phase4b.py --input-dir data --phase4-dir phase4_results --output-dir reproduced/phase4b --recovery-seconds 30
```

The scenario matrix takes several minutes. Seeds keep the generated demand repeatable, while wall-clock solve limits can change the feasible schedules returned on another machine.

| Where to look | What it contains |
| --- | --- |
| [`baseline.py`](baseline.py) and [`results/`](results/) | Input validation, rule-based baseline, and historical summary, order, and trip exports |
| [`phase3.py`](phase3.py), [optimizer](phase3_optimizer.py), and [audit](phase3_audit.py) | Candidate generation, fleet and courier solving, and independent validation |
| [`phase3_results/`](phase3_results/) | Base-day policy comparison and detailed orders and trips |
| [`phase4.py`](phase4.py), [demand generator](phase4_demand.py), and [`phase4_results/`](phase4_results/) | Scenario runner, demand generation, manifest, findings, and scenario-level exports |
| [`phase4b.py`](phase4b.py) and [`phase4b_results/`](phase4b_results/) | Recovery and picker experiments with paired evidence |
| [`app.py`](app.py), [data adapter](dashboard_data.py), and [views](dashboard_views.py) | Streamlit entry point, custom upload workflow, comparisons, maps, and downloads |
| [`tests/`](tests/) | Planner, scenario, intervention, and dashboard regression tests |
