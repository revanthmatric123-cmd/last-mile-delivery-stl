"""Reproduce and audit the base case, then compare three service-first plans."""
import argparse
from collections import Counter
from math import isfinite
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pandas as pd

import baseline
from phase3_audit import as_lookup, require, verify_plan, verify_sample, verify_summary
from phase3_optimizer import Trip, courier_options, generate_trips, select_couriers, select_trips

BASE_FILES = ("order_results.csv", "trip_results.csv", "baseline_summary.csv")
COURIER_COLS = """courier_pickup_minute courier_block_start_minute courier_block_end_minute
courier_fee courier_delivery_minute""".split()
AUDIT_CHECKS = (
    "120 unique orders, 4,007 items, 305 totes, five zones, three stores, one HUB01, "
    "six store vehicles, five hub vehicles, all windows 120 minutes",
    "Exactly one row per original order, original order fields, unique assigned stops and trip linkage",
    "Nearest-store assignment, vehicle home sites and return legs",
    "Independent FIFO picking-ready times, load readiness, and 15-minute loading",
    "Rounded drive times, early waiting, 10-minute handoffs, and inclusive window deadline",
    "Tote capacity, site and shift limits, dispatch grid, no overlap, and eligible reloads",
    "Recomputed status counts, zero late deliveries, and 114 orders required at 95%",
    "Return-inclusive miles and every Phase 2 cost and summary metric",
    "One repeated Phase 2 run with byte-identical outputs",
)


def run_baseline(input_dir, output_dir):
    subprocess.run([
        sys.executable, str(Path(__file__).with_name("baseline.py")), "--input-dir", str(input_dir),
        "--output-dir", str(output_dir), "--audit-sample",
    ], check=True)


def difference(left, right):
    return [name for name in BASE_FILES if (left / name).read_bytes() != (right / name).read_bytes()]


def reproduce(input_dir, output_dir, committed):
    fresh = output_dir / "phase2_fresh"
    require(fresh.resolve() != committed.resolve(), "Fresh and committed results need separate directories")
    run_baseline(input_dir, fresh)
    with TemporaryDirectory() as temp:
        run_baseline(input_dir, Path(temp))
        require(not difference(fresh, Path(temp)), "Phase 2 repeat changed exported bytes")
    existing = [name for name in BASE_FILES if (committed / name).is_file()]
    changed = [name for name in existing if (committed / name).read_bytes() != (fresh / name).read_bytes()]
    if changed:
        note = ("The fresh baseline differs byte for byte in " + ", ".join(changed)
                + ". Comparisons use the independently verified fresh exports.")
    elif len(existing) == len(BASE_FILES):
        note = "All three committed Phase 2 CSVs match the fresh exports byte for byte."
    else:
        note = f"{len(existing)} of three committed Phase 2 CSVs were available. Each available file matches."
    return [pd.read_csv(fresh / name) for name in BASE_FILES], note


def write_verification(path, metrics, comparison):
    money_keys = ("driver_wages", "picker_wages", "store_fixed_cost", "vehicle_mileage_cost", "total_cost",
                  "cost_per_delivered_order")
    metrics_lines = [f"| {key.replace('_', ' ')} | ${metrics[key]:,.2f} |" for key in money_keys]
    checks = [f"| {check} | Pass |" for check in AUDIT_CHECKS]
    path.write_text("\n".join([
        "# Phase 2 verification", "",
        "```sh", "python baseline.py --input-dir data --output-dir phase3_results/phase2_fresh --audit-sample",
        "python -m pytest -q tests/test_baseline.py", "```", "",
        comparison, "",
        "The previously delivered Phase 2 CLI, README, and four tests were restored from the prior workspace. "
        "The repository initially contained only the input CSVs and committed Phase 2 result CSVs. "
        "The independent audit found no Phase 2 correctness issue on the base day.", "",
        "| Audit check | Result |", "| --- | --- |", *checks, "",
        "| Metric | Recomputed value |", "| --- | ---: |",
        f"| On time | {metrics['on_time_orders']} ({metrics['on_time_pct']:.2f}%) |",
        f"| Late | {metrics['late_orders']} |", f"| Unserved | {metrics['unserved_orders']} |",
        f"| Required on time | {metrics['required_on_time_count']} |",
        f"| In-house trips | {metrics['trips']} |",
        f"| Estimated road miles | {metrics['estimated_miles']:.6f} |", *metrics_lines, "",
        "The audit recalculates assignments, picking, timing, and costs from the source inputs and exported stop "
        "sequences. The reported service rate falls short of the business target.", "",
    ]), encoding="utf-8")


