"""Build paired, seeded demand inputs from the checked-in base day."""
from collections import namedtuple
from hashlib import sha256
from math import fsum
from random import Random

import pandas as pd

from baseline import BASE, haversine
from phase3_audit import require

FEE_SOURCE = "HIGH_240_DISPERSED_W120"
FEE_SHOCK = "SHIFT_240_DISPERSED_W120_COURIER_FEE_UP20PCT"
DAY_END = 1440
DISPERSION = 1.65
Scenario = namedtuple("Scenario", "scenario_id seed daily_order_count demand_pattern window_minutes minimum_on_time_pct")


def scenarios_from(path):
    frame = pd.read_csv(path)
    require(frame.scenario_id.notna().all() and frame.scenario_id.is_unique, "Scenario IDs must be unique")
    for column in ("seed", "daily_order_count", "window_minutes"):
        values = frame[column]
        require(values.notna().all() and values.mod(1).eq(0).all(), f"Integer scenario field: {column}")
    require(frame.seed.ge(0).all() and frame.daily_order_count.gt(0).all()
            and frame.window_minutes.between(1, DAY_END).all()
            and frame.minimum_on_time_pct.between(0, 100).all(), "Scenario parameters out of range")
    require(frame.demand_pattern.isin(["clustered", "dispersed"]).all(), "Unknown demand pattern")
    records = {s.scenario_id: Scenario(*(getattr(s, field) for field in Scenario._fields))
               for s in frame.itertuples(index=False)}
    require({BASE, FEE_SOURCE, FEE_SHOCK} <= records.keys(), "Required base and fee-pair scenarios")
    left, right = records[FEE_SOURCE], records[FEE_SHOCK]
    require(left[1:] == right[1:], "Fee-pair scenario parameters must be identical")
    return records


def anchors_for(base):
    return base.groupby("zone_id").agg(
        latitude=("latitude", "mean"), longitude=("longitude", "mean"),
        latitude_min=("latitude", "min"), latitude_max=("latitude", "max"),
        longitude_min=("longitude", "min"), longitude_max=("longitude", "max"),
    )


def generate(base, scenario, anchors):
    if scenario.scenario_id == BASE:
        return base.copy()
    pool = base.sort_values("order_id").reset_index(drop=True)
    rng = Random(scenario.seed)
    batches = []
    remaining = scenario.daily_order_count
    cycle = 0
    while remaining:
        indices = rng.sample(range(len(pool)), len(pool))
        batch = pool.iloc[indices[:remaining]].copy()
        if cycle:
            batch["order_id"] = batch.order_id.map(lambda oid: f"{oid}~{cycle:03d}")
        batches.append(batch)
        remaining -= len(batch)
        cycle += 1
    result = pd.concat(batches, ignore_index=True).sort_values("order_id", ignore_index=True)

    if scenario.demand_pattern == "dispersed":
        for axis in ("latitude", "longitude"):
            center = result.zone_id.map(anchors[axis])
            result[axis] = (center + DISPERSION * (result[axis] - center)).clip(
                result.zone_id.map(anchors[f"{axis}_min"]),
                result.zone_id.map(anchors[f"{axis}_max"]),
            )
    result["window_start_minute"] = result.window_start_minute.clip(upper=DAY_END - scenario.window_minutes)
    require(result.window_start_minute.ge(result.order_minute).all(),
            f"{scenario.scenario_id}: window does not fit in the local day after placement")
    result["window_end_minute"] = result.window_start_minute + scenario.window_minutes
    return result


def validate_orders(frame, scenario, anchors):
    require(len(frame) == scenario.daily_order_count and frame.order_id.is_unique
            and frame.order_id.notna().all(), "Scenario order count and unique IDs")
    require(frame.zone_id.isin(anchors.index).all(), "Source courier zones")
    for axis, limit in (("latitude", 90), ("longitude", 180)):
        values = frame[axis]
        require((values.between(-limit, limit)
                 & values.ge(frame.zone_id.map(anchors[f"{axis}_min"]))
                 & values.le(frame.zone_id.map(anchors[f"{axis}_max"]))).all(), f"Scenario {axis} bounds")
    for column in ("item_count", "tote_count", "order_minute", "window_start_minute", "window_end_minute"):
        values = frame[column]
        require(values.ge(0).all() and values.mod(1).eq(0).all(), f"Scenario integer field: {column}")
    require(frame.item_count.gt(0).all() and frame.tote_count.gt(0).all(), "Positive items and totes")
    require((frame.window_start_minute.ge(frame.order_minute)
             & frame.window_end_minute.le(DAY_END)
             & frame.window_end_minute.sub(frame.window_start_minute).eq(scenario.window_minutes)).all(),
            "Scenario placement and window widths")


def fingerprint(frame):
    return sha256(frame.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def dispersion_miles(frame, anchors):
    return fsum(haversine(row, anchors.loc[row.zone_id])
                for row in frame.itertuples(index=False)) / len(frame)
