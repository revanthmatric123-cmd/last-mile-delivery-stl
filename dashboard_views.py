"""Streamlit comparison, spatial, and export components."""
from html import escape
from math import floor, log2

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard_data import PLAN_NAMES, recommended

COLORS = {"on_time": "#07836D", "late": "#B46B11", "unserved": "#C23151"}
STATUSES = {"on_time": "On time", "late": "Late", "unserved": "Unserved"}


def time_label(value):
    if pd.isna(value):
        return "—"
    hour, minute = divmod(int(value), 60)
    return f"{hour:02}:{minute:02}"


def dollars(value):
    return "—" if pd.isna(value) else f"${value:,.2f}"


def count_pct(row):
    return f"{int(row.on_time_orders)} / {int(row.total_orders)} ({row.on_time_pct:.1f}%)"


def metric(label, value, note=""):
    st.html(f'<div class="tower-kpi"><div>{escape(label)}</div>'
            f'<strong>{escape(value)}</strong><small>{escape(note)}</small></div>')


def order_count(value):
    count = int(value)
    return f"{count} order" if count == 1 else f"{count} orders"


def comparison_view(table):
    winner = recommended(table)
    if winner is not None:
        passed = winner.target_result == "pass"
        badge = ("Target Met · Lowest Cost" if passed
                 else f"Closest to Target · Gap: {order_count(winner.gap_to_target)}")
        with st.container(border=True, key="tower_decision"):
            col, cost = st.columns([3, 1])
            with col:
                style = "green" if passed else "orange"
                st.markdown(f":{style}-badge[{badge}]")
                st.markdown(f"### {PLAN_NAMES[winner.plan]}")
                st.caption(f"{count_pct(winner)} on time · Target {winner.target_on_time_pct:g}%")
            with cost:
                metric("Modeled cost", dollars(winner.total_cost), "Total for this plan")
    else:
        st.warning("No validated plan is available for comparison.")

    for column, (plan, name) in zip(st.columns(3), PLAN_NAMES.items()):
        rows = table.loc[table.plan.eq(plan)]
        if rows.empty:
            continue
        row = rows.iloc[0]
        with column, st.container(border=True, key=f"tower_plan_{plan}"):
            if row.validation_status == "validated":
                metric(name, f"{row.on_time_pct:.1f}%", f"{int(row.on_time_orders)} of {int(row.total_orders)} on time")
                st.markdown("**" + dollars(row.total_cost) + "** modeled cost")
                result = (":green-badge[Target met]" if row.target_result == "pass" else
                          f":red-badge[{order_count(row.gap_to_target)} short]")
                st.markdown(result)
            else:
                st.markdown(f"**{name}**")
                st.error(str(row.get("error", "The plan could not be validated.")))

    fields = {
        "plan": "Plan", "on_time_orders": "On time", "total_orders": "Orders", "on_time_pct": "On-time %",
        "gap_to_target": "Target gap", "total_cost": "Modeled cost", "cost_per_delivered_order": "Cost / delivered",
        "solver_status": "Solver status",
    }
    display = table.reindex(columns=fields).rename(columns=fields)
    display["Plan"] = display.Plan.map(PLAN_NAMES)
    for name in ("Modeled cost", "Cost / delivered"):
        display[name] = display[name].map(dollars)
    st.dataframe(display, hide_index=True, width="stretch",
                 column_config={"On-time %": st.column_config.NumberColumn(format="%.1f%%")})
    with st.expander("Solver status and travel assumptions"):
        st.markdown("**FEASIBLE_CANDIDATES** means the returned schedule was validated within the time limit. "
                    "**OPTIMAL_CANDIDATES** applies to the generated route candidates. A fallback can retain "
                    "the baseline or an empty feasible schedule. Travel distance and map paths are estimates.")


