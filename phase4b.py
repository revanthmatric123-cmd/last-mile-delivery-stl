"""Reconcile Phase 4 benchmarks and run two paired operational interventions."""
import argparse
from collections import Counter
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pandas as pd

import baseline
import phase3
from phase3_audit import as_lookup, require, verify_plan, verify_summary
from phase3_optimizer import Pickup, courier_options
from phase4 import Plan, courier_solution, prepare
from phase4b_recovery import audit_in_house, choose_recovery, local_candidates, pickup_intervals

HIGH = "HIGH_240_CLUSTERED_W120"
STORE = "store_only"
OVERFLOW = "store_courier"
MISS_PICKING = "not_picked_within_site_hours"
MISS_COURIER = "no_eligible_courier_pickup"


def reference(data, scenario, rates, plan, archived):
    orders, trips, summary, manifest = archived
    sid = scenario.scenario_id
    model = lambda frame: frame.loc[frame.scenario_id.eq(sid) & frame.plan.eq(plan)].drop(
        columns="scenario_id"
    ).reset_index(drop=True)
    saved_orders, saved_trips = model(orders), model(trips)
    expected_orders = data["orders"]
    pd.testing.assert_frame_equal(saved_orders[expected_orders.columns], expected_orders,
                                  check_exact=False, atol=1e-10, rtol=0)
    stored = model(summary)
    require(len(stored) == 1 and stored.iloc[0].validation_status == "validated", f"Invalid reference {sid}/{plan}")
    record = stored.iloc[0]
    require(record.input_fingerprint == manifest.loc[sid, "input_fingerprint"], f"Fingerprint mismatch {sid}/{plan}")
    metrics = verify_plan(data, saved_orders, saved_trips, scenario, rates=rates if plan == OVERFLOW else None)
    verify_summary(metrics, record.to_dict())
    options = argparse.Namespace(solve_seconds=record.solve_limit_seconds, beam_width=80, max_stops=8)
    return Plan(dict(plan=plan, **metrics, solver_status=record.solver_status, validation_status="validated",
                     solve_limit_seconds=record.solve_limit_seconds, runtime_seconds=record.runtime_seconds,
                     fallback_used=bool(record.fallback_used), input_fingerprint=record.input_fingerprint),
                saved_orders, saved_trips), options


def route_inputs(data):
    orders = as_lookup(data["orders"], "order_id")
    sites = {s.site_id: s for s in data["sites"].itertuples(index=False) if s.site_type == "store"}
    vehicles = {v.vehicle_id: v for v in data["fleet"].itertuples(index=False) if v.site_id in sites}
    assignment, ready = baseline.plan_picking(orders.values(), sites.values())
    return orders, sites, vehicles, assignment, ready


