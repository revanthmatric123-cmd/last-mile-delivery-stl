from types import SimpleNamespace as Record

import pandas as pd
import pytest

import baseline
from phase3 import export_plan
from phase3_audit import AuditError, as_lookup, verify_plan
from phase3_optimizer import Trip, courier_options, select_couriers, select_trips


def inputs():
    def frame(name, rows):
        return pd.DataFrame(rows, columns=baseline.COLS[name].split())

    return {
        "orders": frame("orders", [
            ("A", "S55", 38.6, -90.2, 0, 50, 60, 1, 1),
            ("B", "S55", 38.6, -90.2, 0, 65, 100, 1, 1),
        ]),
        "sites": frame("sites", [("S", "store", 38.6, -90.2, 0, 300, 60, 1, 10, 20)]),
        "fleet": frame("fleet", [("V", "S", 0, 300, 1, 12, 0.5)]),
    }


def test_timed_trip_selection_allows_reload_and_rejects_overlap():
    fleet = as_lookup(inputs()["fleet"], "vehicle_id")
    first = Trip("V", 15, ("A",), 60, 0)
    overlapping = Trip("V", 45, ("B",), 75, 0)
    reload = Trip("V", 60, ("B",), 85, 0)
    chosen, status, _ = select_trips([first, overlapping, reload], fleet, 2, 7)
    assert status == "OPTIMAL_CANDIDATES"
    assert set(chosen) == {first, reload}


def test_export_audit_recomputes_exact_handoff_and_rejects_overlapping_trips():
    data = inputs()
    orders = as_lookup(data["orders"], "order_id")
    sites = as_lookup(data["sites"], "site_id")
    fleet = as_lookup(data["fleet"], "vehicle_id")
    assignment, ready = baseline.plan_picking(orders.values(), sites.values())
    args = orders, sites, fleet, assignment, ready, set(orders)
    scenario = Record(minimum_on_time_pct=95)
    first = Trip("V", 15, ("A",), 60, 0)
    reload = Trip("V", 60, ("B",), 85, 0)
    placed, trips = export_plan("store_only", [first, reload], *args)
    first_order = placed.iloc[0]
    assert (first_order.arrival_minute, first_order.handoff_start_minute,
            first_order.handoff_finish_minute) == (30, 50, 60)
    assert verify_plan(data, placed, trips, scenario)["on_time_orders"] == 2

    overlap = Trip("V", 45, ("B",), 75, 0)
    placed, trips = export_plan("store_only", [first, overlap], *args)
    with pytest.raises(AuditError, match="Overlapping trips"):
        verify_plan(data, placed, trips, scenario)


def rate(start, end, fee=5, capacity=1):
    return Record(zone_id="S55", block_start_minute=start, block_end_minute=end,
                  fee_per_order=fee, max_orders_per_block=capacity, pickup_to_delivery_minutes=20)


def test_courier_capacity_is_shared_across_pickup_stores_and_fees_break_ties():
    stores = [Record(open_minute=800, close_minute=1250), Record(open_minute=820, close_minute=1260)]
    rates = [rate(840, 960), rate(1140, 1260, 9), rate(1260, 1320)]
    orders = [Record(order_id=oid, zone_id="S55", window_start_minute=900, window_end_minute=end)
              for oid, end in [("A", 1020), ("B", 1200)]]
    eligible = [option for order, site in zip(orders, stores) for option in courier_options(order, site, 850, rates)]
    assigned, status = select_couriers(eligible, 2, 7)
    assert status == "OPTIMAL"
    assert assigned["A"].block == ("S55", 840)
    assert assigned["B"].block == ("S55", 1140)
    only_early, _ = select_couriers([p for p in eligible if p.block[1] == 840], 2, 7)
    assert len(only_early) == 1
    cheaper, _ = select_couriers([p for p in eligible if p.order_id == "B"], 2, 7)
    assert cheaper["B"].fee == 5


def test_s55_blackout_start_is_excluded_end_is_included():
    # A synthetic block spans the gap to exercise the policy independently
    # from the missing 16:00–19:00 row in the supplied rates.
    store = Record(open_minute=800, close_minute=1250)
    rates = [rate(840, 1260)]
    order = Record(order_id="A", zone_id="S55", window_start_minute=970, window_end_minute=1170)
    before = list(courier_options(order, store, 959, rates))
    assert (before[0].minute, before[0].delivery) == (959, 979)
    at_start = list(courier_options(order, store, 960, rates))
    at_end = list(courier_options(order, store, 1140, rates))
    assert at_start == at_end
    assert at_end[0].minute == 1140
    order.window_end_minute = 1159
    assert list(courier_options(order, store, 960, rates)) == []
    assert list(courier_options(order, store, 959, [])) == []
