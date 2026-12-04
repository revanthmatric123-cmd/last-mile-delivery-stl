from math import ceil
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from baseline import COLS, haversine, run_baseline

ROOT = Path(__file__).resolve().parents[1]
FILES = ("order_results.csv", "trip_results.csv", "baseline_summary.csv")


def small_day(order_rows):
    data = {
        "orders": pd.DataFrame(order_rows, columns=COLS["orders"].split()),
        "sites": pd.DataFrame([("S", "store", 38.6, -90.2, 0, 300, 60, 1, 10, 20)],
                              columns=COLS["sites"].split()),
        "fleet": pd.DataFrame([("V", "S", 0, 300, 1, 12, 0.5)],
                              columns=COLS["fleet"].split()),
    }
    return run_baseline(data, SimpleNamespace(scenario_id="TEST", minimum_on_time_pct=95))


def test_reload_on_next_dispatch_check():
    orders, trips, _ = small_day([
        ("A", "Z", 38.6, -90.2, 0, 0, 65, 1, 1),
        ("B", "Z", 38.6, -90.2, 0, 0, 85, 1, 1),
    ])
    assert orders.status.tolist() == ["on_time", "on_time"]
    assert trips.vehicle_id.tolist() == ["V", "V"]
    assert trips.trip_sequence.tolist() == [1, 2]
    assert trips.load_start_minute.tolist() == [15, 45]
    assert trips.return_minute.tolist() == [40, 70]


def test_early_arrival_waits_and_deadline_is_inclusive():
    orders, _, _ = small_day([("A", "Z", 38.6, -90.2, 0, 50, 60, 1, 1)])
    order = orders.iloc[0]
    assert (order.arrival_minute, order.handoff_start_minute, order.handoff_finish_minute) == (30, 50, 60)
    assert order.status == "on_time"


def test_zero_deliveries_still_charges_scheduled_costs():
    orders, trips, summary = small_day([("A", "Z", 38.6, -90.2, 0, 20, 50, 1, 2)])
    assert orders.iloc[0].exception_reason == "exceeds_store_vehicle_tote_capacity"
    assert trips.empty
    assert summary.iloc[0].total_cost == 130
    assert pd.isna(summary.iloc[0].cost_per_delivered_order)


def test_sample_cli_repeatability_and_reconciliation(tmp_path):
    input_dir = ROOT / "data"
    for output_dir in (tmp_path / "first", tmp_path / "second"):
        subprocess.run([
            sys.executable, str(ROOT / "baseline.py"), "--input-dir", str(input_dir),
            "--output-dir", str(output_dir), "--audit-sample",
        ], cwd=ROOT, check=True)
    for filename in FILES:
        assert (tmp_path / "first" / filename).read_bytes() == (tmp_path / "second" / filename).read_bytes()

    orders, trips, summary = (pd.read_csv(tmp_path / "first" / name) for name in FILES)
    summary = summary.iloc[0]
    source_orders = pd.read_csv(input_dir / "orders.csv")
    pd.testing.assert_frame_equal(orders[source_orders.columns], source_orders)
    assert len(orders) == orders.order_id.nunique() == summary.total_orders == 120
    stops = orders.set_index("order_id")
    sites = pd.read_csv(input_dir / "sites.csv").set_index("site_id")
    fleet = pd.read_csv(input_dir / "fleet.csv").set_index("vehicle_id")
    used = set()
    mileage_cost = 0
    for vehicle_id, group in trips.groupby("vehicle_id"):
        vehicle = fleet.loc[vehicle_id]
        assert group.sort_values("load_start_minute").trip_sequence.tolist() == list(range(1, len(group) + 1))
        previous_return = vehicle.shift_start_minute
        for trip in group.sort_values("load_start_minute").itertuples(index=False):
            site = sites.loc[trip.site_id]
            assert trip.site_id == vehicle.site_id
            assert site.site_type == "store"
            assert max(site.open_minute, previous_return) <= trip.load_start_minute
            assert (trip.load_start_minute % 15, trip.departure_minute - trip.load_start_minute) == (0, 15)
            assert trip.return_minute <= min(site.close_minute, vehicle.shift_end_minute)
            stop_ids = trip.stop_ids.split("|")
            assert not used.intersection(stop_ids)
            assert len(set(stop_ids)) == len(stop_ids)
            assert stops.loc[stop_ids].tote_count.sum() == trip.used_totes
            assert trip.used_totes <= trip.capacity_totes == vehicle.capacity_totes
            previous, time, miles = site, trip.departure_minute, 0
            for order_id in stop_ids:
                order = stops.loc[order_id]
                assert order.trip_id == trip.trip_id and order.vehicle_id == vehicle_id
                assert order.site_id == trip.site_id
                assert order.picked_ready_minute <= trip.load_start_minute
                leg = 1.25 * haversine(previous, order)
                miles += leg
                assert order.arrival_minute == time + ceil(leg * 60 / 25)
                assert order.handoff_start_minute == max(order.window_start_minute, order.arrival_minute)
                assert order.handoff_finish_minute == order.handoff_start_minute + 10
                assert order.handoff_finish_minute <= order.window_end_minute
                previous, time = order, order.handoff_finish_minute
            leg = 1.25 * haversine(previous, site)
            assert trip.return_minute == time + ceil(leg * 60 / 25)
            assert trip.estimated_miles == pytest.approx(miles + leg)
            mileage_cost += trip.estimated_miles * vehicle.vehicle_cost_per_mile
            previous_return = trip.return_minute
            used.update(stop_ids)

    delivered = orders.status.eq("on_time")
    unserved = orders.status.eq("unserved")
    assert set(orders.loc[delivered, "order_id"]) == used
    assert orders.loc[unserved, "exception_reason"].notna().all()
    assert orders.loc[unserved, ["trip_id", "arrival_minute", "handoff_finish_minute"]].isna().all().all()
    assert summary.on_time_orders == len(used) == 94
    assert summary.unserved_orders == unserved.sum() == 26
    assert summary.late_orders == orders.status.eq("late").sum() == 0
    assert summary.on_time_pct == pytest.approx(100 * len(used) / len(orders))
    assert summary.required_on_time_count == 114 and summary.target_result == "fail"
    assert summary.trips == len(trips) == 40
    assert summary.estimated_miles == pytest.approx(trips.estimated_miles.sum())
    stores = sites.loc[sites.site_type.eq("store")]
    store_fleet = fleet.loc[fleet.site_id.isin(stores.index)]
    driver = ((store_fleet.shift_end_minute - store_fleet.shift_start_minute)
              * store_fleet.driver_wage_per_hour / 60).sum()
    picker = ((stores.close_minute - stores.open_minute)
              * stores.pickers_on_shift * stores.picker_wage_per_hour / 60).sum()
    fixed = stores.incremental_fixed_cost_per_day.sum()
    assert summary.driver_wages == pytest.approx(driver)
    assert summary.picker_wages == pytest.approx(picker)
    assert summary.store_fixed_cost == pytest.approx(fixed)
    assert summary.vehicle_mileage_cost == pytest.approx(mileage_cost)
    assert summary.total_cost == pytest.approx(driver + picker + fixed + mileage_cost)
    assert summary.cost_per_delivered_order == pytest.approx(summary.total_cost / len(used))