def read_rates(path):
    rates = pd.read_csv(path, dtype={"zone_id": str})
    numeric = ["block_start_minute", "block_end_minute", "max_orders_per_block", "pickup_to_delivery_minutes"]
    for col in numeric:
        require(rates[col].notna().all() and rates[col].ge(0).all() and rates[col].mod(1).eq(0).all(),
                f"Invalid courier rate field: {col}")
    require(rates.zone_id.notna().all() and rates.block_start_minute.lt(rates.block_end_minute).all()
            and rates.block_end_minute.le(1440).all()
            and rates.fee_per_order.map(lambda fee: isfinite(fee) and fee >= 0).all(), "Invalid courier rate block")
    for _, group in rates.sort_values("block_start_minute").groupby("zone_id"):
        require(all(a <= b for a, b in zip(group.block_end_minute, group.block_start_minute.iloc[1:])),
                "Overlapping courier rate blocks")
    return rates.sort_values(["zone_id", "block_start_minute"])


def expand_incumbent(rows, sites, vehicles, orders):
    incumbent = []
    for row in rows.itertuples(index=False):
        ids = tuple(row.stop_ids.split("|"))
        end, miles, _ = baseline.evaluate_trip(sites[row.site_id], vehicles[row.vehicle_id],
                                               [orders[oid] for oid in ids], row.load_start_minute)
        incumbent.append(Trip(row.vehicle_id, row.load_start_minute, ids, end, miles))
    return incumbent


def export_plan(plan, selected, orders, sites, vehicles, assignment, ready, candidate_orders,
                couriers=None, courier_eligible=()):
    events = {}
    trips = []
    couriers = couriers or {}
    for trip in sorted(selected, key=lambda t: (t.load, t.vehicle_id)):
        vehicle = vehicles[trip.vehicle_id]
        site = sites[vehicle.site_id]
        route = [orders[oid] for oid in trip.stop_ids]
        end, miles, times = baseline.evaluate_trip(site, vehicle, route, trip.load)
        trips.append((site.site_id, vehicle.vehicle_id, end, miles, trip, route, times))
    sequence = Counter()
    trip_rows = []
    for sid, vid, end, miles, trip, route, times in trips:
        sequence[vid] += 1
        trip_id = f"{vid}-{sequence[vid]:03d}"
        trip_rows.append((sid, vid, trip_id, sequence[vid], "|".join(trip.stop_ids),
                          trip.load, trip.load + 15, end, sum(o.tote_count for o in route),
                          vehicles[vid].capacity_totes, miles))
        for oid, (arrival, start, finish) in zip(trip.stop_ids, times):
            events[oid] = (vid, trip_id, arrival, start, finish)

    order_rows = []
    for oid, order in orders.items():
        trip_data = events.get(oid, (None,) * 5)
        courier_data = (None,) * 5
        mode, status, reason = "", "unserved", ""
        if oid in events:
            mode, status = "in_house", "on_time"
        elif oid in couriers:
            c = couriers[oid]
            courier_data = (c.minute, c.block[1], c.block_end, c.fee, c.delivery)
            mode, status = "courier", "on_time"
        elif oid not in ready:
            reason = "not_picked_within_site_hours"
        elif plan == "store_courier":
            reason = ("eligible_courier_not_selected" if oid in courier_eligible
                      else "no_eligible_courier_pickup")
        else:
            reason = ("feasible_trip_candidate_not_selected" if oid in candidate_orders
                      else "no_feasible_trip_candidate_generated")
        order_rows.append((*order, assignment[oid], ready.get(oid), mode, *trip_data, *courier_data, status, reason))
    order_frame = pd.DataFrame(order_rows, columns=[
        *baseline.COLS["orders"].split(), "site_id", "picked_ready_minute", "mode", "vehicle_id", "trip_id",
        "arrival_minute", "handoff_start_minute", "handoff_finish_minute", *COURIER_COLS, "status", "exception_reason",
    ])
    for col in order_frame.columns:
        if col.endswith("_minute"):
            order_frame[col] = order_frame[col].astype("Int64")
    order_frame["courier_fee"] = order_frame["courier_fee"].astype(float)
    return (order_frame.assign(plan=plan), pd.DataFrame(trip_rows, columns=baseline.TRIP_COLS).assign(plan=plan))


def optimize(data, orders, incumbent_rows, args, seed, hub, *, hub_id="HUB01"):
    sites = {s.site_id: s for s in data["sites"].itertuples(index=False)
             if (s.site_id == hub_id if hub else s.site_type == "store")}
    vehicles = {v.vehicle_id: v for v in data["fleet"].sort_values("vehicle_id").itertuples(index=False)
                if v.site_id in sites}
    assignment, ready = baseline.plan_picking(orders.values(), sites.values())
    fallback = [] if hub else expand_incumbent(incumbent_rows, sites, vehicles, orders)
    candidates = []
    for sid, site in sorted(sites.items()):
        candidates.extend(generate_trips(
            site, [o for oid, o in orders.items() if assignment[oid] == sid],
            [v for v in vehicles.values() if v.site_id == sid], ready, args.beam_width, args.max_stops,
        ))
    candidate_orders = {oid for trip in [*fallback, *candidates] for oid in trip.stop_ids}
    selected, status, count = select_trips(candidates, vehicles, args.solve_seconds, seed, fallback)
    return selected, sites, vehicles, assignment, ready, candidate_orders, status, count


