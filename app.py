"""St. Louis last-mile planning control tower."""
import streamlit as st

from baseline import BASE
from dashboard_data import SCHEMAS, inspect_files, read_demo, request_key, selected_files, solve_custom
from dashboard_views import comparison_view, downloads, operational_view, route_details

st.set_page_config(page_title="St. Louis Delivery Planning", page_icon="📍", layout="wide")

st.html("""
<style>
.tower-hero, .tower-kpi {font-family: Inter, system-ui, sans-serif;}
.tower-hero {
    background: radial-gradient(ellipse at 98% -30%, #4d51c8 0%, transparent 58%), #14213b;
    border: 1px solid #233354; border-radius: 18px; padding: clamp(22px, 4vw, 42px);
    color: #f7f9ff; margin-bottom: 22px; overflow: hidden;
}
.tower-hero h1 {font-size: clamp(28px, 4vw, 48px); color: inherit; letter-spacing: -.045em; line-height: 1.06; padding: 0; margin: 0;}
.tower-hero p {color: #d0daf1; margin: 12px 0 0; font-size: 1rem;}
.tower-kpi {line-height: 1.35; min-width: 0;}
.tower-kpi div {font-size: .82rem; color: #43516a; font-weight: 650; min-height: 1.35em;}
.tower-kpi strong {font-family: "JetBrains Mono", ui-monospace, monospace; font-size: clamp(1.25rem, 2.3vw, 2rem);
    font-variant-numeric: tabular-nums; display: block; letter-spacing: -.035em; color: #182548; margin: 7px 0 3px;}
.tower-kpi small {font-size: .74rem; color: #5a6880; font-variant-numeric: tabular-nums;}
.st-key-tower_decision {background: #edf0ff; border-radius: 14px;}
.st-key-tower_plan_store_only, .st-key-tower_plan_hub_only, .st-key-tower_plan_store_courier {
    border-radius: 14px; transition: box-shadow .18s ease, background-color .18s ease;
}
.st-key-tower_plan_store_only:hover, .st-key-tower_plan_hub_only:hover, .st-key-tower_plan_store_courier:hover {
    box-shadow: 0 6px 20px #23335415;
}
@media(prefers-reduced-motion: reduce) {
    .st-key-tower_plan_store_only, .st-key-tower_plan_hub_only, .st-key-tower_plan_store_courier {transition: none;}
}
</style>
<section class="tower-hero">
<h1>St. Louis Delivery Planning</h1>
<p>Compare fleet and courier plans, inspect delivery routes, and test a new operating day.</p>
</section>
""")


def scenario_label(row):
    if row.scenario_id == BASE:
        return "Base day · 120 orders · clustered · 120 min"
    suffix = " · courier fees +20%" if row.courier_fee_multiplier != 1 else ""
    return f"{row.daily_order_count} orders · {row.demand_pattern} · {row.window_minutes} min{suffix}"


@st.cache_data(show_spinner=False)
def demo_data():
    return read_demo()


@st.fragment
def demo_workflow():
    try:
        results, manifest, changes, misses = demo_data()
    except (OSError, ValueError) as error:
        st.error(f"Verified demo exports could not be read. Restore the Phase 4 and Phase 4B results. {error}")
        return
    labels = {row.scenario_id: scenario_label(row) for row in manifest.itertuples(index=False)}
    scenario = st.selectbox("Scenario", list(labels), index=list(labels).index(BASE),
                            format_func=labels.get, key="demo_scenario")
    selection = results.for_scenario(scenario)
    compare, operations, routes, export = st.tabs(
        ["Plan comparison", "Operational changes", "Routes & orders", "Downloads"],
        key="demo_views", on_change="rerun",
    )
    if compare.open:
        with compare:
            comparison_view(selection.comparison)
    if operations.open:
        with operations:
            operational_view(changes, misses)
    if routes.open:
        with routes:
            route_details(selection, f"demo_{scenario}")
    if export.open:
        with export:
            downloads(selection, scenario)


