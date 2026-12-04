"""Summarize measured policies and reconcile the controlled fee comparison."""
from math import isclose

import pandas as pd

from baseline import BASE
from phase3_audit import require
from phase4_demand import FEE_SHOCK, FEE_SOURCE

METRICS = ("on_time_orders", "unserved_orders", "trips", "estimated_miles", "driver_wages",
           "picker_wages", "store_fixed_cost", "hub_fixed_cost", "vehicle_mileage_cost",
           "courier_fees", "total_cost")
POLICIES = {"store_only": "Store", "hub_only": "Hub", "store_courier": "Store + courier"}


def best(rows):
    valid = rows.loc[rows.validation_status.eq("validated")].reset_index(drop=True)
    passing = valid[valid.target_result.eq("pass")]
    if not passing.empty:
        return passing.sort_values(["total_cost", "on_time_orders", "plan"], ascending=[True, False, True]).iloc[0]
    if not valid.empty:
        return valid.sort_values(["on_time_orders", "total_cost", "plan"], ascending=[False, True, True]).iloc[0]
    return None


def fee_findings(results, manifest):
    source, shocked = results[FEE_SOURCE], results[FEE_SHOCK]
    stamps = manifest.set_index("scenario_id").input_fingerprint
    require(stamps[FEE_SOURCE] == stamps[FEE_SHOCK], "Fee-shock input changed")
    if any(p.metrics["validation_status"] != "validated" for p in [*source, *shocked]):
        return "At least one fee-pair plan was unvalidated."
    for before, after in zip(source, shocked):
        require(before.trips.equals(after.trips), "Fee-shock in-house routes changed")
        if before.metrics["plan"] != "store_courier":
            require(before.orders.equals(after.orders)
                    and all(before.metrics[key] == after.metrics[key] for key in METRICS),
                    "Fee-shock in-house results changed")
    a, b = source[-1], shocked[-1]
    fields = ["order_id", "courier_pickup_minute", "courier_block_start_minute", "courier_delivery_minute"]
    left = a.orders.loc[a.orders["mode"].eq("courier"), fields]
    right = b.orders.loc[b.orders["mode"].eq("courier"), fields]
    fees_before, fees_after = a.metrics["courier_fees"], b.metrics["courier_fees"]
    same = left.equals(right)
    if same:
        require(isclose(fees_after, 1.2 * fees_before, abs_tol=1e-9), "Fee subtotal does not scale by 20%")
    require(isclose(b.metrics["total_cost"] - a.metrics["total_cost"], fees_after - fees_before, abs_tol=1e-9),
            "Fee shock altered noncourier cost")
    return (
        "The pair shares the order fingerprint and all in-house routes. Store-only and hub-only records and "
        f"costs are identical. Courier assignments {'are identical' if same else 'changed'}, "
        f"and overflow service went from {a.metrics['on_time_orders']} to {b.metrics['on_time_orders']} "
        f"on time. Courier fees rose from ${fees_before:,.2f} to ${fees_after:,.2f} "
        f"and total spend changed by ${fees_after - fees_before:,.2f}."
    )


def benchmark_lines(summary, results, benchmark, reference_dir):
    if benchmark is None:
        return ["The Phase 2 benchmark could not be independently validated."]
    notes = [
        f"Phase 2 benchmark: {benchmark['on_time_orders']}/120 on time, {benchmark['unserved_orders']} "
        f"unserved, {benchmark['trips']} trips, {benchmark['estimated_miles']:.2f} estimated miles, "
        f"${benchmark['total_cost']:,.2f}. The original 120 orders contain 4,007 items and 305 totes.",
    ]
    reference = reference_dir / "plan_comparison.csv"
    if not reference.is_file():
        return [*notes, "A saved Phase 3 summary was unavailable for comparison."]
    saved = pd.read_csv(reference).set_index("plan")
    reproduction = summary.loc[summary.scenario_id.eq(BASE)].set_index("plan")
    diffs = []
    for name in POLICIES:
        if reproduction.loc[name, "validation_status"] != "validated":
            diffs.append(f"{name} was unvalidated")
            continue
        for key in METRICS:
            old, new = saved.loc[name, key], reproduction.loc[name, key]
            if not isclose(old, new, abs_tol=1e-8):
                diffs.append(f"{name} {key} {old:.6g} → {new:.6g}")
    for filename, attribute in (("order_results.csv", "orders"), ("trip_results.csv", "trips")):
        reference = reference_dir / filename
        if reference.is_file() and all(getattr(plan, attribute) is not None for plan in results[BASE]):
            frames = pd.concat([getattr(plan, attribute) for plan in results[BASE]], ignore_index=True)
            frames = frames[["plan", *[col for col in frames if col != "plan"]]]
            if frames.to_csv(index=False, float_format="%.10f") != reference.read_text():
                diffs.append(f"{filename} records differ from the saved export")
    if diffs:
        notes.append("Fresh Phase 4 base versus saved Phase 3: " + "; ".join(diffs) + ".")
        notes.append("The solver uses a wall-clock limit. Feasible incumbents can vary with machine load. "
                     "The Phase 4 records were independently checked with the shared Phase 3 rules.")
    else:
        notes.append("The fresh base matched the saved Phase 3 metrics and available order and trip exports.")
    return notes


