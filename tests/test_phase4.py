from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import baseline
import phase3
from phase3_audit import as_lookup
from phase4 import Plan, courier_solution, prepare
from phase4_demand import FEE_SHOCK, FEE_SOURCE, anchors_for, fingerprint, generate, validate_orders

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def prepared():
    return prepare(ROOT / "data")


def test_manifest_base_and_fee_pair_fingerprints(prepared):
    data, scenarios, _, orders, manifest = prepared
    assert len(scenarios) == len(manifest) == 10
    pd.testing.assert_frame_equal(orders[baseline.BASE], data["orders"])
    assert manifest.set_index("scenario_id").loc[FEE_SHOCK, "source_scenario"] == FEE_SOURCE
    assert manifest.set_index("scenario_id").loc[FEE_SHOCK, "courier_fee_multiplier"] == pytest.approx(1.2)
    assert manifest.set_index("scenario_id").loc[FEE_SHOCK, "input_fingerprint"] == fingerprint(orders[FEE_SOURCE])
    for sid, scenario in scenarios.items():
        anchors = anchors_for(data["orders"])
        repeated = generate(data["orders"], scenario, anchors)
        validate_orders(repeated, scenario, anchors)
        assert fingerprint(repeated) == manifest.set_index("scenario_id").loc[sid, "input_fingerprint"]


def test_window_pairs_keep_placement_coordinates_and_load(prepared):
    _, _, _, orders, _ = prepared
    for left, right in [
        (baseline.BASE, "TIGHT_120_CLUSTERED_W60"),
        (baseline.BASE, "WIDE_120_CLUSTERED_W180"),
        (FEE_SOURCE, "HIGH_240_DISPERSED_W60"),
    ]:
        pd.testing.assert_frame_equal(orders[left].drop(columns="window_end_minute"),
                                      orders[right].drop(columns="window_end_minute"))


def test_clustered_volume_is_nested_and_dispersion_preserves_other_fields(prepared):
    _, _, _, orders, manifest = prepared
    low = orders["LOW_60_CLUSTERED_W120"].set_index("order_id")
    base = orders[baseline.BASE].set_index("order_id")
    high = orders["HIGH_240_CLUSTERED_W120"].set_index("order_id")
    pd.testing.assert_frame_equal(low, base.loc[low.index])
    pd.testing.assert_frame_equal(base, high.loc[base.index])
    fields = ["latitude", "longitude"]
    metrics = manifest.set_index("scenario_id").mean_zone_centroid_miles
    for left, right in [(baseline.BASE, "BASE_120_DISPERSED_W120"), ("HIGH_240_CLUSTERED_W120", FEE_SOURCE)]:
        pd.testing.assert_frame_equal(orders[left].drop(columns=fields), orders[right].drop(columns=fields))
        assert metrics[right] > metrics[left]


def test_day_boundary_moves_window_earlier_only_as_needed(prepared):
    data, scenarios, _, _, _ = prepared
    scenario = scenarios[baseline.BASE]._replace(scenario_id="SYNTHETIC", window_minutes=180, daily_order_count=1)
    late = data["orders"].head(1).copy()
    late.loc[:, ["order_minute", "window_start_minute", "window_end_minute"]] = (1230, 1310, 1430)
    anchors = anchors_for(late)
    rows = generate(late, scenario, anchors)
    validate_orders(rows, scenario, anchors)
    assert rows.loc[0, ["window_start_minute", "window_end_minute"]].tolist() == [1260, 1440]


def test_fee_multiplier_changes_only_courier_fees_for_same_assignment(prepared):
    data, scenarios, rates, _, _ = prepared
    data = dict(data, orders=data["orders"].head(1))
    sites = {s.site_id: s for s in data["sites"].itertuples(index=False) if s.site_type == "store"}
    orders = as_lookup(data["orders"], "order_id")
    assignment, ready = baseline.plan_picking(orders.values(), sites.values())
    routing = ([], sites, {}, assignment, ready, set())
    store_rows, store_trips = phase3.export_plan("store_only", routing[0], orders, *routing[1:])
    store = Plan(dict(validation_status="validated", solver_status="TEST"), store_rows, store_trips)
    options = SimpleNamespace(solve_seconds=2)
    scenario = scenarios[baseline.BASE]
    before, orders_a, trips_a, _ = courier_solution(data, scenario, routing, store, rates, options)
    mocked_rates = rates.assign(fee_per_order=rates.fee_per_order * 1.2)
    after, orders_b, trips_b, _ = courier_solution(data, scenario, routing, store, mocked_rates, options)
    assert before["courier_orders"] == after["courier_orders"] == 1
    pd.testing.assert_frame_equal(orders_a.drop(columns="courier_fee"), orders_b.drop(columns="courier_fee"))
    pd.testing.assert_frame_equal(trips_a, trips_b)
    assert after["courier_fees"] == pytest.approx(1.2 * before["courier_fees"])
    assert after["total_cost"] - before["total_cost"] == pytest.approx(after["courier_fees"] - before["courier_fees"])


def test_rank_targets_then_service_and_accept_indexed_plan_rows():
    from phase4_findings import best

    plans = pd.DataFrame([
        ("store_only", "validated", "pass", 57, 3200),
        ("hub_only", "validated", "pass", 58, 2800),
        ("store_courier", "validated", "pass", 60, 3400),
    ], columns=["plan", "validation_status", "target_result", "on_time_orders", "total_cost"]).set_index("plan", drop=False)
    assert best(plans).plan == "hub_only"
    assert best(plans.assign(target_result="fail")).plan == "store_courier"
    assert best(plans.assign(validation_status="unvalidated")) is None
