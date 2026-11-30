import streamlit as st
import pandas as pd
import numpy as np
import json
import plotly.express as px

from analytics import (
    LEAGUE_OWNERS,
    TOTAL_SEASON_ROUNDS,
    aggregate_team_analytics,
    compute_seat_analytics,
    enrich_results,
    has_grid_data,
    has_quali_data,
    has_status_data,
    process_standings,
    run_monte_carlo_simulation,
)

# --- SETUP & CONSTANTS ---
st.set_page_config(page_title="MusCup F1 2026 Dashboard", layout="wide")

TEAM_COLORS = {
    "Mercedes": "#00D2BE",
    "McLaren": "#FF8000",
    "Ferrari": "#DC0000",
    "Red Bull": "#3671C6",
    "Red Bull Racing": "#3671C6",
    "Williams": "#005AFF",
    "Alpine": "#FF87BC",
    "Alpine F1 Team": "#FF87BC",
    "Haas F1 Team": "#E6002B",
    "Audi": "#00E701",
    "Kick Sauber": "#00E701",
    "Sauber": "#00E701",
    "Aston Martin": "#229971",
    "RB": "#6692FF",
    "RB F1 Team": "#6692FF",
    "Racing Bulls": "#6692FF",
    "Cadillac": "#FFB81C",
    "Cadillac F1 Team": "#FFB81C"
}

# Used to differentiate Seat 2 drivers on the line charts
TEAM_SECONDARY_COLORS = {
    "Mercedes": "#000000",       # Black
    "McLaren": "#000000",        # Black
    "Ferrari": "#FFC000",        # Yellow
    "Red Bull": "#FCD700",       # Yellow
    "Red Bull Racing": "#FCD700",# Yellow
    "Williams": "#00A0DE",       # Light Blue
    "Alpine": "#0050BA",         # Dark Blue
    "Alpine F1 Team": "#0050BA", # Dark Blue
    "Haas F1 Team": "#FFFFFF",   # White
    "Audi": "#000000",           # Black
    "Kick Sauber": "#000000",    # Black
    "Sauber": "#000000",         # Black
    "Aston Martin": "#D0FE1D",   # Lime
    "RB": "#FFFFFF",             # White
    "RB F1 Team": "#FFFFFF",     # White
    "Racing Bulls": "#FFFFFF",   # White
    "Cadillac": "#000000",       # Black
    "Cadillac F1 Team": "#000000"# Black
}

PLAYER_FORMAT = {
    "Chief": {"emoji": "🔴", "color": "#EF4444"},    # Red
    "Carly": {"emoji": "🔵", "color": "#3B82F6"},    # Blue
    "Stuebe": {"emoji": "🟣", "color": "#A855F7"},   # Purple
    "Kennedy": {"emoji": "🟢", "color": "#22C55E"},  # Green
    "Unassigned": {"emoji": "⚪", "color": "#9CA3AF"} # Gray
}


def format_player(name: str) -> str:
    fmt = PLAYER_FORMAT.get(name, PLAYER_FORMAT["Unassigned"])
    return f"{fmt['emoji']} {name}"


# --- DATA LOADING ---
@st.cache_data(ttl=60)
def load_data():
    try:
        with open("seats_config.json", "r") as f:
            config_data = json.load(f)
        results_data = pd.read_csv("race_results.csv")
        return config_data, results_data
    except Exception as e:
        st.error(f"Error loading data: {e}")
        return None, pd.DataFrame()


@st.cache_data(ttl=60)
def cached_monte_carlo(enriched_df: pd.DataFrame, config: dict, num_simulations: int, recency_weight: float):
    return run_monte_carlo_simulation(
        enriched_df,
        config,
        total_rounds=TOTAL_SEASON_ROUNDS,
        num_simulations=num_simulations,
        recency_weight=recency_weight,
        recent_window=5,
    )


# --- UI & DASHBOARD ---
st.title("🏎️ MusCup 2026 F1 Fantasy Tracker")

config_data, results_data = load_data()