def save_csv(frame, path):
    columns = ["plan", *[c for c in frame.columns if c != "plan"]]
    frame[columns].to_csv(path, index=False, float_format="%.10f")


def compare(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = args.output_dir / "phase2_verification.md"
    try:
        data = baseline.read_inputs(args.input_dir)
        scenario = next(data["scenarios"].loc[lambda df: df.scenario_id.eq(baseline.BASE)].itertuples(index=False))
        verify_sample(data, scenario)
        (base_orders, base_trips, base_summary), note = reproduce(
            args.input_dir, args.output_dir, args.committed_phase2_dir
        )
        metrics = verify_plan(data, base_orders, base_trips, scenario, baseline=True)
        verify_summary(metrics, base_summary.iloc[0].to_dict())
        require(metrics["required_on_time_count"] == 114, "Required count of 114")
    except (ValueError, OSError, StopIteration, subprocess.CalledProcessError) as error:
        report.write_text(f"# Phase 2 verification\n\n**Fail:** {error}\n", encoding="utf-8")
        raise
    write_verification(report, metrics, note)
    print(f"Phase 2 audit passed: {metrics['on_time_orders']}/120 on time", flush=True)

    rates = read_rates(args.input_dir / "courier_rates.csv")
    orders = as_lookup(data["orders"], "order_id")
    seed = args.seed
    comparison = [dict(plan="phase2_baseline", **metrics, solver_status="rule_based", route_candidates=None)]
    all_orders, all_trips = [], []
    for plan in ("store_only", "hub_only"):
        hub = plan == "hub_only"
        *routing, status, count = optimize(data, orders, base_trips, args, seed, hub)
        order_rows, trip_rows = export_plan(plan, routing[0], orders, *routing[1:])
        metrics = verify_plan(data, order_rows, trip_rows, scenario, hub=hub)
        comparison.append(dict(plan=plan, **metrics, solver_status=status, route_candidates=count))
        all_orders.append(order_rows)
        all_trips.append(trip_rows)
        print(f"{plan}: {metrics['on_time_orders']}/120 on time ({status}, {count} candidates)", flush=True)
        if not hub:
            store = routing

    store_trips, sites, _, assignment, ready, _ = store
    served = {oid for trip in store_trips for oid in trip.stop_ids}
    options = [option for oid, order in orders.items() if oid not in served
               for option in courier_options(order, sites[assignment[oid]], ready.get(oid), rates.itertuples(index=False))]
    couriers, status = select_couriers(options, args.solve_seconds, seed)
    order_rows, trip_rows = export_plan("store_courier", store_trips, orders, *store[1:], couriers=couriers,
                                       courier_eligible={option.order_id for option in options})
    metrics = verify_plan(data, order_rows, trip_rows, scenario, rates=rates)
    require(trip_rows.drop(columns="plan").equals(all_trips[0].drop(columns="plan")),
            "Courier plan must hold store-only trips fixed")
    comparison.append(dict(plan="store_courier", **metrics,
                           solver_status=f"{comparison[1]['solver_status']} / {status}_COURIER",
                           route_candidates=comparison[1]["route_candidates"]))
    all_orders.append(order_rows)
    all_trips.append(trip_rows)
    save_csv(pd.DataFrame(comparison).astype({"route_candidates": "Int64"}), args.output_dir / "plan_comparison.csv")
    save_csv(pd.concat(all_orders, ignore_index=True), args.output_dir / "order_results.csv")
    save_csv(pd.concat(all_trips, ignore_index=True), args.output_dir / "trip_results.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("phase3_results"))
    parser.add_argument("--committed-phase2-dir", type=Path, default=Path("results"))
    parser.add_argument("--solve-seconds", type=float, default=60)
    parser.add_argument("--beam-width", type=int, default=80)
    parser.add_argument("--max-stops", type=int, default=8)
    parser.add_argument("--seed", type=int, default=64155)
    args = parser.parse_args()
    if not isfinite(args.solve_seconds) or args.solve_seconds <= 0 or min(args.beam_width, args.max_stops) < 1:
        parser.error("Solve seconds, beam width, and maximum stops must be positive")
    if args.output_dir.resolve() in (args.input_dir.resolve(), args.committed_phase2_dir.resolve()):
        parser.error("Phase 3 output directory must differ from input and committed Phase 2 directories")
    try:
        compare(args)
    except (ValueError, OSError, StopIteration, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    main()