def recover(data, scenario, rates, base, options):
    orders, sites, vehicles, assignment, ready = route_inputs(data)
    original_trips = phase3.expand_incumbent(base.trips, sites, vehicles, orders)
    rate_rows = tuple(rates.itertuples(index=False))
    indexed_rates = {(r.zone_id, r.block_start_minute): r for r in rate_rows}
    original_pickups = {}
    for row in base.orders.loc[base.orders["mode"].eq("courier")].itertuples(index=False):
        block = row.zone_id, int(row.courier_block_start_minute)
        original_pickups[row.order_id] = Pickup(
            row.order_id, block, int(row.courier_block_end_minute), int(row.courier_pickup_minute),
            int(row.courier_delivery_minute), row.courier_fee, indexed_rates[block].max_orders_per_block,
        )
    served = set(base.orders.loc[base.orders.status.eq("on_time"), "order_id"])
    missed = set(orders) - served
    block_load = Counter(p.block for p in original_pickups.values())
    audit, new_options, intervals_by_order = [], [], {}
    for oid in sorted(missed):
        order, sid = orders[oid], assignment[oid]
        intervals = list(pickup_intervals(order, sites[sid], ready.get(oid), rate_rows))
        intervals_by_order[oid] = intervals
        new_options.extend(p for p, _, _ in intervals if block_load[p.block] < p.capacity)
        solo, idle, insertion, reason = audit_in_house(
            order, sites[sid], ready.get(oid), [v for v in vehicles.values() if v.site_id == sid], original_trips, orders
        )
        audit.append(dict(
            order_id=oid, assigned_store=sid, zone_id=order.zone_id, window_start_minute=order.window_start_minute,
            window_end_minute=order.window_end_minute, picked_ready_minute=ready.get(oid),
            picking_exception="" if oid in ready else MISS_PICKING,
            feasible_courier_pickup_intervals="|".join(f"{start}-{end}" for _, start, end in intervals),
            eligible_courier_blocks="|".join(f"{p.block[0]}:{p.block[1]}-{p.block_end}" for p, _, _ in intervals),
            remaining_courier_block_capacity="|".join(str(p.capacity - block_load[p.block]) for p, _, _ in intervals),
            courier_evidence=("eligible pickup interval exists" if intervals else
                              "no pickup satisfies readiness, site hours, rate blocks, blackout and delivery window"),
            solo_dispatch_checks=solo, idle_solo_dispatch_checks=idle, fixed_sequence_insertions=insertion,
            in_house_evidence=reason, original_status="unserved",
        ))
    steps, solution, scope = [], None, ""
    target = base.metrics["required_on_time_count"]
    if new_options:
        pickup = min(new_options, key=lambda p: (p.fee, p.order_id, p.block, p.minute))
        solution = original_trips, {**original_pickups, pickup.order_id: pickup}
    steps.append(("A1_fixed_assignments", "RECOVERED" if solution else "NO_ELIGIBLE_UNUSED_SLOT",
                  "Original trips and courier assignments locked."))
    if solution is None:
        candidates = [p for oid in sorted(missed | original_pickups.keys())
                      for p in courier_options(orders[oid], sites[assignment[oid]], ready.get(oid), rate_rows)]
        if not any(intervals_by_order.values()):
            status = "NO_ELIGIBLE_PICKUP"
        else:
            status, solution = choose_recovery([], candidates, set(original_pickups),
                                               target - (len(served) - len(original_pickups)),
                                               original_trips, {}, vehicles, options.recovery_seconds, scenario.seed)
        steps.append(("A2_reallocate_couriers", status, "In-house trips locked. Previously served couriers retained."))
    if solution is None and any(oid in ready for oid in missed):
        candidates, courier, required, fixed, fixed_courier, cutoff, affected = local_candidates(
            missed, original_trips, original_pickups, orders, sites, vehicles, assignment, ready, rate_rows,
            options.beam_width, options.max_stops,
        )
        fixed_count = sum(len(t.stop_ids) for t in fixed) + len(fixed_courier)
        status, solution = choose_recovery(candidates, courier, required, target - fixed_count, fixed, fixed_courier,
                                           vehicles, options.recovery_seconds, scenario.seed)
        scope = (f"{', '.join(sorted(affected))} from minute {cutoff}. "
                 f"{len(candidates):,} timed trip candidates and {len(courier)} eligible courier options. "
                 f"Beam {options.beam_width}, maximum {options.max_stops} stops and "
                 f"{options.recovery_seconds:g} seconds per solve.")
        steps.append(("A3_local_replan", status, scope))

    metrics, changes, recovery_rows, recovery_trips = None, [], base.orders, base.trips
    if solution:
        trips, pickups = solution
        recovery_rows, recovery_trips = phase3.export_plan(OVERFLOW, trips, orders, sites, vehicles, assignment, ready,
                                                          missed, couriers=pickups, courier_eligible={
                                                              oid for oid, intervals in intervals_by_order.items() if intervals
                                                          })
        metrics = verify_plan(data, recovery_rows, recovery_trips, scenario, rates=rates)
        newly_served = set(recovery_rows.loc[recovery_rows.status.eq("on_time"), "order_id"])
        require(served <= newly_served and metrics["on_time_orders"] >= target, "Recovery displaced a served order")
        for trip in original_trips:
            if trip not in trips:
                changes.append(f"Removed {trip.vehicle_id} load {trip.load}, stops {' → '.join(trip.stop_ids)}.")
        for trip in trips:
            if trip not in original_trips:
                changes.append(f"Added {trip.vehicle_id} load {trip.load}, stops {' → '.join(trip.stop_ids)}, return {trip.end}.")
        for oid in sorted(original_pickups.keys() | pickups.keys()):
            old, new = original_pickups.get(oid), pickups.get(oid)
            if old != new:
                before = "none" if old is None else f"pickup {old.minute}, delivery {old.delivery}, fee ${old.fee:.2f}"
                after = "none" if new is None else f"pickup {new.minute}, delivery {new.delivery}, fee ${new.fee:.2f}"
                changes.append(f"Courier {oid} changed from {before} to {after}.")
    lookup = recovery_rows.set_index("order_id")
    for item in audit:
        row = lookup.loc[item["order_id"]]
        item.update(
            final_status=row.status, recovered_mode=row["mode"] if row.status == "on_time" else "",
            recovered_trip_id=row.trip_id, recovered_vehicle_id=row.vehicle_id,
            recovered_handoff_finish_minute=row.handoff_finish_minute,
            recovered_courier_pickup_minute=row.courier_pickup_minute,
            recovered_courier_delivery_minute=row.courier_delivery_minute,
            recovery_step=steps[-1][0] if row.status == "on_time" else "",
            **{step.split("_", 1)[0].lower() + "_outcome": status for step, status, _ in steps},
        )
    return steps, metrics, audit, changes, recovery_rows, recovery_trips


