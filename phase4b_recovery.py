"""Inspect saved base-day misses and solve a bounded, retention-constrained replan."""
from collections import Counter, defaultdict

from ortools.sat.python import cp_model

import baseline
from phase3_optimizer import COST_SCALE, courier_options, generate_trips


def overlap(a, b):
    return a.vehicle_id == b.vehicle_id and a.load < b.end and b.load < a.end


def choose_recovery(trips, pickups, required, target, fixed_trips, fixed_pickups, vehicles, seconds, seed):
    """Minimize variable cost subject to retention and an explicit service floor."""
    model = cp_model.CpModel()
    trip_flags = [model.new_bool_var(f"trip_{i}") for i in range(len(trips))]
    pickup_flags = [model.new_bool_var(f"pickup_{i}") for i in range(len(pickups))]
    by_order, by_slot, by_block = defaultdict(list), defaultdict(list), defaultdict(list)
    block_limits = Counter(p.block for p in fixed_pickups.values())
    cost = []
    for trip, flag in zip(trips, trip_flags):
        for oid in trip.stop_ids:
            by_order[oid].append(flag)
        for minute in range(trip.load, trip.end, baseline.GRID):
            by_slot[trip.vehicle_id, minute].append(flag)
        if any(overlap(trip, fixed) for fixed in fixed_trips):
            model.add(flag == 0)
        cost.append(round(trip.miles * vehicles[trip.vehicle_id].vehicle_cost_per_mile * COST_SCALE) * flag)
    for pickup, flag in zip(pickups, pickup_flags):
        by_order[pickup.order_id].append(flag)
        by_block[pickup.block].append(flag)
        cost.append(round(pickup.fee * COST_SCALE) * flag)
    capacity = {p.block: p.capacity for p in pickups}
    for block, flags in by_block.items():
        model.add(sum(flags) <= capacity[block] - block_limits[block])
    for flags in by_slot.values():
        model.add_at_most_one(flags)
    for oid in sorted(set(by_order) | required):
        flags = by_order[oid]
        if oid in required:
            model.add(sum(flags) == 1)
        else:
            model.add_at_most_one(flags)
    model.add(sum(len(t.stop_ids) * flag for t, flag in zip(trips, trip_flags)) + sum(pickup_flags) >= target)
    model.minimize(sum(cost))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.random_seed = seed
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return solver.status_name(status), None
    return solver.status_name(status), (
        [*fixed_trips, *(t for t, flag in zip(trips, trip_flags) if solver.value(flag))],
        {**fixed_pickups, **{p.order_id: p for p, flag in zip(pickups, pickup_flags) if solver.value(flag)}},
    )


def pickup_intervals(order, site, ready, rates):
    """Yield eligible inclusive integer pickup subintervals by rate block."""
    for option in courier_options(order, site, ready, rates):
        rate = next(r for r in rates if (r.zone_id, r.block_start_minute) == option.block)
        end = min(site.close_minute - 1, rate.block_end_minute - 1,
                  order.window_end_minute - rate.pickup_to_delivery_minutes)
        if order.zone_id == "S55" and option.minute < 960 <= end:
            yield option, option.minute, 959
            if end >= 1140:
                yield option, 1140, end
        else:
            yield option, option.minute, end


def audit_in_house(order, site, ready, vehicles, saved, orders):
    if ready is None:
        return 0, 0, 0, "Picking did not finish within site hours"
    solo, idle, insertions = 0, 0, 0
    for vehicle in vehicles:
        vehicle_trips = [t for t in saved if t.vehicle_id == vehicle.vehicle_id]
        start = max(ready, site.open_minute, vehicle.shift_start_minute)
        first_check = ((start + baseline.GRID - 1) // baseline.GRID) * baseline.GRID
        for load in range(first_check, min(site.close_minute, vehicle.shift_end_minute), baseline.GRID):
            trial = baseline.evaluate_trip(site, vehicle, [order], load)
            if trial is not None:
                solo += 1
                if all(t.end <= load or trial[0] <= t.load for t in vehicle_trips):
                    idle += 1
        for trip in vehicle_trips:
            if trip.load < ready:
                continue
            route = [orders[oid] for oid in trip.stop_ids]
            for index in range(len(route) + 1):
                extended = [*route[:index], order, *route[index:]]
                trial = baseline.evaluate_trip(site, vehicle, extended, trip.load)
                if trial is not None and all(
                    other == trip or other.end <= trip.load or trial[0] <= other.load for other in vehicle_trips
                ):
                    insertions += 1
    if idle or insertions:
        reason = "Fixed-trip audit found a feasible solo dispatch or insertion"
    elif solo:
        reason = "Every feasible solo dispatch overlaps a saved trip; no feasible fixed-order insertion"
    else:
        reason = "No ready solo dispatch satisfies the grid, delivery deadline and shift/site return"
    return solo, idle, insertions, reason


def local_candidates(missed, saved, pickups, orders, sites, vehicles, assignment, ready, rates, beam, stops):
    affected = {assignment[oid] for oid in missed}
    earliest = min(ready[oid] for oid in missed if oid in ready)
    cutoff = max(0, ((earliest - 120) // baseline.GRID) * baseline.GRID)
    mutable_trips = [t for t in saved if vehicles[t.vehicle_id].site_id in affected and t.load >= cutoff]
    fixed_trips = [t for t in saved if t not in mutable_trips]
    fixed_pickups = {oid: p for oid, p in pickups.items() if assignment[oid] not in affected or p.minute < cutoff}
    required = {oid for t in mutable_trips for oid in t.stop_ids} | (pickups.keys() - fixed_pickups.keys())
    eligible = required | missed
    trips = list(mutable_trips)
    for sid in sorted(affected):
        trips.extend(t for t in generate_trips(
            sites[sid], [o for oid, o in orders.items() if oid in eligible and assignment[oid] == sid],
            [v for v in vehicles.values() if v.site_id == sid], ready, beam, stops
        ) if t.load >= cutoff and not any(overlap(t, fixed) for fixed in fixed_trips))
    options = [p for oid, order in orders.items() if oid in eligible and oid in ready
               for p in courier_options(order, sites[assignment[oid]], max(ready[oid], cutoff), rates)]
    return (list(dict.fromkeys(trips)), options, required, fixed_trips, fixed_pickups,
            cutoff, affected)