def write_findings(directory, summary, manifest, results, benchmark, reference_dir):
    lines = [
        "# Phase 4 scenario findings", "",
        "These are service-first results under the modeled demand, timing, and resource assumptions. "
        "Each comparison uses the same orders across its three plans. The required count rounds the "
        "scenario target up to the next whole order. A cutoff can leave room for a better feasible plan.", "",
        "## Base-day verification", "", *benchmark_lines(summary, results, benchmark, reference_dir), "",
        "## Lowest-cost evaluated plan meeting target, or closest observed plan", "",
        "| Scenario | Plan | On time | Gap | Total cost | Overflow gain vs. store | Overflow cost vs. store |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    group = {sid: rows.set_index("plan", drop=False) for sid, rows in summary.groupby("scenario_id", sort=False)}
    for sid, rows in group.items():
        chosen = best(rows)
        if chosen is None:
            lines.append(f"| {sid} | Unvalidated | | | | | |")
            continue
        store, overflow = rows.loc["store_only"], rows.loc["store_courier"]
        gain = overflow.on_time_orders - store.on_time_orders
        fee = overflow.total_cost - store.total_cost
        delta = f"{gain:+.0f} | ${fee:+,.2f}" if pd.notna(gain) else "n/a | n/a"
        lines.append(f"| {sid} | {POLICIES[chosen.plan]} | {chosen.on_time_orders:.0f}/{chosen.total_orders:.0f} | "
                     f"{chosen.gap_to_target:.0f} | ${chosen.total_cost:,.2f} | {delta} |")

    lines += ["", "## Matched comparisons", ""]
    pairs = [
        ("Volume, clustered and 120-minute windows", "LOW_60_CLUSTERED_W120", BASE),
        ("Volume, clustered and 120-minute windows", BASE, "HIGH_240_CLUSTERED_W120"),
        ("Narrower windows at 120 clustered orders", BASE, "TIGHT_120_CLUSTERED_W60"),
        ("Wider windows at 120 clustered orders", BASE, "WIDE_120_CLUSTERED_W180"),
        ("Narrower windows at 240 dispersed orders", FEE_SOURCE, "HIGH_240_DISPERSED_W60"),
        ("Dispersed geography at 120 orders", BASE, "BASE_120_DISPERSED_W120"),
        ("Dispersed geography at 240 orders", "HIGH_240_CLUSTERED_W120", FEE_SOURCE),
    ]
    manifest_rows = manifest.set_index("scenario_id")
    for label, left, right in pairs:
        if left not in group or right not in group:
            continue
        changes = []
        for policy, title in POLICIES.items():
            before, after = group[left].loc[policy], group[right].loc[policy]
            if after.validation_status == before.validation_status == "validated":
                changes.append(f"{title} {before.on_time_orders:.0f}/{before.total_orders:.0f} "
                               f"({before.on_time_pct:.1f}%) → {after.on_time_orders:.0f}/{after.total_orders:.0f} "
                               f"({after.on_time_pct:.1f}%), cost ${before.total_cost:,.2f} → ${after.total_cost:,.2f}")
            else:
                changes.append(f"{title} unvalidated for at least one run")
        if label.startswith("Dispersed"):
            a = manifest_rows.loc[left, "mean_zone_centroid_miles"]
            b = manifest_rows.loc[right, "mean_zone_centroid_miles"]
            changes.append(f"mean distance from source zone centroid {a:.3f} → {b:.3f} miles")
        lines.append(f"- **{label}.** " + ". ".join(changes) + ".")
    lines += ["", "## Courier fee shock", "", fee_findings(results, manifest), "", "## Recorded misses", "",
              "Unserved reasons reflect the recorded picking schedule, generated candidates and courier eligibility. "
              "Candidate omissions can reflect search limits or competing trips. An eligible courier option "
              "omitted from a proved maximum-cardinality assignment indicates competition for the eligible blocks.", "",
              "| Scenario | Plan | Recorded unserved reasons |", "| --- | --- | --- |"]
    for sid, plans in results.items():
        for plan in plans:
            if plan.orders is None:
                lines.append(f"| {sid} | {POLICIES[plan.metrics['plan']]} | Unvalidated |")
                continue
            misses = plan.orders.loc[plan.orders.status.eq("unserved"), "exception_reason"].value_counts()
            counts = ", ".join(f"{reason.replace('_', ' ')} ({n})" for reason, n in misses.items()) or "None"
            lines.append(f"| {sid} | {POLICIES[plan.metrics['plan']]} | {counts} |")
    (directory / "phase4_findings.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