def schema_guide():
    with st.expander("Required CSV schemas"):
        for name, columns in SCHEMAS.items():
            st.markdown(f"**{name}.csv**")
            st.code(",".join(columns), language=None)
        st.caption("Use local minutes after midnight (0–1440), decimal degrees, dollars, and unique IDs. "
                   "Site types are store and hub. Rate blocks are half-open pickup intervals.")


@st.fragment
def custom_workflow():
    st.subheader("1. Upload & configure")
    mode = st.radio("Upload mode", ["Replace orders.csv only", "Upload complete operating dataset"],
                    horizontal=True, key="custom_upload_mode")
    orders_only = mode == "Replace orders.csv only"
    names = ("orders",) if orders_only else tuple(SCHEMAS)
    if orders_only:
        st.caption("Your orders will use the verified St. Louis sites, fleet and courier rates.")
    target_col, seconds_col = st.columns(2)
    target = target_col.slider("On-time target (%)", 1, 100, 95, key="custom_target")
    seconds = seconds_col.number_input("Solve limit per policy (seconds)", min_value=1, max_value=120,
                                       value=25, step=1, key="custom_seconds")
    uploaded = {}
    upload_columns = st.columns(1 if orders_only else 2)
    for index, name in enumerate(names):
        col = upload_columns[index % len(upload_columns)]
        file = col.file_uploader(f"{name}.csv", type=["csv"], key=f"upload_{orders_only}_{name}")
        if file is not None:
            uploaded[name] = file.getvalue()
    schema_guide()

    st.subheader("2. Validate schema & rules")
    files = selected_files(uploaded, orders_only)
    data, rates, errors, warnings = inspect_files(files, target)
    hub_id = None
    if errors:
        for message in errors:
            st.error(message)
    else:
        hubs = sorted(data["sites"].loc[data["sites"].site_type.eq("hub"), "site_id"].tolist())
        hub_id = st.selectbox("Hub for Hub Fleet", hubs, index=None, placeholder="Choose a hub",
                              key=f"custom_hub_{tuple(hubs)}") if len(hubs) > 1 else hubs[0]
        if hub_id is None:
            st.info("Choose the hub to validate all three policies.")
        else:
            st.success(f"Validated {len(data['orders'])} orders, {len(data['sites'])} sites and "
                       f"{len(data['fleet'])} vehicles. Hub · {hub_id}")
        for message in warnings:
            st.warning(message)
        st.caption("Missing courier blocks are unavailable. S55 pickups are unavailable from 16:00 to 19:00.")

    st.subheader("3. Solve & inspect")
    signature = request_key(files, target, hub_id, seconds)
    if st.button("Run Optimization", type="primary", disabled=bool(errors) or hub_id is None, key="custom_run"):
        try:
            with st.spinner(f"Solving three policies with up to {seconds} seconds per solver call…"):
                result = solve_custom(data, rates, target, hub_id, seconds, signature)
            st.session_state["custom_result"] = (signature, result, seconds)
        except (ValueError, RuntimeError) as error:
            st.error(f"Optimization did not complete. {error}")
    if "custom_result" in st.session_state:
        saved_signature, result, saved_seconds = st.session_state["custom_result"]
        if saved_signature != signature:
            st.warning("Stale Results · Inputs or run settings changed. Run Optimization to refresh these results.")
        st.caption(f"Displayed run · {saved_seconds}s limit per solver call. Route generation and validation add runtime.")
        compare, routes, export = st.tabs(["Plan comparison", "Routes & orders", "Downloads"],
                                          key="custom_views", on_change="rerun")
        if compare.open:
            with compare:
                comparison_view(result.comparison)
        if routes.open:
            with routes:
                route_details(result, f"custom_{saved_signature[:12]}")
        if export.open:
            with export:
                downloads(result, f"custom_{saved_signature[:12]}")


mode = st.segmented_control(
    "Planning workspace", ["Explore the St. Louis Demo", "Run My Own Data"],
    default="Explore the St. Louis Demo", selection_mode="single", key="dashboard_mode", label_visibility="collapsed",
)
if mode == "Run My Own Data":
    custom_workflow()
else:
    demo_workflow()