def operational_view(changes, misses):
    for scenario, plan, name, intervention in (
        ("BASE_120_CLUSTERED_W120", "store_courier", "Base-day recovery", "A3_local_replan"),
        ("HIGH_240_CLUSTERED_W120", "store_only", "Extra picker · Store fleet", "add_one_picker"),
        ("HIGH_240_CLUSTERED_W120", "store_courier", "Extra picker · Store fleet with courier overflow", "add_one_picker"),
    ):
        matched = changes.loc[changes.scenario_id.eq(scenario) & changes.plan.eq(plan)]
        original = matched.loc[matched.intervention.eq("phase4_benchmark")]
        changed = matched.loc[matched.intervention.eq(intervention)]
        if changed.empty and scenario.startswith("BASE"):
            changed = matched.loc[matched.intervention.str.startswith("A")].tail(1)
        if changed.empty or original.empty:
            continue
        before, after = original.iloc[0], changed.iloc[0]
        st.markdown(f"### {name}")
        for col, title, row in zip(st.columns(2), ("Phase 4 benchmark", "Phase 4B intervention"), (before, after)):
            with col, st.container(border=True):
                metric(title, count_pct(row), f"{dollars(row.total_cost)} modeled total")
                if row.target_result == "pass":
                    st.markdown(":green-badge[Target met]")
                else:
                    st.markdown(f":orange-badge[Gap · {int(row.gap_to_target)} orders]")
                st.caption(str(row.solver_status))
        st.caption(f"Change · {int(after.on_time_delta):+d} on-time orders · {dollars(after.cost_delta)} modeled cost")
        if intervention == "add_one_picker":
            st.markdown(f"**{after.picker_site}** added one picker for **{dollars(after.additional_picker_labor)}** in labor. "
                        f"Unfinished picking fell from **{int(after.unfinished_before)} to {int(after.unfinished_after)}**. "
                        f"**{int(after.newly_ready_on_time)} of {int(after.newly_ready)} newly ready** orders were on time.")
        else:
            recovered = misses.loc[misses.final_status.eq("on_time")]
            for order in recovered.itertuples(index=False):
                finish = order.recovered_handoff_finish_minute
                if pd.isna(finish):
                    finish = order.recovered_courier_delivery_minute
                st.markdown(f"**{order.order_id}** recovered at **{time_label(finish)}** via "
                            f"**{order.recovered_vehicle_id if pd.notna(order.recovered_vehicle_id) else 'courier'}**. "
                            f"Window {time_label(order.window_start_minute)}–{time_label(order.window_end_minute)}.")
            if not recovered.empty:
                st.caption("The local replan retained all originally on-time orders. The search was bounded.")
    with st.expander("Seven original base-day misses"):
        st.dataframe(misses[["order_id", "assigned_store", "courier_evidence", "in_house_evidence", "final_status"]],
                     hide_index=True, width="stretch")


def dashed_path(points):
    """Alternate short sections of each straight leg so every map path is visibly schematic."""
    lats, lons = [], []
    for first, second in zip(points, points[1:]):
        for part in range(0, 10, 2):
            for fraction in (part / 10, (part + 1) / 10):
                lats.append(first[0] + (second[0] - first[0]) * fraction)
                lons.append(first[1] + (second[1] - first[1]) * fraction)
            lats.append(None)
            lons.append(None)
    return lats, lons


def grid_style(center, span):
    """A local vector basemap with no tile or glyph requests for the grid."""
    step = 2 ** floor(log2(span / 6))
    x, y = center["lon"], center["lat"]
    grid = []
    for offset in range(-14, 15):
        lon = floor(x / step) * step + offset * step
        lat = floor(y / step) * step + offset * step
        if -180 <= lon <= 180:
            grid.append([[lon, max(-85, y - 15 * step)], [lon, min(85, y + 15 * step)]])
        if -85 <= lat <= 85:
            grid.append([[max(-180, x - 15 * step), lat], [min(180, x + 15 * step), lat]])
    return {
        "version": 8,
        "sources": {"grid": {"type": "geojson", "data": {
            "type": "Feature", "geometry": {"type": "MultiLineString", "coordinates": grid},
        }}},
        "layers": [
            {"id": "surface", "type": "background", "paint": {"background-color": "#eef2f8"}},
            {"id": "grid", "type": "line", "source": "grid", "paint": {"line-color": "#d9e2ef", "line-width": 1}},
        ],
    }