def picking_experiment(data, scenario, rates, refs, options):
    base_store, base_courier = refs
    missing = base_courier.orders.loc[
        base_courier.orders.status.eq("unserved") & base_courier.orders.picked_ready_minute.isna(), "site_id"
    ].value_counts()
    sid = min(missing.index, key=lambda site: (-missing[site], site))
    sites = data["sites"].copy()
    mask = sites.site_id.eq(sid)
    sites.loc[mask, "pickers_on_shift"] += 1
    altered = dict(data, sites=sites)
    row = sites.loc[mask].iloc[0]
    labor = (row.close_minute - row.open_minute) * row.picker_wage_per_hour / 60
    started = perf_counter()
    initial_orders, incumbent, _ = baseline.run_baseline(altered, scenario)
    verify_plan(altered, initial_orders, incumbent, scenario, baseline=True)
    orders = as_lookup(data["orders"], "order_id")
    *routing, status, count = phase3.optimize(altered, orders, incumbent, options, scenario.seed, False)
    rows, trips = phase3.export_plan(STORE, routing[0], orders, *routing[1:])
    metrics = verify_plan(altered, rows, trips, scenario)
    store = Plan(dict(plan=STORE, **metrics, validation_status="validated", solver_status=status,
                      runtime_seconds=perf_counter() - started, route_candidates=count), rows, trips)
    started = perf_counter()
    metrics, rows, trips, status = courier_solution(altered, scenario, routing, store, rates, options)
    overflow = Plan(dict(plan=OVERFLOW, **metrics, validation_status="validated", solver_status=status,
                         runtime_seconds=perf_counter() - started), rows, trips)
    require(all(isclose(new.metrics["picker_wages"] - old.metrics["picker_wages"], labor, abs_tol=1e-9)
                for new, old in zip((store, overflow), refs)), "Additional picker labor does not reconcile")
    return sid, missing.to_dict(), labor, (store, overflow)


def deltas(before, after, scenario_id):
    fields = ["status", "exception_reason", "picked_ready_minute", "mode", "vehicle_id", "trip_id",
              "handoff_finish_minute", "courier_pickup_minute", "courier_delivery_minute", "courier_fee"]
    left = before.orders[["order_id", "site_id", "zone_id", "order_minute", "window_start_minute",
                          "window_end_minute", *fields]].set_index("order_id")
    right = after.orders[["order_id", *fields]].set_index("order_id")
    require(left.index.equals(right.index), "Picking experiment order mismatch")
    result = left.rename(columns={c: f"{c}_before" for c in fields}).join(right.add_suffix("_after"))
    result["newly_ready"] = result.picked_ready_minute_before.isna() & result.picked_ready_minute_after.notna()
    result["newly_ready_on_time"] = result.newly_ready & result.status_after.eq("on_time")
    result["gained_on_time"] = result.status_before.ne("on_time") & result.status_after.eq("on_time")
    result["lost_on_time"] = result.status_before.eq("on_time") & result.status_after.ne("on_time")
    return result.reset_index().assign(scenario_id=scenario_id, plan=before.metrics["plan"])


