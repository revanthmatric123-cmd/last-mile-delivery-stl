"""Deterministic store-fleet baseline. All times are local minutes after midnight."""
import argparse
from collections import defaultdict
from decimal import Decimal
from math import asin, ceil, cos, fsum, radians, sin, sqrt
from pathlib import Path

import pandas as pd

BASE = "BASE_120_CLUSTERED_W120"
GRID = LOAD = 15
HANDOFF = 10
ROAD_FACTOR = 1.25
SPEED_MPH = 25
COLS = {
    "orders": "order_id zone_id latitude longitude order_minute window_start_minute window_end_minute item_count tote_count",
    "sites": "site_id site_type latitude longitude open_minute close_minute picks_per_worker_hour pickers_on_shift picker_wage_per_hour incremental_fixed_cost_per_day",
    "fleet": "vehicle_id site_id shift_start_minute shift_end_minute capacity_totes driver_wage_per_hour vehicle_cost_per_mile",
    "scenarios": "scenario_id daily_order_count window_minutes minimum_on_time_pct",
}
TEXT = set("order_id zone_id site_id site_type vehicle_id scenario_id".split())
TRIP_COLS = """site_id vehicle_id trip_id trip_sequence stop_ids load_start_minute departure_minute
return_minute used_totes capacity_totes estimated_miles""".split()
EVENT_COLS = """picked_ready_minute vehicle_id trip_id arrival_minute handoff_start_minute
handoff_finish_minute status exception_reason""".split()


def read_inputs(directory):
    missing = [str(directory / f"{name}.csv") for name in COLS
               if not (directory / f"{name}.csv").is_file()]
    if missing:
        raise ValueError("Missing input files: " + ", ".join(missing))
    data = {}
    for name, fields in COLS.items():
        columns = fields.split()
        frame = pd.read_csv(directory / f"{name}.csv", dtype={c: str for c in TEXT})
        absent = set(columns) - set(frame.columns)
        if absent:
            raise ValueError(f"{name}.csv missing columns: {', '.join(sorted(absent))}")
        frame = frame[columns].copy()
        if frame.isna().any().any() or frame[columns[0]].duplicated().any():
            raise ValueError(f"{name}.csv has blank required fields or duplicate {columns[0]}")
        for c in set(columns) - TEXT:
            frame[c] = pd.to_numeric(frame[c])
            limit = 90 if c == "latitude" else 180
            if c in ("latitude", "longitude"):
                valid = frame[c].between(-limit, limit)
            else:
                valid = frame[c].ge(0) & frame[c].lt(float("inf"))
                if c.endswith("_minute") or c in {
                    "item_count", "tote_count", "pickers_on_shift", "capacity_totes",
                    "daily_order_count", "window_minutes",
                }:
                    valid &= frame[c].mod(1).eq(0)
                    if c.endswith("_minute"):
                        valid &= frame[c].le(1440)
                if c in {"picks_per_worker_hour", "capacity_totes"}:
                    valid &= frame[c].gt(0)
                if c == "minimum_on_time_pct":
                    valid &= frame[c].le(100)
            if not valid.all():
                raise ValueError(f"{name}.csv has invalid {c}")
        data[name] = frame
    for name, start, end in [
        ("orders", "window_start_minute", "window_end_minute"),
        ("sites", "open_minute", "close_minute"),
        ("fleet", "shift_start_minute", "shift_end_minute"),
    ]:
        if not data[name][start].lt(data[name][end]).all():
            raise ValueError(f"{name}.csv requires {start} before {end}")
    if not data["fleet"].site_id.isin(data["sites"].site_id).all():
        raise ValueError("fleet.csv contains unknown site_id")
    if not data["sites"].site_type.eq("store").any():
        raise ValueError("sites.csv must include at least one store")
    return data


def audit_sample(data, scenario):
    orders, sites, fleet = (data[name] for name in ("orders", "sites", "fleet"))
    store_ids = sites.loc[sites.site_type.eq("store"), "site_id"]
    checks = {
        "unique orders": (orders.order_id.nunique(), 120),
        "items": (orders.item_count.sum(), 4007),
        "totes": (orders.tote_count.sum(), 305),
        "zones": (orders.zone_id.nunique(), 5),
        "sites": (len(sites), 4),
        "stores": (len(store_ids), 3),
        "HUB01 hub": (int((sites.site_id.eq("HUB01") & sites.site_type.eq("hub")).sum()), 1),
        "vehicles": (len(fleet), 11),
        "store vehicles": (fleet.site_id.isin(store_ids).sum(), 6),
        "orders with 120-minute windows": (
            (orders.window_end_minute - orders.window_start_minute).eq(120).sum(), 120
        ),
        "scenario orders": (scenario.daily_order_count, 120),
        "scenario window minutes": (scenario.window_minutes, 120),
        "target percent": (scenario.minimum_on_time_pct, 95),
    }
    mismatches = [f"{key}: found {actual}, expected {expected}"
                  for key, (actual, expected) in checks.items() if actual != expected]
    if mismatches:
        raise ValueError("Sample audit mismatch: " + "; ".join(mismatches))


