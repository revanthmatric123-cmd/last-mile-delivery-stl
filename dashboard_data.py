"""Session-local input preparation and a read-only adapter for verified exports."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pandas as pd

import baseline
import phase3
from phase4 import evaluate

ROOT = Path(__file__).resolve().parent
PLAN_NAMES = {
    "store_only": "Optimized Store Fleet",
    "hub_only": "Hub Fleet",
    "store_courier": "Store Fleet with Courier Overflow",
}
RATE_COLUMNS = ("zone_id block_start_minute block_end_minute fee_per_order "
                "max_orders_per_block pickup_to_delivery_minutes").split()
SCHEMAS = {name: baseline.COLS[name].split() for name in ("orders", "sites", "fleet")}
SCHEMAS["courier_rates"] = RATE_COLUMNS


@dataclass
class Results:
    comparison: pd.DataFrame
    orders: pd.DataFrame
    trips: pd.DataFrame
    sites: pd.DataFrame

    def for_scenario(self, scenario):
        def select(frame):
            return frame.loc[frame.scenario_id.eq(scenario)].reset_index(drop=True)

        return Results(select(self.comparison), select(self.orders), select(self.trips), self.sites)


def read_demo():
    directory = ROOT / "phase4_results"
    intervention = ROOT / "phase4b_results"
    frames = [pd.read_csv(directory / f"scenario_{name}.csv")
              for name in ("comparison", "order_results", "trip_results")]
    sites = pd.read_csv(ROOT / "data" / "sites.csv")
    return (Results(*frames, sites), pd.read_csv(directory / "scenario_run_manifest.csv"),
            pd.read_csv(intervention / "phase4b_comparison.csv"),
            pd.read_csv(intervention / "base_day_miss_audit.csv"))


def recommended(comparison):
    validated = comparison.loc[comparison.validation_status.eq("validated")].reset_index(drop=True)
    if validated.empty:
        return None
    passing = validated.loc[validated.target_result.eq("pass")]
    if not passing.empty:
        return passing.sort_values(["total_cost", "on_time_orders", "plan"], ascending=[True, False, True]).iloc[0]
    return validated.sort_values(["gap_to_target", "total_cost", "plan"]).iloc[0]


def request_key(files, target, hub_id, seconds):
    digest = sha256()
    for name, content in sorted(files.items()):
        digest.update(name.encode())
        digest.update(sha256(content).digest())
    digest.update(repr((target, hub_id, seconds)).encode())
    return digest.hexdigest()


def selected_files(uploads, orders_only):
    files = {name: uploads[name] for name in (("orders",) if orders_only else SCHEMAS)
             if name in uploads}
    if orders_only:
        files.update({name: (ROOT / "data" / f"{name}.csv").read_bytes()
                      for name in SCHEMAS if name != "orders"})
    return files


def inspect_files(files, target):
    """Return parsed planner inputs and actionable diagnostics, without solving."""
    errors, warnings, parsed = [], [], {}
    for name, columns in SCHEMAS.items():
        label = f"{name}.csv"
        if name not in files:
            errors.append(f"{label}: upload this required file.")
            continue
        try:
            frame = pd.read_csv(BytesIO(files[name]), dtype=str, encoding="utf-8-sig")
        except (ValueError, UnicodeError) as error:
            errors.append(f"{label}: CSV could not be read. {error}")
            continue
        missing = [col for col in columns if col not in frame]
        if missing:
            errors.append(f"{label}: missing columns {', '.join(missing)}.")
            continue
        frame = frame[columns].copy()
        if frame.empty and name != "courier_rates":
            errors.append(f"{label}: include at least one data row.")
        for col in columns:
            if col in baseline.TEXT:
                frame[col] = frame[col].str.strip()
                if (frame[col].isna() | frame[col].eq("")).any():
                    errors.append(f"{label}: {col} contains blank values.")
            else:
                frame[col] = pd.to_numeric(frame[col], errors="coerce")
                if frame[col].isna().any():
                    errors.append(f"{label}: {col} requires a number in every row.")
        if name != "courier_rates":
            col = columns[0]
            duplicates = sorted(frame.loc[frame[col].duplicated() & frame[col].notna(), col].unique())
            if duplicates:
                errors.append(f"{label}: duplicate {col} values {', '.join(duplicates[:5])}.")
        parsed[name] = frame
    if {"orders", "sites", "fleet"} <= parsed.keys():
        orders, sites, fleet = (parsed[k] for k in ("orders", "sites", "fleet"))
        bad_ids = orders.order_id[orders.order_id.str.contains(r"\|", na=False)]
        if len(bad_ids):
            errors.append("orders.csv: order_id cannot contain | because it separates trip stops.")
        bad_windows = orders.loc[orders.order_minute.gt(orders.window_start_minute)
                                 | orders.window_start_minute.ge(orders.window_end_minute), "order_id"]
        if len(bad_windows):
            errors.append(f"orders.csv: invalid time windows for {', '.join(bad_windows.astype(str).head(5))}. "
                          "Use placement ≤ window start < window end.")
        unknown = sorted(set(fleet.site_id.dropna()) - set(sites.site_id.dropna()))
        if unknown:
            errors.append(f"fleet.csv: unknown site references {', '.join(unknown[:5])}.")
        bad_types = sites.site_type[~sites.site_type.isin(["store", "hub"])].dropna().unique()
        if len(bad_types):
            errors.append(f"sites.csv: use store or hub for site_type. Invalid values: {', '.join(bad_types[:5])}.")
        if not sites.site_type.eq("hub").any():
            errors.append("sites.csv: add at least one hub for the Hub Fleet plan.")
        if not sites.site_type.eq("store").any():
            errors.append("sites.csv: add at least one store for the store fleet plans.")
    if errors:
        return None, None, errors, warnings

    # The existing validators take paths. Files exist only in this private temporary
    # directory during validation and are deleted before returning to the session.
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        for name, frame in parsed.items():
            frame.to_csv(directory / f"{name}.csv", index=False)
        pd.DataFrame([dict(scenario_id="CUSTOM", daily_order_count=len(parsed["orders"]), window_minutes=1,
                           minimum_on_time_pct=target)]).to_csv(directory / "scenarios.csv", index=False)
        data, rates = None, None
        try:
            data = baseline.read_inputs(directory)
        except (ValueError, TypeError) as error:
            errors.append(str(error))
        try:
            rates = phase3.read_rates(directory / "courier_rates.csv")
        except (ValueError, TypeError) as error:
            errors.append(f"courier_rates.csv: {error}")
    if errors:
        return None, None, errors, warnings
    absent = sorted(set(data["orders"].zone_id) - set(rates.loc[rates.max_orders_per_block.gt(0), "zone_id"]))
    if absent:
        warnings.append(f"No usable courier coverage for {', '.join(absent)}. Orders in those zones may use the fleet.")
    return data, rates, errors, warnings


def solve_custom(data, rates, target, hub_id, seconds, fingerprint):
    scenario = SimpleNamespace(scenario_id="CUSTOM", daily_order_count=len(data["orders"]),
                               minimum_on_time_pct=target, seed=64155)
    options = SimpleNamespace(solve_seconds=seconds, beam_width=80, max_stops=8)
    plans, _ = evaluate(data, scenario, rates, options, fingerprint, hub_id=hub_id)
    rows = plans[scenario.scenario_id]

    def combine(attr, columns):
        frames = [getattr(plan, attr) for plan in rows if getattr(plan, attr) is not None]
        frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)
        return frame.assign(scenario_id=scenario.scenario_id)

    return Results(pd.DataFrame([p.metrics for p in rows]).assign(scenario_id=scenario.scenario_id),
                   combine("orders", ["plan", "order_id", "site_id", "status"]),
                   combine("trips", ["plan", *baseline.TRIP_COLS]), data["sites"])