def run(args):
    data, scenarios, rates, generated, regenerated = prepare(args.input_dir)
    archive = args.phase4_dir
    manifest = pd.read_csv(archive / "scenario_run_manifest.csv").set_index("scenario_id")
    for row in regenerated.itertuples(index=False):
        require(manifest.loc[row.scenario_id, "input_fingerprint"] == row.input_fingerprint,
                f"Source fingerprint mismatch: {row.scenario_id}")
    saved = tuple(pd.read_csv(archive / f"scenario_{name}.csv") for name in
                  ("order_results", "trip_results", "comparison")) + (manifest,)
    base_data, high_data = (dict(data, orders=generated[sid]) for sid in (baseline.BASE, HIGH))
    base_scenario, high_scenario = (scenarios[sid] for sid in (baseline.BASE, HIGH))
    base_store, base = [reference(base_data, base_scenario, rates, plan, saved)[0] for plan in (STORE, OVERFLOW)]
    high_store, options = reference(high_data, high_scenario, rates, STORE, saved)
    high, _ = reference(high_data, high_scenario, rates, OVERFLOW, saved)
    for store, overflow in ((base_store, base), (high_store, high)):
        pd.testing.assert_frame_equal(store.trips.drop(columns="plan"), overflow.trips.drop(columns="plan"))
    with TemporaryDirectory() as scratch:
        historical_orders, historical_trips, historical_summary = phase3.reproduce(
            args.input_dir, Path(scratch), args.input_dir.parent / "results"
        )[0]
    historical = verify_plan(base_data, historical_orders, historical_trips, base_scenario, baseline=True)
    verify_summary(historical, historical_summary.iloc[0].to_dict())
    require(historical["on_time_orders"] == 94 and base_store.metrics["on_time_orders"] == 98
            and base.metrics["on_time_orders"] == 113 and base.metrics["required_on_time_count"] == 114
            and round(base.metrics["total_cost"], 2) == 3635.33
            and isclose(base.metrics["total_cost"] - base_store.metrics["total_cost"], 184.05, abs_tol=1e-8),
            "Saved base benchmark does not match Phase 4B reference")
    orders, sites, _, assignment, ready = route_inputs(high_data)
    rate_records = tuple(rates.itertuples(index=False))
    high_misses = set(high.orders.loc[high.orders.status.eq("unserved"), "order_id"])
    not_ready = high_misses - ready.keys()
    no_pickup = {oid for oid in high_misses if oid in ready and not list(
        courier_options(orders[oid], sites[assignment[oid]], ready[oid], rate_records)
    )}
    exceptions = high.orders.set_index("order_id").exception_reason
    require(not_ready == set(exceptions.index[exceptions.eq(MISS_PICKING)])
            and no_pickup == set(exceptions.index[exceptions.eq(MISS_COURIER)])
            and not_ready | no_pickup == high_misses and (len(not_ready), len(no_pickup)) == (70, 46)
            and high.metrics["on_time_orders"] == 124 and high.metrics["required_on_time_count"] == 228,
            "Saved clustered benchmark or disjoint miss categories do not reconcile")
    print("Reference records validated: base 113/120, clustered high-volume 124/240.", flush=True)

    steps, recovery, audit, changes, recovered_orders, recovered_trips = recover(
        base_data, base_scenario, rates, base, args
    )
    print("Base recovery:", [(step, status) for step, status, _ in steps],
          recovery["on_time_orders"] if recovery else 113, flush=True)
    sid, misses_by_store, labor, after = picking_experiment(high_data, high_scenario, rates, (high_store, high), options)
    print("Picking intervention:", sid, [p.metrics["on_time_orders"] for p in after], flush=True)

    rows = []

    def add(scenario, intervention, metrics, benchmark, detail=""):
        rows.append(dict(
            scenario_id=scenario, intervention=intervention, **metrics,
            cost_delta=metrics["total_cost"] - benchmark["total_cost"],
            on_time_delta=metrics["on_time_orders"] - benchmark["on_time_orders"], detail=detail,
        ))

    add(baseline.BASE, "historical_phase2", dict(plan="phase2_baseline", **historical,
                                              validation_status="validated", solver_status="rule_based",
                                              input_fingerprint=base.metrics["input_fingerprint"]), historical)
    add(baseline.BASE, "phase4_benchmark", base_store.metrics, base_store.metrics)
    add(baseline.BASE, "phase4_benchmark", base.metrics, base.metrics)
    for index, (step, status, detail) in enumerate(steps):
        successful = recovery is not None and index == len(steps) - 1
        metrics = dict(base.metrics if not successful else dict(plan=OVERFLOW, **recovery))
        metrics.update(
            solver_status=status, validation_status="validated" if successful else "validated_benchmark_retained",
            input_fingerprint=base.metrics["input_fingerprint"],
            solve_limit_seconds=(args.recovery_seconds if step.startswith("A3") or (
                step.startswith("A2") and status != "NO_ELIGIBLE_PICKUP") else 0),
            runtime_seconds=None, intervention_target_reached=successful,
        )
        add(baseline.BASE, step, metrics, base.metrics, detail)

    deltas_frames, picking_rows = [], []
    for old, new in zip((high_store, high), after):
        add(HIGH, "phase4_benchmark", old.metrics, old.metrics)
        changes_frame = deltas(old, new, HIGH)
        deltas_frames.append(changes_frame)
        net = new.metrics["on_time_orders"] - old.metrics["on_time_orders"]
        require(net == changes_frame.gained_on_time.sum() - changes_frame.lost_on_time.sum(),
                "Picking service delta does not reconcile")
        cost_delta = new.metrics["total_cost"] - old.metrics["total_cost"]
        detail = dict(
            picker_site=sid, additional_picker_labor=labor,
            unfinished_before=int(changes_frame.picked_ready_minute_before.isna().sum()),
            unfinished_after=int(changes_frame.picked_ready_minute_after.isna().sum()),
            newly_ready=int(changes_frame.newly_ready.sum()),
            newly_ready_on_time=int(changes_frame.newly_ready_on_time.sum()),
            gained_on_time=int(changes_frame.gained_on_time.sum()), lost_on_time=int(changes_frame.lost_on_time.sum()),
            incremental_cost_per_net_on_time=cost_delta / net if net > 0 else None,
            solve_limit_seconds=options.solve_seconds, input_fingerprint=old.metrics["input_fingerprint"],
            fallback_used="FALLBACK" in new.metrics["solver_status"],
        )
        add(HIGH, "add_one_picker", dict(new.metrics, **detail), old.metrics)
        picking_rows.append((old, new, detail, changes_frame))

    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv = lambda frame, name: frame.to_csv(args.output_dir / name, index=False, float_format="%.10f")
    csv(pd.DataFrame(rows), "phase4b_comparison.csv")
    csv(pd.DataFrame(audit), "base_day_miss_audit.csv")
    csv(pd.concat(deltas_frames, ignore_index=True), "picking_intervention_order_deltas.csv")
    if recovery:
        csv(recovered_orders, "base_day_recovery_orders.csv")
        csv(recovered_trips, "base_day_recovery_trips.csv")
    write_findings(args.output_dir, base, high, steps, recovery, audit, changes, sid, misses_by_store, labor, picking_rows)