def haversine(origin, destination):
    lat_a, lat_b = radians(origin.latitude), radians(destination.latitude)
    d_lon = radians(destination.longitude - origin.longitude)
    a = sin((lat_b - lat_a) / 2)**2 + cos(lat_a) * cos(lat_b) * sin(d_lon / 2)**2
    return 3958.7613 * 2 * asin(sqrt(min(1, a)))


def plan_picking(orders, stores):
    picker_times = {s.site_id: [s.open_minute] * int(s.pickers_on_shift) for s in stores}
    assignments, ready = {}, {}
    for order in sorted(orders, key=lambda o: (o.order_minute, o.order_id)):
        site = min(stores, key=lambda s: (haversine(s, order), s.site_id))
        assignments[order.order_id] = site.site_id
        slots = picker_times[site.site_id]
        if slots:
            picker = min(range(len(slots)), key=slots.__getitem__)
            start = max(slots[picker], order.order_minute)
            finish = start + ceil(order.item_count * 60 / site.picks_per_worker_hour)
            if start < site.close_minute and finish <= site.close_minute:
                slots[picker] = finish
                ready[order.order_id] = finish
            else:
                # Keep a FIFO backlog when the next order cannot finish today.
                picker_times[site.site_id] = []
    return assignments, ready


def drive_minutes(miles):
    return ceil(miles * 60 / SPEED_MPH)


def evaluate_trip(site, vehicle, route, load_start):
    if sum(order.tote_count for order in route) > vehicle.capacity_totes:
        return None
    clock = load_start + LOAD
    previous = site
    events, legs = [], []
    for order in route:
        miles = ROAD_FACTOR * haversine(previous, order)
        arrival = clock + drive_minutes(miles)
        start = max(arrival, order.window_start_minute)
        clock = start + HANDOFF
        if clock > order.window_end_minute:
            return None
        events.append((arrival, start, clock))
        legs.append(miles)
        previous = order
    miles = ROAD_FACTOR * haversine(previous, site)
    return_time = clock + drive_minutes(miles)
    if return_time > min(vehicle.shift_end_minute, site.close_minute):
        return None
    return return_time, fsum([*legs, miles]), events


def exception_reason(order, site, vehicles, ready, solo_checks, idle_checks):
    if ready is None:
        return "not_picked_within_store_hours"
    if not vehicles:
        return "no_vehicle_assigned_to_store"
    if order.tote_count > max(v.capacity_totes for v in vehicles):
        return "exceeds_store_vehicle_tote_capacity"
    if idle_checks:
        return "greedy_batch_omission"
    if solo_checks:
        return "vehicles_busy_at_feasible_checks"
    if ready + LOAD + drive_minutes(ROAD_FACTOR * haversine(site, order)) + HANDOFF > order.window_end_minute:
        return "picked_too_late_for_window"
    return "no_feasible_single_order_dispatch_check"


