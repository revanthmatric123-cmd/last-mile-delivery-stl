from io import BytesIO

import pandas as pd
import pytest

from baseline import BASE
from dashboard_data import inspect_files, read_demo, recommended, request_key, selected_files, solve_custom


@pytest.fixture
def custom_files():
    return {key: value.encode() for key, value in {
        "orders": """order_id,zone_id,latitude,longitude,order_minute,window_start_minute,window_end_minute,item_count,tote_count
X1,EAST,38.600,-90.230,500,530,625,3,1
X2,EAST,38.601,-90.228,510,555,630,7,1
X3,EAST,38.604,-90.224,515,540,650,8,1
X4,EAST,38.605,-90.221,520,545,660,5,1
""",
        "sites": """site_id,site_type,latitude,longitude,open_minute,close_minute,picks_per_worker_hour,pickers_on_shift,picker_wage_per_hour,incremental_fixed_cost_per_day
MARKET-X,store,38.602,-90.226,480,700,60,2,19,28
DEPOT-Z,hub,38.608,-90.220,480,700,70,2,20,24
""",
        "fleet": """vehicle_id,site_id,shift_start_minute,shift_end_minute,capacity_totes,driver_wage_per_hour,vehicle_cost_per_mile
VAN-X,MARKET-X,480,700,8,22,0.7
VAN-Z,DEPOT-Z,480,700,9,23,0.7
""",
        "courier_rates": """zone_id,block_start_minute,block_end_minute,fee_per_order,max_orders_per_block,pickup_to_delivery_minutes
EAST,480,660,8.75,3,22
""",
    }.items()}


def test_demo_matches_original_benchmarks_and_recovery():
    bundle, manifest, interventions, misses = read_demo()
    assert len(manifest) == 10
    base = bundle.for_scenario(BASE)
    winner = recommended(base.comparison)
    assert winner.plan == "store_courier"
    assert (winner.on_time_orders, winner.total_orders, winner.gap_to_target) == (113, 120, 1)
    assert len(base.orders) == 360
    high = bundle.for_scenario("HIGH_240_CLUSTERED_W120")
    assert (len(high.orders), recommended(high.comparison).on_time_orders) == (720, 124)
    assert interventions.loc[interventions.intervention.eq("A3_local_replan"), "on_time_orders"].item() == 114
    assert set(misses.loc[misses.final_status.eq("on_time"), "order_id"]) == {"STL071"}
    assert recommended(bundle.for_scenario("LOW_60_CLUSTERED_W120").comparison).plan == "hub_only"


def test_custom_network_uses_uploaded_ids_and_shared_policies(custom_files):
    data, rates, errors, warnings = inspect_files(custom_files, 95)
    assert not errors and not warnings
    bundle = solve_custom(data, rates, 95, "DEPOT-Z", 2, request_key(custom_files, 95, "DEPOT-Z", 2))
    summary = bundle.comparison
    assert len(summary) == 3 and summary.validation_status.eq("validated").all()
    assert summary.total_orders.tolist() == [4, 4, 4]
    assert summary.required_on_time_count.tolist() == [4, 4, 4]
    assert summary.on_time_orders.tolist() == [4, 4, 4]
    assert set(bundle.orders.loc[bundle.orders.plan.eq("hub_only"), "site_id"]) == {"DEPOT-Z"}
    assert set(bundle.trips.vehicle_id) == {"VAN-X", "VAN-Z"}
    assert request_key(custom_files, 95, "DEPOT-Z", 2) != request_key(custom_files, 90, "DEPOT-Z", 2)


def test_complete_upload_never_fills_missing_files_and_reports_exact_errors(custom_files):
    broken = dict(custom_files)
    del broken["sites"]
    original = custom_files["orders"]
    broken["orders"] = original + original.splitlines(keepends=True)[1]
    _, _, errors, _ = inspect_files(selected_files(broken, False), 95)
    assert "orders.csv: duplicate order_id values X1." in errors
    assert "sites.csv: upload this required file." in errors
    assert set(selected_files({"orders": original}, True)) == set(custom_files)
    broken = dict(custom_files, orders=original.replace(b"window_end_minute", b"typo"))
    _, _, errors, _ = inspect_files(broken, 95)
    assert "orders.csv: missing columns window_end_minute." in errors


def test_invalid_windows_unknown_sites_and_missing_coverage(custom_files):
    broken = dict(custom_files, fleet=custom_files["fleet"].replace(b"MARKET-X", b"NOWHERE"),
                  orders=custom_files["orders"].replace(b"500,530,625", b"500,490,625"))
    _, _, errors, _ = inspect_files(broken, 95)
    assert any("invalid time windows for X1" in error for error in errors)
    assert any("unknown site references NOWHERE" in error for error in errors)
    without = pd.read_csv(BytesIO(custom_files["courier_rates"])).iloc[:0].to_csv(index=False).encode()
    _, rates, errors, warnings = inspect_files(dict(custom_files, courier_rates=without), 95)
    assert not errors and rates.empty
    assert any("No usable courier coverage for EAST" in warning for warning in warnings)
