"""Verify exported records against source inputs without using the planner."""
from collections import Counter, defaultdict
from decimal import Decimal
from math import atan2, ceil, cos, fsum, isclose, radians, sin, sqrt

import pandas as pd


class AuditError(ValueError):
    pass


def require(condition, check):
    if not condition:
        raise AuditError(check)


def road_miles(a, b):
    lat_a, lat_b = radians(a.latitude), radians(b.latitude)
    lat_delta = radians(b.latitude - a.latitude)
    lon_delta = radians(b.longitude - a.longitude)
    h = min(1, sin(lat_delta / 2)**2 + cos(lat_a) * cos(lat_b) * sin(lon_delta / 2)**2)
    return 1.25 * 3958.7613 * 2 * atan2(sqrt(h), sqrt(1 - h))


def as_lookup(frame, key):
    return {getattr(row, key): row for row in frame.itertuples(index=False)}


def verify_sample(data, scenario):
    orders, sites, fleet = (data[name] for name in ("orders", "sites", "fleet"))
    require(len(orders) == orders.order_id.nunique() == 120, "120 unique source orders")
    require((orders.item_count.sum(), orders.tote_count.sum()) == (4007, 305), "Source item and tote totals")
    require(orders.zone_id.nunique() == 5, "Five source zones")
    require((orders.window_end_minute - orders.window_start_minute).eq(120).all(), "120-minute source windows")
    require(sites.site_type.value_counts().to_dict() == {"store": 3, "hub": 1}, "Three stores and one hub")
    require(sites.loc[sites.site_type.eq("hub"), "site_id"].tolist() == ["HUB01"], "HUB01 operating site")
    site_types = fleet.site_id.map(sites.set_index("site_id").site_type)
    require(fleet.vehicle_id.nunique() == len(fleet) == 11
            and site_types.value_counts().to_dict() == {"store": 6, "hub": 5}, "Six store and five hub vehicles")
    require((scenario.daily_order_count, scenario.window_minutes, scenario.minimum_on_time_pct) == (120, 120, 95),
            "Base scenario metadata")


def expected_picking(orders, sites, hub, *, hub_id="HUB01"):
    assignment, ready = {}, {}
    pickers = {sid: [(site.open_minute, worker) for worker in range(site.pickers_on_shift)]
               for sid, site in sites.items()}
    closed = set()
    for order in sorted(orders.values(), key=lambda o: (o.order_minute, o.order_id)):
        sid = hub_id if hub else min(sites, key=lambda s: (road_miles(order, sites[s]), s))
        site = sites[sid]
        assignment[order.order_id] = sid
        if sid in closed or not pickers[sid]:
            continue
        slot = min(pickers[sid])
        start = max(slot[0], order.order_minute)
        end = start + ceil(60 * order.item_count / site.picks_per_worker_hour)
        if start >= site.close_minute or end > site.close_minute:
            closed.add(sid)
        else:
            pickers[sid].remove(slot)
            pickers[sid].append((end, slot[1]))
            ready[order.order_id] = end
    return assignment, ready