def route_map(orders, all_orders, trips, sites, street_map=False):
    figure = go.Figure()
    all_points = all_orders.set_index("order_id")[["latitude", "longitude"]]
    base_points = sites.set_index("site_id")[["latitude", "longitude"]]
    stop_numbers = {}
    latitudes, longitudes = [], []
    for trip in trips.itertuples(index=False):
        ids = trip.stop_ids.split("|")
        stop_numbers.update({oid: str(i) for i, oid in enumerate(ids, 1)})
        origin = tuple(base_points.loc[trip.site_id])
        coords = [origin, *list(all_points.loc[ids].itertuples(index=False, name=None)), origin]
        lat, lon = dashed_path(coords)
        latitudes.extend(lat)
        longitudes.extend(lon)
    if latitudes:
        figure.add_trace(go.Scattermap(lat=latitudes, lon=longitudes, mode="lines",
                                       name="Estimated schematic paths", hoverinfo="skip",
                                       line={"color": "#5145DB", "width": 2}, opacity=0.68))
    for kind, color in (("store", "#4536DC"), ("hub", "#14213B")):
        subset = sites.loc[sites.site_type.eq(kind)]
        if not subset.empty:
            figure.add_trace(go.Scattermap(lat=subset.latitude, lon=subset.longitude, text=subset.site_id,
                                           name=kind.title(), mode="markers+text", textposition="top right",
                                           marker={"size": 14, "color": color},
                                           hovertemplate="%{text}<extra>" + kind.title() + "</extra>"))
    for status, color in COLORS.items():
        subset = orders.loc[orders.status.eq(status)]
        if subset.empty:
            continue
        hover = [[escape(str(o.order_id)), stop_numbers.get(o.order_id, "—"),
                  time_label(o.window_start_minute), time_label(o.window_end_minute),
                  time_label(o.arrival_minute), time_label(o.handoff_start_minute),
                  time_label(o.handoff_finish_minute), time_label(o.courier_delivery_minute)]
                 for o in subset.itertuples(index=False)]
        figure.add_trace(go.Scattermap(
            lat=subset.latitude, lon=subset.longitude, name=STATUSES[status],
            mode="markers+text" if len(trips) == 1 else "markers",
            text=[stop_numbers.get(oid, "") for oid in subset.order_id], textposition="top center",
            marker={"size": 10 if len(trips) == 1 else 7, "color": color}, customdata=hover,
            hovertemplate=("<b>%{customdata[0]}</b> · Stop %{customdata[1]}<br>"
                           "Window %{customdata[2]}–%{customdata[3]}<br>"
                           "Arrival %{customdata[4]}<br>Handoff %{customdata[5]}–%{customdata[6]}<br>"
                           "Courier delivery %{customdata[7]}<extra></extra>"),
        ))
    lat = [*sites.latitude, *orders.latitude, *(v for v in latitudes if v is not None)]
    lon = [*sites.longitude, *orders.longitude, *(v for v in longitudes if v is not None)]
    if lat and lon:
        span = max(max(lat) - min(lat), max(lon) - min(lon), 0.008)
        center = {"lat": (max(lat) + min(lat)) / 2, "lon": (max(lon) + min(lon)) / 2}
        zoom = max(0, min(14, log2(145 / span)))
    else:
        center, zoom, span = {"lat": 0, "lon": 0}, 1, 100
    figure.update_layout(
        map={"style": "carto-positron" if street_map else grid_style(center, span), "center": center, "zoom": zoom}, height=460,
        margin=dict(l=0, r=0, t=8, b=0), paper_bgcolor="#F7F9FC",
        legend=dict(orientation="h", yanchor="bottom", y=1, font={"size": 11}),
    )
    return figure