def write_findings(directory, base, high, steps, recovery, audit, changes, site, misses_by_store, labor, picking):
    lines = [
        "# Phase 4B operational sensitivity", "", "## Verified references", "",
        "The saved Phase 4 order and trip records reconcile to their input fingerprints, service counts and costs. "
        "The base store-only plan delivers 98/120. Overflow adds 15 on-time orders for $184.05 and delivers "
        "113/120 at $3,635.33. Phase 2 independently reproduces 94/120.",
        "", f"The clustered 240-order overflow benchmark delivers 124/240 at ${high.metrics['total_cost']:,.2f}. "
        "Its 116 misses split into 70 orders without a picking-ready time and 46 picked orders without an on-time "
        "courier option. Those categories are disjoint.", "", "## A. Base-day recovery", "",
        "| Attempt | Result | What was allowed to change |", "| --- | --- | --- |",
        *[f"| {step} | {status} | {detail} |" for step, status, detail in steps], "",
    ]
    if recovery:
        lines.append(f"The first successful intervention tested delivers **{recovery['on_time_orders']}/120** for "
                     f"**${recovery['total_cost']:,.2f}**. The incremental cost is "
                     f"**${recovery['total_cost'] - base.metrics['total_cost']:,.2f}** against the unrounded "
                     "benchmark. All 113 originally on-time orders remain on time. The solver status applies "
                     "only to the enumerated routes and allowed changes.")
        lines += ["", "Recovered order evidence", ""]
        for row in audit:
            if row["final_status"] == "on_time":
                finish = (row["recovered_handoff_finish_minute"] if row["recovered_mode"] == "in_house"
                          else row["recovered_courier_delivery_minute"])
                lines.append(f"- {row['order_id']} via {row['recovered_mode']}, completion minute {int(finish)}, "
                             f"window {row['window_start_minute']}–{row['window_end_minute']}.")
        lines += ["", *[f"- {change}" for change in changes]]
    else:
        lines.append("The audited 113-order schedule is retained with a one-order gap. A local search result "
                     "applies only to the candidate set and time limit above.")
    lines += ["", "## B. One extra picker", "",
              f"{site} had the most unfinished orders in the clustered benchmark "
              f"({', '.join(f'{name} {count}' for name, count in misses_by_store.items())}). "
              f"One picker for all staffed hours adds **${labor:,.2f}** to scheduled labor.", "",
              "| Plan | On time before → after | Gap after | Unfinished picking before → after | Trips before → after | "
              "Road miles before → after | Courier orders before → after | Courier fees before → after | "
              "Total cost before → after | Cost per net gain |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    evidence = []
    for previous, current, delta, frame in picking:
        a, b = previous.metrics, current.metrics
        unit = delta["incremental_cost_per_net_on_time"]
        unit_text = f"${unit:,.2f}" if unit is not None else "n/a"
        lines.append(
            f"| {b['plan']} | {a['on_time_orders']} ({a['on_time_pct']:.2f}%) → "
            f"{b['on_time_orders']} ({b['on_time_pct']:.2f}%) | {b['gap_to_target']} | "
            f"{delta['unfinished_before']} → {delta['unfinished_after']} | {a['trips']} → {b['trips']} | "
            f"{a['estimated_miles']:.2f} → {b['estimated_miles']:.2f} | {a['courier_orders']} → {b['courier_orders']} | "
            f"${a['courier_fees']:.2f} → ${b['courier_fees']:.2f} | "
            f"${a['total_cost']:,.2f} → ${b['total_cost']:,.2f} | {unit_text} |"
        )
        reasons = frame.loc[frame.newly_ready & ~frame.newly_ready_on_time, "exception_reason_after"].value_counts()
        explanation = ", ".join(f"{reason.replace('_', ' ')} ({n})" for reason, n in reasons.items())
        evidence.append(f"- {b['plan']} had {delta['newly_ready']} newly ready orders, "
                        f"of which {delta['newly_ready_on_time']} were on time. "
                        f"Across all orders, {delta['gained_on_time']} gained and {delta['lost_on_time']} lost on-time service. "
                        f"The newly ready misses recorded {explanation or 'no exceptions'}. "
                        f"Solver status went from {a['solver_status']} to {b['solver_status']} "
                        f"with a {delta['solve_limit_seconds']:g}-second budget per solve.")
    lines += ["", *evidence, "", "Service gains and misses describe the validated schedules found within those limits.", ""]
    (directory / "phase4b_findings.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("data"))
    parser.add_argument("--phase4-dir", type=Path, default=Path("phase4_results"))
    parser.add_argument("--output-dir", type=Path, default=Path("phase4b_results"))
    parser.add_argument("--recovery-seconds", type=float, default=30)
    parser.add_argument("--beam-width", type=int, default=80)
    parser.add_argument("--max-stops", type=int, default=8)
    args = parser.parse_args()
    if not isfinite(args.recovery_seconds) or min(args.recovery_seconds, args.beam_width, args.max_stops) <= 0:
        parser.error("Search limits must be positive")
    if args.output_dir.resolve() in {p.resolve() for p in (
        args.input_dir, args.phase4_dir, args.input_dir.parent / "results", args.input_dir.parent / "phase3_results"
    )}:
        parser.error("Use a separate Phase 4B output directory")
    run(args)


if __name__ == "__main__":
    main()