if config_data and not results_data.empty:
    standings, processed_results = process_standings(config_data, results_data.copy())
    enriched_results = enrich_results(processed_results)

    tab_leaderboard, tab_analytics, tab_monte_carlo, tab_admin = st.tabs([
        "📊 Leaderboard",
        "📈 Performance & Analytics",
        "🎲 Monte Carlo Projections",
        "⚙️ Admin & Draft"
    ])

    # =========================================================================
    # TAB 1: LEADERBOARD & CHARTS
    # =========================================================================
    with tab_leaderboard:
        st.header("Season Standings")

        # 1. Main Leaderboard Table
        display_df = standings.copy()
        display_df["Player"] = display_df["player_owner"].apply(format_player)
        display_df = display_df[["Player", "points"]].rename(columns={"points": "Total Points"})
        st.dataframe(display_df, use_container_width=True)

        st.divider()

        # 2. Player Progression Line Chart
        st.subheader("Player Points Progression")

        player_round_pts = processed_results.groupby(["owner", "round"])["points"].sum().reset_index()
        player_pivot = player_round_pts.pivot(index="round", columns="owner", values="points").fillna(0)
        player_cum = player_pivot.cumsum().reset_index()
        player_melt = player_cum.melt(id_vars="round", var_name="Player", value_name="Cumulative Points")

        player_color_map = {
            p: PLAYER_FORMAT.get(p, PLAYER_FORMAT["Unassigned"])["color"]
            for p in player_melt["Player"].unique()
        }

        fig_players = px.line(
            player_melt,
            x="round",
            y="Cumulative Points",
            color="Player",
            markers=True,
            color_discrete_map=player_color_map,
            labels={"round": "Race Round", "Cumulative Points": "Total Points", "Player": "Owner"}
        )
        fig_players.update_layout(
            hovermode="x unified",
            xaxis=dict(tickmode="linear", tick0=1, dtick=1),
            legend=dict(orientation="h", yanchor="top", y=-0.2, xanchor="center", x=0.5, title=None)
        )
        st.plotly_chart(fig_players, use_container_width=True)

        st.divider()

        # 3. Top 5 Drivers Line Chart
        st.subheader("Top 5 Drivers: Points Progression")
        top_drivers_series = processed_results.groupby("driver")["points"].sum().nlargest(5)
        top_5_names = top_drivers_series.index.tolist()

        top_5_df = processed_results[processed_results["driver"].isin(top_5_names)].copy()
        top_5_df = top_5_df.sort_values(by=["driver", "round"])
        top_5_df["Cumulative Points"] = top_5_df.groupby("driver")["points"].cumsum()

        driver_to_team = top_5_df.drop_duplicates(subset=["driver"], keep="last").set_index("driver")["team"].to_dict()
        color_map = {driver: TEAM_COLORS.get(team, "#A8A8A8") for driver, team in driver_to_team.items()}

        fig_drivers = px.line(
            top_5_df,
            x="round",
            y="Cumulative Points",
            color="driver",
            markers=True,
            color_discrete_map=color_map,
            labels={"round": "Race Round", "Cumulative Points": "Total Points", "driver": "Driver"}
        )

        # Inject Secondary Colors for Seat 2 Drivers to differentiate teammate markers
        for trace in fig_drivers.data:
            driver_name = trace.name
            seat_num = "1"
            for seat_key, seat_data in config_data["seats"].items():
                if seat_data["current_driver"] == driver_name:
                    seat_num = seat_key.split("_")[-1]
                    break

            if seat_num == "2":
                driver_team = driver_to_team.get(driver_name)
                sec_color = TEAM_SECONDARY_COLORS.get(driver_team, "#FFFFFF")
                trace.update(
                    marker=dict(color=sec_color, size=9, line=dict(width=2, color=trace.line.color))
                )
            else:
                trace.update(marker=dict(size=8))

        fig_drivers.update_layout(
            hovermode="x unified",
            xaxis=dict(tickmode="linear", tick0=1, dtick=1),
            legend=dict(orientation="h", yanchor="top", y=-0.2, xanchor="center", x=0.5, title=None)
        )
        st.plotly_chart(fig_drivers, use_container_width=True)

        st.divider()

        # 4. Driver Breakdown Table
        st.subheader("Complete Driver Breakdown")
        driver_totals = (
            processed_results.groupby("driver")
            .agg(
                team=("team", lambda s: " / ".join(dict.fromkeys(s))),
                points=("points", "sum")
            )
            .reset_index()
        )
        driver_totals = driver_totals.sort_values(by="points", ascending=False).reset_index(drop=True)
        driver_totals.index += 1
        driver_totals.rename(columns={"driver": "Driver", "team": "Team", "points": "Total Points"}, inplace=True)
        st.dataframe(driver_totals, use_container_width=True)

    # =========================================================================
    # TAB 2: PERFORMANCE & ANALYTICS
    # =========================================================================
    with tab_analytics:
        st.header("Performance vs. Expectations")

        view_col1, view_col2 = st.columns([2, 1])
        with view_col1:
            view_mode = st.radio(
                "Group Performance By",
                options=["Fantasy Owners (MusCup Teams)", "Real F1 Constructors"],
                horizontal=True,
                key="analytics_view_mode"
            )
        with view_col2:
            recent_window = st.slider("Recent Form Window (Races)", min_value=3, max_value=8, value=5, step=1)

        is_owner_view = view_mode.startswith("Fantasy Owners")
        group_col = "owner" if is_owner_view else "team"
        group_label = "Owner" if is_owner_view else "Constructor"

        grid_ready = has_grid_data(enriched_results)
        quali_ready = has_quali_data(enriched_results)
        status_ready = has_status_data(enriched_results)

        if not (grid_ready and quali_ready and status_ready):
            st.info(
                "Some enriched columns (`grid`, `quali_pos`, `status`) have not been backfilled into "
                "`race_results.csv` yet. Run the **F1 Race Results Ingestion** GitHub Action once to "
                "automatically backfill all completed rounds and unlock Grid xPts, Pre-Season Round 1 "
                "Qualifying baselines, and DNF Cause breakdowns."
            )

        seat_df = compute_seat_analytics(enriched_results, config_data, recent_window=recent_window)
        team_df = aggregate_team_analytics(seat_df, group_by=group_col)

        # Exclude Unassigned from headline fantasy-owner comparisons where appropriate
        headline_df = team_df[team_df["owner"].isin(LEAGUE_OWNERS)].copy() if is_owner_view else team_df.copy()

        # --- Top KPI Callout Row ---
        kpi1, kpi2, kpi3, kpi4 = st.columns(4)
        if not headline_df.empty:
            hot_row = headline_df.loc[headline_df["momentum_per_race"].idxmax()]
            kpi1.metric(
                f"🔥 Hottest Recent Form (Last {recent_window})",
                format_player(hot_row[group_col]) if is_owner_view else hot_row[group_col],
                f"{hot_row['momentum_per_race']:+.1f} pts/race vs avg"
            )

            if grid_ready and headline_df["delta_x_pts"].notna().any():
                over_row = headline_df.loc[headline_df["delta_x_pts"].idxmax()]
                kpi2.metric(
                    "🚀 Best vs. Grid Expectation",
                    format_player(over_row[group_col]) if is_owner_view else over_row[group_col],
                    f"{over_row['delta_x_pts']:+.0f} Δ xPts"
                )
            else:
                top_avg = headline_df.loc[headline_df["avg_pts_per_race"].idxmax()]
                kpi2.metric(
                    "⚡ Highest Pace",
                    format_player(top_avg[group_col]) if is_owner_view else top_avg[group_col],
                    f"{top_avg['avg_pts_per_race']:.1f} pts/race"
                )

            if (quali_ready or grid_ready) and headline_df["vs_preseason_per_race"].notna().any():
                surp_row = headline_df.loc[headline_df["vs_preseason_per_race"].idxmax()]
                kpi3.metric(
                    "📈 Biggest Pre-Season Improver",
                    format_player(surp_row[group_col]) if is_owner_view else surp_row[group_col],
                    f"{surp_row['vs_preseason_per_race']:+.1f} pts/race vs R1"
                )
            else:
                most_consistent = seat_df.loc[seat_df["std_pts"].idxmin()]
                kpi3.metric(
                    "🎯 Most Consistent Seat",
                    most_consistent["current_driver"],
                    f"±{most_consistent['std_pts']:.1f} pts std"
                )

            if grid_ready and headline_df["dnf_pts_lost"].notna().any():
                unlucky_row = headline_df.loc[headline_df["dnf_pts_lost"].idxmax()]
                kpi4.metric(
                    "💥 Most Expected Pts Lost to DNFs",
                    format_player(unlucky_row[group_col]) if is_owner_view else unlucky_row[group_col],
                    f"-{unlucky_row['dnf_pts_lost']:.0f} xPts ({int(unlucky_row['dnf_count'])} DNFs)",
                    delta_color="inverse"
                )
            else:
                dnf_row = headline_df.loc[headline_df["dnf_rate"].idxmax()]
                kpi4.metric(
                    "💥 Highest DNF Rate",
                    format_player(dnf_row[group_col]) if is_owner_view else dnf_row[group_col],
                    f"{dnf_row['dnf_rate']:.1f}% ({int(dnf_row['dnf_count'])} DNFs)",
                    delta_color="inverse"
                )

        st.divider()

        # --- SECTION 1: Expected Points vs Actual (xPts) ---
        st.subheader("1. Expected Points (from Grid) vs. Actual Points")
        if grid_ready and not headline_df.empty and headline_df["total_x_pts"].notna().any():
            x_chart_df = headline_df[[group_col, "total_pts", "total_x_pts"]].melt(
                id_vars=group_col,
                value_vars=["total_x_pts", "total_pts"],
                var_name="Metric",
                value_name="Points"
            )
            x_chart_df["Metric"] = x_chart_df["Metric"].map({
                "total_x_pts": "Expected Points (xPts)",
                "total_pts": "Actual Points"
            })
            fig_xpts = px.bar(
                x_chart_df,
                x=group_col,
                y="Points",
                color="Metric",
                barmode="group",
                color_discrete_map={"Expected Points (xPts)": "#94A3B8", "Actual Points": "#3B82F6"},
                labels={group_col: group_label, "Points": "Total MusCup Points"}
            )
            fig_xpts.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5, title=None))
            st.plotly_chart(fig_xpts, use_container_width=True)

            x_table = headline_df[[group_col, "total_pts", "total_x_pts", "delta_x_pts", "avg_pos_gained"]].copy()
            if is_owner_view:
                x_table[group_col] = x_table[group_col].apply(format_player)
            x_table.columns = [group_label, "Actual Pts", "Expected Pts (xPts)", "Δ vs Grid (xPts)", "Avg Pos Gained"]
            st.dataframe(
                x_table.style.format({
                    "Actual Pts": "{:.0f}",
                    "Expected Pts (xPts)": "{:.0f}",
                    "Δ vs Grid (xPts)": "{:+.0f}",
                    "Avg Pos Gained": "{:+.2f}",
                }, na_rep="—"),
                hide_index=True,
                use_container_width=True
            )
        else:
            st.caption("Awaiting `grid` column backfill from Jolpica API to display Expected Points vs. Actual.")

        st.divider()

        # --- SECTION 2: Pre-Season Baseline (Round 1 Qualifying) vs Current Pace ---
        st.subheader("2. Pre-Season Baseline (Round 1 Qualifying) vs. Current Pace")
        if (quali_ready or grid_ready) and not headline_df.empty and headline_df["vs_preseason_per_race"].notna().any():
            pre_df = headline_df.sort_values("vs_preseason_per_race", ascending=True).copy()
            pre_df["Direction"] = np.where(pre_df["vs_preseason_per_race"] >= 0, "Beating Pre-Season", "Below Pre-Season")
            fig_pre = px.bar(
                pre_df,
                x="vs_preseason_per_race",
                y=group_col,
                orientation="h",
                color="Direction",
                color_discrete_map={"Beating Pre-Season": "#22C55E", "Below Pre-Season": "#EF4444"},
                labels={"vs_preseason_per_race": "Actual Avg - R1 Qualifying Baseline (Pts/Race)", group_col: group_label}
            )
            fig_pre.add_vline(x=0, line_dash="dash", line_color="#94A3B8")
            fig_pre.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5, title=None))
            st.plotly_chart(fig_pre, use_container_width=True)
        else:
            st.caption("Awaiting Round 1 `quali_pos` / `grid` backfill from Jolpica API to display Pre-Season Baseline comparisons.")

        st.divider()

        # --- SECTION 3: Recent Form & Momentum ---
        st.subheader(f"3. Recent Form & Momentum (Last {recent_window} Races vs. Season Average)")
        col_mom1, col_mom2 = st.columns([3, 2])
        with col_mom1:
            scatter_df = seat_df.copy()
            if not scatter_df.empty:
                scatter_df["short_label"] = scatter_df["current_driver"].apply(lambda s: str(s).split()[-1])
                color_arg = "owner" if is_owner_view else "team"
                cmap = (
                    {k: v["color"] for k, v in PLAYER_FORMAT.items()}
                    if is_owner_view
                    else TEAM_COLORS
                )
                fig_mom = px.scatter(
                    scatter_df,
                    x="avg_pts",
                    y="recent_avg",
                    color=color_arg,
                    text="short_label",
                    hover_name="current_driver",
                    color_discrete_map=cmap,
                    hover_data={
                        "short_label": False,
                        "avg_pts": ":.1f",
                        "recent_avg": ":.1f",
                        "momentum": ":+.1f",
                        "dnf_rate": ":.1f",
                    },
                    labels={
                        "avg_pts": "Season Avg (Pts/Race)",
                        "recent_avg": f"Last {recent_window} Races Avg (Pts/Race)",
                        "owner": "Owner",
                        "team": "Constructor"
                    }
                )
                max_val = float(scatter_df[["avg_pts", "recent_avg"]].max().max())
                max_axis = max(22.0, (max_val + 1.0) if pd.notna(max_val) else 22.0)
                fig_mom.add_shape(
                    type="line", x0=0, y0=0, x1=max_axis, y1=max_axis,
                    line=dict(color="#94A3B8", dash="dash")
                )
                fig_mom.update_traces(textposition="top center", marker=dict(size=10))
                fig_mom.update_layout(
                    height=440,
                    legend=dict(orientation="h", yanchor="top", y=-0.18, xanchor="center", x=0.5, title=None)
                )
                st.plotly_chart(fig_mom, use_container_width=True)

        with col_mom2:
            mom_table = headline_df[[group_col, "avg_pts_per_race", "recent_avg_per_race", "momentum_per_race"]].copy()
            mom_table = mom_table.sort_values("momentum_per_race", ascending=False)
            if is_owner_view:
                mom_table[group_col] = mom_table[group_col].apply(format_player)
            mom_table.columns = [group_label, "Season Avg/Race", f"Last {recent_window} Avg/Race", "Momentum"]
            st.dataframe(
                mom_table.style.format({
                    "Season Avg/Race": "{:.1f}",
                    f"Last {recent_window} Avg/Race": "{:.1f}",
                    "Momentum": "{:+.1f}",
                }, na_rep="—"),
                hide_index=True,
                use_container_width=True
            )
            st.caption("Points above the dashed diagonal line represent seats scoring above their season average over the recent window.")

        st.divider()

        # --- SECTION 4: Reliability & Risk Profile ---
        st.subheader("4. Reliability & Risk Profile")
        col_rel1, col_rel2 = st.columns([3, 2])
        with col_rel1:
            dnf_melt = headline_df[[group_col, "dnf_mech", "dnf_crash", "dnf_other"]].melt(
                id_vars=group_col,
                value_vars=["dnf_mech", "dnf_crash", "dnf_other"],
                var_name="Cause",
                value_name="DNFs"
            )
            dnf_melt["Cause"] = dnf_melt["Cause"].map({
                "dnf_mech": "Mechanical / Reliability",
                "dnf_crash": "Crash / Collision",
                "dnf_other": "Other / Retired"
            })
            fig_dnf = px.bar(
                dnf_melt,
                x=group_col,
                y="DNFs",
                color="Cause",
                barmode="stack",
                color_discrete_map={
                    "Mechanical / Reliability": "#F59E0B",
                    "Crash / Collision": "#EF4444",
                    "Other / Retired": "#94A3B8"
                },
                labels={group_col: group_label, "DNFs": "Total DNFs"}
            )
            fig_dnf.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5, title=None))
            st.plotly_chart(fig_dnf, use_container_width=True)

        with col_rel2:
            rel_cols = [group_col, "dnf_count", "dnf_rate"]
            if grid_ready and headline_df["dnf_pts_lost"].notna().any():
                rel_cols.append("dnf_pts_lost")
            rel_table = headline_df[rel_cols].sort_values("dnf_rate", ascending=False).copy()
            if is_owner_view:
                rel_table[group_col] = rel_table[group_col].apply(format_player)
            rename_rel = {
                group_col: group_label,
                "dnf_count": "DNFs",
                "dnf_rate": "DNF Rate (%)",
                "dnf_pts_lost": "Est. xPts Lost"
            }
            rel_table.rename(columns=rename_rel, inplace=True)
            fmt_rel = {"DNFs": "{:.0f}", "DNF Rate (%)": "{:.1f}%"}
            if "Est. xPts Lost" in rel_table.columns:
                fmt_rel["Est. xPts Lost"] = "{:.0f}"
            st.dataframe(rel_table.style.format(fmt_rel, na_rep="—"), hide_index=True, use_container_width=True)

        st.divider()

        # --- SECTION 5: Seat-Level Drill-Down ---
        st.subheader("5. Seat-Level Roster Drill-Down")
        options = sorted(team_df[group_col].unique().tolist())
        selected_group = st.selectbox(
            f"Inspect Seats for {group_label}",
            options=options,
            format_func=(format_player if is_owner_view else lambda x: x)
        )
        drill_df = seat_df[seat_df[group_col] == selected_group].copy()
        drill_cols = [
            "seat_id", "current_driver", "team" if is_owner_view else "owner",
            "total_pts", "avg_pts", "recent_avg", "momentum", "std_pts", "dnf_count", "dnf_rate"
        ]
        if grid_ready:
            drill_cols.extend(["total_x_pts", "delta_x_pts", "avg_pos_gained"])
        if quali_ready or grid_ready:
            drill_cols.append("vs_preseason_avg")

        drill_view = drill_df[drill_cols].rename(columns={
            "seat_id": "Seat",
            "current_driver": "Current Driver",
            "team": "Constructor",
            "owner": "Owner",
            "total_pts": "Total Pts",
            "avg_pts": "Avg/Race",
            "recent_avg": f"Last {recent_window} Avg",
            "momentum": "Momentum",
            "std_pts": "Std Dev",
            "dnf_count": "DNFs",
            "dnf_rate": "DNF %",
            "total_x_pts": "xPts",
            "delta_x_pts": "Δ xPts",
            "avg_pos_gained": "Avg Pos Δ",
            "vs_preseason_avg": "vs R1 Pace",
        })
        fmt_drill = {
            "Total Pts": "{:.0f}",
            "Avg/Race": "{:.1f}",
            f"Last {recent_window} Avg": "{:.1f}",
            "Momentum": "{:+.1f}",
            "Std Dev": "{:.1f}",
            "DNFs": "{:.0f}",
            "DNF %": "{:.1f}%",
        }
        if "xPts" in drill_view.columns:
            fmt_drill.update({"xPts": "{:.0f}", "Δ xPts": "{:+.0f}", "Avg Pos Δ": "{:+.2f}"})
        if "vs R1 Pace" in drill_view.columns:
            fmt_drill["vs R1 Pace"] = "{:+.1f}"
        st.dataframe(drill_view.style.format(fmt_drill, na_rep="—"), hide_index=True, use_container_width=True)

    # =========================================================================
    # TAB 3: MONTE CARLO SIMULATION
    # =========================================================================
    with tab_monte_carlo:
        st.header("Rest-of-Season Projections")
        st.write(
            f"Simulating the remaining races of the {TOTAL_SEASON_ROUNDS}-round 2026 season using "
            "per-seat DNF probabilities, finishing position variance, and optional recent-form weighting."
        )

        mc_ctrl1, mc_ctrl2 = st.columns([2, 1])
        with mc_ctrl1:
            weight_label = st.radio(
                "Performance Weighting",
                options=["Full Season (100/0)", "Balanced (50/50)", "Recent Form (Last 5)"],
                horizontal=True,
                key="mc_weighting"
            )
            weight_map = {
                "Full Season (100/0)": 0.0,
                "Balanced (50/50)": 0.5,
                "Recent Form (Last 5)": 1.0,
            }
            recency_weight = weight_map[weight_label]
        with mc_ctrl2:
            num_simulations = st.selectbox("Simulations", options=[1000, 2000, 5000], index=1)

        mc_out = cached_monte_carlo(
            enriched_results,
            config_data,
            num_simulations=num_simulations,
            recency_weight=recency_weight,
        )

        if mc_out["remaining_races"] > 0:
            st.caption(
                f"Simulated **{mc_out['remaining_races']} remaining race(s)** across "
                f"**{num_simulations:,} iterations** (22 active seats with Empirical-Bayes DNF modeling)."
            )

            sim_df = mc_out["sim_df"]
            finish_matrix = mc_out["finish_matrix"]
            summary_df = mc_out["summary_df"]

            pie_color_map = {
                format_player(p): PLAYER_FORMAT[p]["color"]
                for p in LEAGUE_OWNERS
            }

            col_sim1, col_sim2 = st.columns(2)
            with col_sim1:
                st.subheader("Championship Win Probability")
                win_df = summary_df[["Player", "Win Probability (%)"]].copy()
                win_df = win_df[win_df["Win Probability (%)"] > 0]
                win_df["Player"] = win_df["Player"].apply(format_player)

                if not win_df.empty:
                    fig_pie = px.pie(
                        win_df,
                        names="Player",
                        values="Win Probability (%)",
                        hole=0.4,
                        color="Player",
                        color_discrete_map=pie_color_map
                    )
                    st.plotly_chart(fig_pie, use_container_width=True)

            with col_sim2:
                st.subheader("Finish Position Probability Matrix")
                fm_display = finish_matrix.copy()
                fm_display["Player"] = fm_display["Player"].apply(format_player)
                st.dataframe(
                    fm_display.style.format({
                        "1st (%)": "{:.1f}%",
                        "2nd (%)": "{:.1f}%",
                        "3rd (%)": "{:.1f}%",
                        "4th (%)": "{:.1f}%",
                    }, na_rep="—"),
                    hide_index=True,
                    use_container_width=True
                )

                st.subheader("Projected Final Points (Floor / Median / Ceiling)")
                sum_display = summary_df.copy()
                sum_display["Player"] = sum_display["Player"].apply(format_player)
                st.dataframe(
                    sum_display.style.format({
                        "Current Points": "{:.0f}",
                        "Projected Mean": "{:.0f}",
                        "P10 (Floor)": "{:.0f}",
                        "P50 (Median)": "{:.0f}",
                        "P90 (Ceiling)": "{:.0f}",
                        "Win Probability (%)": "{:.1f}%",
                    }, na_rep="—"),
                    hide_index=True,
                    use_container_width=True
                )

            st.divider()

            st.subheader("Projected Final Points Distribution")
            dist_melt = sim_df[LEAGUE_OWNERS].melt(var_name="Player", value_name="Projected Final Points")
            dist_melt["Formatted Player"] = dist_melt["Player"].apply(format_player)
            fig_box = px.box(
                dist_melt,
                x="Formatted Player",
                y="Projected Final Points",
                color="Formatted Player",
                color_discrete_map=pie_color_map,
                points=False,
                labels={"Formatted Player": "Owner"}
            )
            fig_box.update_layout(showlegend=False)
            st.plotly_chart(fig_box, use_container_width=True)
        else:
            st.success("The season is complete! No remaining races to simulate.")

    # =========================================================================
    # TAB 4: ADMIN & DRAFT
    # =========================================================================
    with tab_admin:
        st.header("Draft Management & Admin")
        st.write("Modify seat ownership below. Changes will save to the local configuration.")

        pwd = st.text_input("Enter Admin Password", type="password")

        if pwd == "Kennedy":
            st.success("Access Granted: Administrator Mode Active")

            seat_records = []
            for seat_id, data in config_data["seats"].items():
                seat_records.append({
                    "Seat": seat_id,
                    "Current Driver": data["current_driver"],
                    "Player Owner": data["player_owner"]
                })
            df_seats = pd.DataFrame(seat_records)

            st.write("### Edit Seat Ownership")
            st.info("Assign unowned seats or execute mid-season trades here.")
            edited_df = st.data_editor(
                df_seats,
                column_config={
                    "Seat": st.column_config.TextColumn("Seat Designation", disabled=True),
                    "Current Driver": st.column_config.TextColumn("Current Real-World Driver", disabled=True),
                    "Player Owner": st.column_config.SelectboxColumn(
                        "Player Owner",
                        options=["Chief", "Carly", "Stuebe", "Kennedy", "Unassigned"],
                        required=True
                    )
                },
                hide_index=True,
                use_container_width=True
            )

            if st.button("Save Draft Configuration", type="primary"):
                for _, row in edited_df.iterrows():
                    config_data["seats"][row["Seat"]]["player_owner"] = row["Player Owner"]

                with open("seats_config.json", "w") as f:
                    json.dump(config_data, f, indent=2)

                st.success("Configuration successfully updated! Data will reflect immediately upon app reload.")
                st.cache_data.clear()
                st.rerun()

        elif pwd:
            st.error("Incorrect Password. Access Denied.")

else:
    st.info("Awaiting race data. Please ensure the GitHub Action has run successfully.")