@st.fragment
def route_details(results, namespace):
    if results.orders.empty:
        st.info("No validated order and trip records are available.")
        return
    plan_keys = [key for key in PLAN_NAMES if key in set(results.orders.plan)]
    columns = st.columns(4)
    plan = columns[0].selectbox("Plan", plan_keys, index=len(plan_keys) - 1, format_func=PLAN_NAMES.get,
                               key=f"{namespace}_route_plan")
    orders = results.orders.loc[results.orders.plan.eq(plan)]
    trips = results.trips.loc[results.trips.plan.eq(plan)]
    site_options = sorted(orders.site_id.unique())
    site = columns[1].selectbox("Site", ["All sites", *site_options], key=f"{namespace}_{plan}_site")
    if site != "All sites":
        orders = orders.loc[orders.site_id.eq(site)]
        trips = trips.loc[trips.site_id.eq(site)]
    vehicle = columns[2].selectbox("Vehicle", ["All vehicles", *sorted(trips.vehicle_id.unique())],
                                   key=f"{namespace}_{plan}_{site}_vehicle")
    if vehicle != "All vehicles":
        trips = trips.loc[trips.vehicle_id.eq(vehicle)]
        orders = orders.loc[orders.vehicle_id.eq(vehicle)]
    trip_options = ["All trips", *trips.trip_id.tolist()]
    trip = columns[3].selectbox("Trip", trip_options, key=f"{namespace}_{plan}_{site}_{vehicle}_trip")
    if trip != "All trips":
        trips = trips.loc[trips.trip_id.eq(trip)]
        orders = orders.loc[orders.trip_id.eq(trip)]
    left, right, map_col = st.columns([1, 2, 1])
    status = left.selectbox("Delivery status", ["All statuses", *STATUSES.values()], key=f"{namespace}_status")
    search = right.text_input("Search orders", placeholder="Order ID, zone or exception", key=f"{namespace}_search")
    street_map = map_col.checkbox("Street basemap", key=f"{namespace}_streets")
    if status != "All statuses":
        orders = orders.loc[orders.status.map(STATUSES).eq(status)]
    if search.strip():
        matches = orders[["order_id", "zone_id", "exception_reason"]].fillna("").apply(
            lambda series: series.str.contains(search.strip(), case=False, regex=False)
        ).any(axis=1)
        orders = orders.loc[matches]
    sites = results.sites.loc[results.sites.site_id.isin(site_options if site == "All sites" else [site])]
    st.plotly_chart(route_map(orders, results.orders.loc[results.orders.plan.eq(plan)], trips, sites, street_map),
                    width="stretch", config={"displaylogo": False, "scrollZoom": False},
                    key=f"{namespace}_map")
    st.caption("Estimated schematic paths connect stops in planned sequence and include the return to site. "
               "Select one trip to see numbered stops. Order filters hide pins while selected routes stay visible.")
    st.markdown(f"**{len(orders)} orders shown**")
    fields = {
        "order_id": "Order", "site_id": "Site", "mode": "Mode", "status": "Status", "trip_id": "Trip",
        "window_start_minute": "Window opens", "window_end_minute": "Deadline", "handoff_finish_minute": "Handoff",
        "courier_delivery_minute": "Courier delivery", "exception_reason": "Recorded exception",
    }
    view = orders[list(fields)].copy()
    for col in view:
        if col.endswith("_minute"):
            view[col] = view[col].map(time_label)
    view["status"] = view.status.map(STATUSES)
    view["exception_reason"] = view.exception_reason.fillna("").str.replace("_", " ", regex=False)
    st.dataframe(view.rename(columns=fields), hide_index=True, width="stretch")


@st.fragment
def downloads(results, namespace):
    st.caption("Exports include all recorded plans for the selected run.")
    for col, title, frame, suffix in zip(st.columns(3), ("Plan comparison", "Order results", "Trip results"),
                                         (results.comparison, results.orders, results.trips),
                                         ("comparison", "orders", "trips")):
        col.download_button(title + " CSV", frame.to_csv(index=False).encode(), mime="text/csv",
                            file_name=f"{namespace}_{suffix}.csv", on_click="ignore", width="stretch",
                            key=f"{namespace}_{suffix}_download")
