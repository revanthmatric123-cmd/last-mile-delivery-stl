"""Generate bounded route candidates and select timed trips with CP-SAT."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import ceil, fsum

from ortools.sat.python import cp_model

from baseline import GRID, HANDOFF, LOAD, ROAD_FACTOR, drive_minutes, haversine

COST_SCALE = 1_000_000


@dataclass(frozen=True)
class Trip:
    vehicle_id: str
    load: int
    stop_ids: tuple
    end: int
    miles: float


@dataclass(frozen=True)
class Route:
    stops: tuple
    totes: int
    finish: int
    outbound_miles: float
    returned: int
    round_trip_miles: float


@dataclass(frozen=True)
class Pickup:
    order_id: str
    block: tuple
    block_end: int
    minute: int
    delivery: int
    fee: float
    capacity: int


def generate_trips(site, orders, vehicles, ready, beam_width, max_stops):
    points = {None: site, **{o.order_id: o for o in orders}}
    legs = {(point, point): (0, 0.0) for point in points}
    for a, b in combinations(points, 2):
        miles = ROAD_FACTOR * haversine(points[a], points[b])
        legs[a, b] = legs[b, a] = (drive_minutes(miles), miles)

    first = ceil(site.open_minute / GRID) * GRID
    for load in range(first, site.close_minute, GRID):
        active = [v for v in vehicles if v.shift_start_minute <= load
                  and load + LOAD <= min(v.shift_end_minute, site.close_minute)]
        if not active:
            continue
        eligible = [o for o in orders if o.order_id in ready and ready[o.order_id] <= load
                    and o.window_end_minute >= load + LOAD + HANDOFF]
        frontier = [Route((), 0, load + LOAD, 0, load, 0)]
        for depth in range(1, max_stops + 1):
            # For the same order set and final stop, keep alternatives when
            # one is earlier but the other is shorter.
            groups = defaultdict(list)
            for route in frontier:
                previous = route.stops[-1] if route.stops else None
                for order in eligible:
                    oid = order.order_id
                    if oid in route.stops:
                        continue
                    travel, miles = legs[previous, oid]
                    finish = max(route.finish + travel, order.window_start_minute) + HANDOFF
                    if finish > order.window_end_minute:
                        continue
                    back, return_miles = legs[oid, None]
                    end, totes = finish + back, route.totes + order.tote_count
                    if not any(totes <= v.capacity_totes and end <= min(site.close_minute, v.shift_end_minute)
                               for v in active):
                        continue
                    stops = (*route.stops, oid)
                    subtotal = route.outbound_miles + miles
                    proposed = Route(stops, totes, finish, subtotal, end, subtotal + return_miles)
                    key = (frozenset(stops), oid)
                    alternatives = groups[key]
                    if any(r.finish <= finish and r.outbound_miles <= subtotal for r in alternatives):
                        continue
                    groups[key] = [r for r in alternatives if not (
                        finish <= r.finish and subtotal <= r.outbound_miles
                    )] + [proposed]

            routes = [route for alternatives in groups.values() for route in alternatives]
            if not routes:
                break
            # Retain different order sets and avoid favoring only short
            # central routes or only routes with early return times.
            by_time = sorted(routes, key=lambda r: (r.returned, r.round_trip_miles, r.stops))
            by_miles = sorted(routes, key=lambda r: (r.round_trip_miles, r.returned, r.stops))
            if depth == 1:
                frontier = by_time
            else:
                frontier = list(dict.fromkeys(
                    route for pair in zip(by_time[:beam_width], by_miles[:beam_width]) for route in pair
                ))[:beam_width]
            for route in frontier:
                for v in active:
                    if route.totes <= v.capacity_totes and route.returned <= v.shift_end_minute:
                        yield Trip(v.vehicle_id, load, route.stops, route.returned, route.round_trip_miles)


def solve_selection(model, flags, counts, costs, seconds, seed):
    # The maximum total scaled cost bounds the entire secondary objective.
    priority = 1 + sum(costs)
    model.maximize(sum((size * priority - cost) * flag
                       for size, cost, flag in zip(counts, costs, flags)))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.random_seed = seed
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    chosen = [i for i, var in enumerate(flags) if solver.value(var)] if status in (
        cp_model.OPTIMAL, cp_model.FEASIBLE
    ) else []
    return solver.status_name(status), chosen


def select_trips(candidates, fleet, seconds, seed, fallback=()):
    candidates = list(dict.fromkeys([*fallback, *candidates]))
    model = cp_model.CpModel()
    flags = [model.new_bool_var(f"trip_{i}") for i in range(len(candidates))]
    by_slot, by_order = defaultdict(list), defaultdict(list)
    for trip, flag in zip(candidates, flags):
        # For fixed grid-aligned starts, every overlap contains the later
        # load start. A clique per occupied grid minute is exact.
        for minute in range(trip.load, trip.end, GRID):
            by_slot[trip.vehicle_id, minute].append(flag)
        for oid in trip.stop_ids:
            by_order[oid].append(flag)
    for occupied in by_slot.values():
        model.add_at_most_one(occupied)
    for options in by_order.values():
        model.add_at_most_one(options)

    sizes = [len(trip.stop_ids) for trip in candidates]
    incumbent_count = sum(len(trip.stop_ids) for trip in fallback)
    if fallback:
        model.add(sum(size * flag for size, flag in zip(sizes, flags)) >= incumbent_count)
        hint = set(fallback)
        for trip, flag in zip(candidates, flags):
            model.add_hint(flag, int(trip in hint))

    def cost(trip):
        return trip.miles * fleet[trip.vehicle_id].vehicle_cost_per_mile

    status, indices = solve_selection(model, flags, sizes,
                                      [round(cost(t) * COST_SCALE) for t in candidates], seconds, seed)
    if status not in ("OPTIMAL", "FEASIBLE", "UNKNOWN"):
        raise ValueError(f"Trip selection failed: {status}")
    selected = [candidates[i] for i in indices]
    # Compare against the incumbent with unrounded costs as a final guard.
    best = (sum(len(t.stop_ids) for t in selected), -fsum(map(cost, selected)))
    incumbent = (incumbent_count, -fsum(map(cost, fallback)))
    if best < incumbent or status == "UNKNOWN":
        return list(fallback), f"{status}_FALLBACK", len(candidates)
    return selected, f"{status}_CANDIDATES", len(candidates)


def courier_options(order, site, ready, rates):
    if ready is None:
        return
    for rate in rates:
        if rate.zone_id != order.zone_id or rate.max_orders_per_block == 0:
            continue
        duration = rate.pickup_to_delivery_minutes
        first = max(ready, site.open_minute, rate.block_start_minute, order.window_start_minute - duration)
        last = min(site.close_minute - 1, rate.block_end_minute - 1, order.window_end_minute - duration)
        if order.zone_id == "S55" and 960 <= first < 1140:
            first = 1140
        if first <= last:
            yield Pickup(order.order_id, (order.zone_id, rate.block_start_minute), rate.block_end_minute,
                         first, first + duration, rate.fee_per_order, rate.max_orders_per_block)


def select_couriers(options, seconds, seed):
    model = cp_model.CpModel()
    flags = [model.new_bool_var(f"pickup_{i}") for i in range(len(options))]
    by_order, by_block, capacity = defaultdict(list), defaultdict(list), {}
    for pickup, flag in zip(options, flags):
        by_order[pickup.order_id].append(flag)
        by_block[pickup.block].append(flag)
        capacity[pickup.block] = pickup.capacity
    for assignments in by_order.values():
        model.add_at_most_one(assignments)
    for block, assignments in by_block.items():
        model.add(sum(assignments) <= capacity[block])

    status, indices = solve_selection(model, flags, [1] * len(options),
                                      [round(p.fee * COST_SCALE) for p in options], seconds, seed)
    if status not in ("FEASIBLE", "OPTIMAL", "UNKNOWN"):
        raise ValueError(f"Courier selection failed: {status}")
    return {options[i].order_id: options[i] for i in indices}, status