def verify_plan(data, order_frame, trip_frame, scenario, *, hub=False, rates=None, baseline=False, hub_id="HUB01"):
    source = as_lookup(data["orders"], "order_id")
    sites = {s.site_id: s for s in data["sites"].itertuples(index=False)
             if (s.site_id == hub_id if hub else s.site_type == "store")}
    fleet = {v.vehicle_id: v for v in data["fleet"].itertuples(index=False) if v.site_id in sites}
    output = as_lookup(order_frame, "order_id")
    require(len(output) == len(order_frame) and set(output) == set(source), "Order IDs and uniqueness")
    assignment, ready = expected_picking(source, sites, hub, hub_id=hub_id)
    for oid, row in output.items():
        require(all(getattr(row, field) == getattr(source[oid], field)
                    for field in ("zone_id", "item_count", "tote_count",
                                  "order_minute", "window_start_minute", "window_end_minute")),
                f"Original order fields: {oid}")
        require(row.site_id == assignment[oid], f"Site assignment: {oid}")
        actual = row.picked_ready_minute
        require((pd.notna(actual) and actual == ready[oid]) if oid in ready else pd.isna(actual),
                f"Picking queue: {oid}")

    require(trip_frame.notna().all().all() and trip_frame.trip_id.is_unique,
            "Complete trip records and unique trip IDs")
    seen, miles, mileage_cost = {}, [], []
    for vehicle_id, trips in trip_frame.groupby("vehicle_id"):
        require(vehicle_id in fleet, f"Eligible vehicle: {vehicle_id}")
        vehicle = fleet[vehicle_id]
        site = sites[vehicle.site_id]
        previous_return = vehicle.shift_start_minute
        for sequence, trip in enumerate(trips.sort_values("load_start_minute").itertuples(index=False), 1):
            label = trip.trip_id
            require(trip.site_id == vehicle.site_id and trip.trip_sequence == sequence,
                    f"Vehicle home site and trip sequence: {label}")
            require(trip.load_start_minute % 15 == 0
                    and trip.load_start_minute >= max(site.open_minute, previous_return),
                    f"Overlapping trips or ineligible load check: {label}")
            require(trip.departure_minute == trip.load_start_minute + 15, f"Load duration: {label}")
            stops = trip.stop_ids.split("|")
            require(all(oid in source for oid in stops), f"Known stop IDs: {label}")
            used = sum(source[oid].tote_count for oid in stops)
            require(used == trip.used_totes and used <= vehicle.capacity_totes == trip.capacity_totes,
                    f"Tote capacity: {label}")
            time, origin, legs = trip.departure_minute, site, []
            for oid in stops:
                row, order = output[oid], source[oid]
                require(oid not in seen and row.trip_id == label and row.vehicle_id == vehicle_id
                        and row.site_id == site.site_id, f"Trip/order linkage: {oid}")
                require(oid in ready and ready[oid] <= trip.load_start_minute, f"Ready before load: {oid}")
                miles_leg = road_miles(origin, order)
                arrival = time + ceil(miles_leg * 60 / 25)
                start = max(arrival, order.window_start_minute)
                time = start + 10
                require((row.arrival_minute, row.handoff_start_minute, row.handoff_finish_minute)
                        == (arrival, start, time), f"Arrival, waiting, and handoff: {oid}")
                seen[oid] = ("in_house", time)
                origin = order
                legs.append(miles_leg)
            back = road_miles(origin, site)
            previous_return = time + ceil(back * 60 / 25)
            require(previous_return == trip.return_minute <= min(site.close_minute, vehicle.shift_end_minute),
                    f"Return leg, shift and site hours: {label}")
            distance = fsum([*legs, back])
            require(isclose(distance, trip.estimated_miles, abs_tol=1e-8), f"Road miles: {label}")
            miles.append(distance)
            mileage_cost.append(distance * vehicle.vehicle_cost_per_mile)

    by_block = Counter()
    fees = []
    if rates is not None:
        rate_by_block = {(r.zone_id, r.block_start_minute): r for r in rates.itertuples(index=False)}
        for oid, row in output.items():
            if row.mode != "courier":
                continue
            key = (row.zone_id, row.courier_block_start_minute)
            require(oid not in seen and key in rate_by_block and oid in ready,
                    f"Courier order uniqueness, block and readiness: {oid}")
            rate, pickup = rate_by_block[key], row.courier_pickup_minute
            site = sites[row.site_id]
            require(site.open_minute <= pickup < site.close_minute and pickup >= ready[oid]
                    and rate.block_start_minute <= pickup < rate.block_end_minute
                    and (row.zone_id != "S55" or not 960 <= pickup < 1140), f"Courier pickup: {oid}")
            finish = pickup + rate.pickup_to_delivery_minutes
            require(finish == row.courier_delivery_minute
                    and rate.block_end_minute == row.courier_block_end_minute
                    and rate.fee_per_order == row.courier_fee, f"Courier duration, block and fee: {oid}")
            require(row.window_start_minute <= finish <= row.window_end_minute, f"Courier window: {oid}")
            by_block[key] += 1
            require(by_block[key] <= rate.max_orders_per_block, f"Shared courier capacity: {key}")
            fees.append(rate.fee_per_order)
            seen[oid] = ("courier", finish)

    counts = Counter()
    for oid, row in output.items():
        mode, finish = seen.get(oid, ("", None))
        status = "unserved"
        if finish is not None:
            require(finish >= row.window_start_minute, f"Completion before window: {oid}")
            status = "on_time" if finish <= row.window_end_minute else "late"
        require(row.status == status, f"Reported status: {oid}")
        counts[status] += 1
        if mode != "in_house":
            require(all(pd.isna(getattr(row, field)) for field in (
                "vehicle_id", "trip_id", "arrival_minute", "handoff_start_minute", "handoff_finish_minute"
            )), f"Unexpected in-house assignment or timestamp: {oid}")
        if not baseline:
            reported_mode = "" if pd.isna(row.mode) else row.mode
            require(reported_mode == mode, f"Delivery mode: {oid}")
            if mode != "courier":
                require(all(pd.isna(getattr(row, field)) for field in (
                    "courier_pickup_minute", "courier_block_start_minute", "courier_block_end_minute",
                    "courier_fee", "courier_delivery_minute"
                )), f"Unexpected courier assignment or timestamp: {oid}")
        if status == "unserved":
            require(pd.notna(row.exception_reason) and bool(row.exception_reason), f"Missing exception: {oid}")

    require(counts["late"] == 0, "Late delivery on an on-time-only plan")
    required = ceil(Decimal(str(scenario.minimum_on_time_pct)) * len(source) / 100)
    driver = fsum((v.shift_end_minute - v.shift_start_minute) * v.driver_wage_per_hour / 60
                  for v in fleet.values())
    picker = fsum((s.close_minute - s.open_minute) * s.pickers_on_shift * s.picker_wage_per_hour / 60
                  for s in sites.values())
    fixed = fsum(s.incremental_fixed_cost_per_day for s in sites.values())
    vehicle_cost, courier = fsum(mileage_cost), fsum(fees)
    total = fsum((driver, picker, fixed, vehicle_cost, courier))
    return dict(
        total_orders=len(source), on_time_orders=counts["on_time"], late_orders=counts["late"],
        unserved_orders=counts["unserved"], on_time_pct=100 * counts["on_time"] / len(source),
        target_on_time_pct=scenario.minimum_on_time_pct, required_on_time_count=required,
        gap_to_target=max(0, required - counts["on_time"]),
        target_result="pass" if counts["on_time"] >= required else "fail",
        trips=len(trip_frame), courier_orders=sum(by_block.values()), estimated_miles=fsum(miles),
        driver_wages=driver, picker_wages=picker, store_fixed_cost=0 if hub else fixed,
        hub_fixed_cost=fixed if hub else 0, vehicle_mileage_cost=vehicle_cost,
        courier_fees=courier, total_cost=total,
        cost_per_delivered_order=total / len(seen) if seen else None,
    )


def verify_summary(metrics, summary):
    for key, observed in summary.items():
        if key not in metrics:
            continue
        expected = metrics[key]
        if expected is None:
            equal = pd.isna(observed)
        elif isinstance(expected, (int, float)):
            equal = isclose(expected, observed, abs_tol=1e-8)
        else:
            equal = expected == observed
        require(equal, f"Baseline summary reconciliation: {key}")
