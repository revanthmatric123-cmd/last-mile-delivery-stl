from types import SimpleNamespace as Record

from phase3_optimizer import Pickup, Trip
from phase4b_recovery import choose_recovery, pickup_intervals


def test_recovery_locks_prior_service_and_respects_shared_courier_capacity():
    old = Pickup("old", ("Z", 900), 960, 902, 922, 4, 1)
    blocked = Pickup("new", ("Z", 900), 960, 903, 923, 4, 1)
    unblocked = Pickup("new", ("Z", 960), 1020, 961, 981, 8, 2)
    status, plan = choose_recovery([], [old, blocked], {"old"}, 2, [], {}, {}, 2, 7)
    assert status == "INFEASIBLE"
    assert plan is None
    status, plan = choose_recovery([], [old, blocked, unblocked], {"old"}, 2, [], {}, {}, 2, 7)
    assert status == "OPTIMAL"
    assert plan[1] == {"old": old, "new": unblocked}


def test_local_recovery_cannot_overlap_a_fixed_vehicle_trip():
    fixed = Trip("V", 900, ("fixed",), 940, 2)
    overlaps = Trip("V", 930, ("old", "new"), 975, 2)
    follows = Trip("V", 945, ("old", "new"), 990, 4)
    fleet = {"V": Record(vehicle_cost_per_mile=0.55)}
    status, plan = choose_recovery([overlaps, follows], [], {"old"}, 2, [fixed], {}, fleet, 2, 7)
    assert status == "OPTIMAL"
    assert plan[0] == [fixed, follows]


def test_courier_interval_keeps_s55_blackout_and_inclusive_deadline():
    order = Record(order_id="A", zone_id="S55", window_start_minute=970, window_end_minute=1170)
    site = Record(open_minute=800, close_minute=1250)
    rate = Record(zone_id="S55", block_start_minute=840, block_end_minute=1260, fee_per_order=7,
                  max_orders_per_block=2, pickup_to_delivery_minutes=20)
    ranges = [(start, end) for _, start, end in pickup_intervals(order, site, 959, [rate])]
    assert ranges == [(959, 959), (1140, 1150)]