def run_baseline(data, scenario):
    orders = list(data["orders"].itertuples(index=False))
    stores = {s.site_id: s for s in data["sites"].itertuples(index=False) if s.site_type == "store"}
    vehicles = [v for v in data["fleet"].sort_values("vehicle_id").itertuples(index=False)
                if v.site_id in stores]
    vehicles_by_site = defaultdict(list)
    for vehicle in vehicles:
        vehicles_by_site[vehicle.site_id].append(vehicle)
    assignments, ready = plan_picking(orders, stores.values())
    queues = defaultdict(list)
    for order in sorted(orders, key=lambda o: (o.window_end_minute, o.order_id)):
        queues[assignments[order.order_id]].append(order)

    available = {v.vehicle_id: v.shift_start_minute for v in vehicles}
    sequences = defaultdict(int)
    scheduled, solo_checks, idle_checks, trips = {}, set(), set(), []
    for check in range(0, max(s.close_minute for s in stores.values()), GRID):
        for vehicle in vehicles:
            site = stores[vehicle.site_id]
            if not max(site.open_minute, vehicle.shift_start_minute) <= check < min(
                site.close_minute, vehicle.shift_end_minute
            ):
                continue
            candidates = [
                o for o in queues[site.site_id]
                if o.order_id not in scheduled and ready.get(o.order_id, float("inf")) <= check
                and o.window_end_minute >= check
            ]
            idle = available[vehicle.vehicle_id] <= check
            for order in candidates:
                if evaluate_trip(site, vehicle, [order], check) is not None:
                    solo_checks.add(order.order_id)
                    if idle:
                        idle_checks.add(order.order_id)
            if not idle:
                continue

            route = []
            for order in candidates:
                trial = evaluate_trip(site, vehicle, [*route, order], check)
                if trial is not None:
                    route.append(order)
                    accepted = trial
            if not route:
                continue
            return_time, miles, events = accepted
            available[vehicle.vehicle_id] = return_time
            sequences[vehicle.vehicle_id] += 1
            sequence = sequences[vehicle.vehicle_id]
            trip_id = f"{vehicle.vehicle_id}-{sequence:03d}"
            trips.append((site.site_id, vehicle.vehicle_id, trip_id, sequence,
                          "|".join(o.order_id for o in route), check, check + LOAD, return_time,
                          sum(o.tote_count for o in route), vehicle.capacity_totes, miles))
            for order, event in zip(route, events):
                scheduled[order.order_id] = (vehicle.vehicle_id, trip_id, *event, "on_time", "")

    order_results = []
    for order in orders:
        oid = order.order_id
        sid = assignments[oid]
        event = scheduled.get(oid)
        if event is None:
            reason = exception_reason(order, stores[sid], vehicles_by_site[sid],
                                      ready.get(oid), oid in solo_checks, oid in idle_checks)
            event = (None, None, None, None, None, "unserved", reason)
        order_results.append((*order, sid, ready.get(oid), *event))
    order_frame = pd.DataFrame(order_results, columns=[
        *COLS["orders"].split(), "site_id", *EVENT_COLS,
    ])
    for column in ("picked_ready_minute", "arrival_minute", "handoff_start_minute", "handoff_finish_minute"):
        order_frame[column] = order_frame[column].astype("Int64")
    trip_frame = pd.DataFrame(trips, columns=TRIP_COLS)
    return order_frame, trip_frame, summarize(orders, scheduled, trip_frame, stores.values(), vehicles, scenario)


def summarize(orders, scheduled, trips, stores, vehicles, scenario):
    delivered = len(scheduled)
    count = len(orders)
    required = ceil(Decimal(str(scenario.minimum_on_time_pct)) * count / 100)
    driver_cost = fsum((v.shift_end_minute - v.shift_start_minute) * v.driver_wage_per_hour / 60
                       for v in vehicles)
    picker_cost = fsum((s.close_minute - s.open_minute) * s.pickers_on_shift * s.picker_wage_per_hour / 60
                       for s in stores)
    fixed_cost = fsum(s.incremental_fixed_cost_per_day for s in stores)
    rates = {v.vehicle_id: v.vehicle_cost_per_mile for v in vehicles}
    mileage_cost = fsum(t.estimated_miles * rates[t.vehicle_id] for t in trips.itertuples(index=False))
    total = fsum((driver_cost, picker_cost, fixed_cost, mileage_cost))
    return pd.DataFrame([dict(
        scenario_id=scenario.scenario_id, total_orders=count, on_time_orders=delivered,
        late_orders=0, unserved_orders=count - delivered, on_time_pct=100 * delivered / count if count else None,
        target_on_time_pct=scenario.minimum_on_time_pct, required_on_time_count=required,
        target_result=("pass" if delivered >= required else "fail") if count else "not_applicable",
        trips=len(trips), estimated_miles=fsum(trips.estimated_miles), driver_wages=driver_cost,
        picker_wages=picker_cost, store_fixed_cost=fixed_cost, vehicle_mileage_cost=mileage_cost,
        total_cost=total, cost_per_delivered_order=total / delivered if delivered else None,
    )])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--scenario-id", default=BASE)
    parser.add_argument("--audit-sample", action="store_true")
    args = parser.parse_args()
    try:
        data = read_inputs(args.input_dir)
        matches = data["scenarios"].loc[lambda df: df.scenario_id.eq(args.scenario_id)]
        if matches.empty:
            raise ValueError(f"Scenario {args.scenario_id!r} missing from scenarios.csv")
        scenario = next(matches.itertuples(index=False))
        if args.audit_sample:
            if args.scenario_id != BASE:
                raise ValueError(f"Sample audit requires {BASE}")
            audit_sample(data, scenario)
        outputs = run_baseline(data, scenario)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        filenames = ("order_results.csv", "trip_results.csv", "baseline_summary.csv")
        for name, frame in zip(filenames, outputs):
            frame.to_csv(args.output_dir / name, index=False, float_format="%.10f")
    except (ValueError, OSError) as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    main()
