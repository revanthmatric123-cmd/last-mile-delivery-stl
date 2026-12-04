"""Run and independently validate the Phase 4 service-first scenario matrix."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from time import perf_counter

import pandas as pd

import baseline
import phase3
from phase3_audit import as_lookup, require, verify_plan, verify_sample
from phase3_optimizer import courier_options, select_couriers
from phase4_demand import (
    FEE_SHOCK, FEE_SOURCE, anchors_for, dispersion_miles, fingerprint, generate, scenarios_from, validate_orders,
)
from phase4_findings import write_findings

PLANS = ("store_only", "hub_only", "store_courier")


@dataclass
class Plan:
    metrics: dict
    orders: pd.DataFrame = None
    trips: pd.DataFrame = None


def timed_plan(name, scenarios, limit, solve, input_fingerprint, reused_from=""):
    start = perf_counter()
    try:
        metrics, orders, trips, status = solve()
        return Plan(dict(plan=name, **metrics, validation_status="validated", solver_status=status,
                         fallback_used="FALLBACK" in status, runtime_seconds=perf_counter() - start,
                         solve_limit_seconds=limit, input_fingerprint=input_fingerprint, reused_from=reused_from),
                    orders, trips)
    except (ValueError, RuntimeError, TypeError, OverflowError) as error:
        from decimal import Decimal
        from math import ceil
        return Plan(dict(plan=name, total_orders=scenarios.daily_order_count,
                         required_on_time_count=ceil(Decimal(str(scenarios.minimum_on_time_pct))
                                                     * scenarios.daily_order_count / 100),
                         target_on_time_pct=scenarios.minimum_on_time_pct, target_result="unvalidated",
                         validation_status="unvalidated", solver_status="ERROR", fallback_used=False,
                         runtime_seconds=perf_counter() - start, solve_limit_seconds=limit,
                         input_fingerprint=input_fingerprint, reused_from=reused_from, error=str(error)))


def courier_solution(data, scenario, routing, store, rates, options):
    require(store.metrics["validation_status"] == "validated", "Store plan unavailable for overflow")
    trips, sites, _, assignment, ready, _ = routing
    orders = as_lookup(data["orders"], "order_id")
    served = {oid for trip in trips for oid in trip.stop_ids}
    rate_rows = tuple(rates.itertuples(index=False))
    pickups = [option for oid, order in orders.items() if oid not in served
               for option in courier_options(order, sites[assignment[oid]], ready.get(oid), rate_rows)]
    selected, status = select_couriers(pickups, options.solve_seconds, scenario.seed)
    rows, trip_frame = phase3.export_plan(
        "store_courier", trips, orders, *routing[1:], couriers=selected,
        courier_eligible={p.order_id for p in pickups},
    )
    require(trip_frame.drop(columns="plan").equals(store.trips.drop(columns="plan")),
            "Overflow changed the in-house route records")
    metrics = verify_plan(data, rows, trip_frame, scenario, rates=rates)
    return metrics, rows, trip_frame, f"{store.metrics['solver_status']} / {status}_COURIER"


def evaluate(data, scenario, rates, options, input_fingerprint, fee_scenario=None, *, hub_id="HUB01"):
    orders = as_lookup(data["orders"], "order_id")
    routing = None
    base_metrics = None

    def in_house(name):
        nonlocal routing, base_metrics
        hub = name == "hub_only"
        incumbent_rows = None
        if not hub:
            initial_orders, incumbent_rows, _ = baseline.run_baseline(data, scenario)
            base_metrics = verify_plan(data, initial_orders, incumbent_rows, scenario, baseline=True)
        *chosen, status, count = phase3.optimize(data, orders, incumbent_rows, options, scenario.seed, hub, hub_id=hub_id)
        rows, trips = phase3.export_plan(name, chosen[0], orders, *chosen[1:])
        metrics = verify_plan(data, rows, trips, scenario, hub=hub, hub_id=hub_id)
        metrics["route_candidates"] = count
        if not hub:
            routing = chosen
        return metrics, rows, trips, status

    limit = options.solve_seconds
    store = timed_plan("store_only", scenario, limit, lambda: in_house("store_only"), input_fingerprint)
    hub = timed_plan("hub_only", scenario, limit, lambda: in_house("hub_only"), input_fingerprint)
    overflow = timed_plan("store_courier", scenario, limit,
                          lambda: courier_solution(data, scenario, routing, store, rates, options), input_fingerprint)
    results = {scenario.scenario_id: [store, hub, overflow]}
    if fee_scenario is not None:
        fee_rates = rates.assign(fee_per_order=rates.fee_per_order * 1.20)
        inherited = [
            Plan(dict(p.metrics, runtime_seconds=0.0, reused_from=scenario.scenario_id), p.orders, p.trips)
            for p in (store, hub)
        ]
        fee_overflow = timed_plan(
            "store_courier", fee_scenario, limit,
            lambda: courier_solution(data, fee_scenario, routing, store, fee_rates, options),
            input_fingerprint, scenario.scenario_id,
        )
        results[fee_scenario.scenario_id] = [*inherited, fee_overflow]
    return results, base_metrics if scenario.scenario_id == baseline.BASE else None


def prepare(input_dir):
    data = baseline.read_inputs(input_dir)
    scenarios = scenarios_from(input_dir / "scenarios.csv")
    base = data["orders"]
    verify_sample(data, scenarios[baseline.BASE])
    anchors = anchors_for(base)
    rates = phase3.read_rates(input_dir / "courier_rates.csv")
    generated, manifest = {}, []
    for sid, scenario in scenarios.items():
        source = FEE_SOURCE if sid == FEE_SHOCK else sid
        if source not in generated:
            generated[source] = generate(base, scenarios[source], anchors)
        orders = generated[source]
        validate_orders(orders, scenario, anchors)
        require(orders.equals(generate(base, scenarios[source], anchors)), f"Nondeterministic demand: {sid}")
        manifest.append(dict(**scenario._asdict(), input_fingerprint=fingerprint(orders),
                             mean_zone_centroid_miles=dispersion_miles(orders, anchors),
                             courier_fee_multiplier=1.20 if sid == FEE_SHOCK else 1.0,
                             source_scenario=source if sid == FEE_SHOCK else ""))
    return data, scenarios, rates, generated, pd.DataFrame(manifest)


def run(args):
    data, scenarios, rates, orders, manifest = prepare(args.input_dir)
    results = {}
    inputs = manifest.set_index("scenario_id").input_fingerprint.to_dict()
    # A single worker per CP-SAT solve. Scenario-level workers share the CPU.
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        from concurrent.futures import as_completed
        futures = {}
        for sid, scenario in scenarios.items():
            if sid == FEE_SHOCK:
                continue
            options = argparse.Namespace(
                solve_seconds=args.base_solve_seconds if sid == baseline.BASE else args.solve_seconds,
                beam_width=args.beam_width, max_stops=args.max_stops,
            )
            future = pool.submit(evaluate, dict(data, orders=orders[sid]), scenario, rates, options, inputs[sid],
                                 scenarios[FEE_SHOCK] if sid == FEE_SOURCE else None)
            futures[future] = sid
        base_metrics = None
        for future in as_completed(futures):
            plans, benchmark = future.result()
            results.update(plans)
            if benchmark is not None:
                base_metrics = benchmark
            for sid, rows in plans.items():
                print(sid, {p.metrics["plan"]: p.metrics.get("on_time_orders", "unvalidated") for p in rows},
                      flush=True)

    require(set(results) == set(scenarios), "Scenario coverage")
    summaries, order_rows, trip_rows = [], [], []
    for sid in scenarios:
        require(tuple(p.metrics["plan"] for p in results[sid]) == PLANS, f"Plan coverage: {sid}")
        for plan in results[sid]:
            summaries.append(dict(scenario_id=sid, **plan.metrics))
            if plan.orders is not None:
                order_rows.append(plan.orders.assign(scenario_id=sid))
                trip_rows.append(plan.trips.assign(scenario_id=sid))
    summary = pd.DataFrame(summaries)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest.to_csv(args.output_dir / "scenario_run_manifest.csv", index=False, float_format="%.10f")
    summary.to_csv(args.output_dir / "scenario_comparison.csv", index=False, float_format="%.10f")
    for name, frames in (("order", order_rows), ("trip", trip_rows)):
        combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["scenario_id", "plan"])
        columns = ["scenario_id", "plan", *[c for c in combined if c not in ("scenario_id", "plan")]]
        combined[columns].to_csv(args.output_dir / f"scenario_{name}_results.csv", index=False, float_format="%.10f")
    write_findings(args.output_dir, summary, manifest, results, base_metrics, args.phase3_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("phase4_results"))
    parser.add_argument("--phase3-dir", type=Path, default=Path("phase3_results"))
    parser.add_argument("--solve-seconds", type=float, default=25)
    parser.add_argument("--base-solve-seconds", type=float, default=60)
    parser.add_argument("--beam-width", type=int, default=80)
    parser.add_argument("--max-stops", type=int, default=8)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if not all(isfinite(v) and v > 0 for v in (args.solve_seconds, args.base_solve_seconds)):
        parser.error("Solve limits must be positive and finite")
    if min(args.workers, args.beam_width, args.max_stops) <= 0:
        parser.error("Workers, beam width and maximum stops must be positive")
    if args.output_dir.resolve() in {args.input_dir.resolve(), args.phase3_dir.resolve()}:
        parser.error("Use a separate Phase 4 output directory")
    run(args)


if __name__ == "__main__":
    main()
