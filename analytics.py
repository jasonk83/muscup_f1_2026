"""
analytics.py
Pure data processing, expectation analytics, and upgraded Monte Carlo simulation
engine for the MusCup 2026 F1 Fantasy Tracker.
"""

from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

LEAGUE_OWNERS: List[str] = ["Chief", "Carly", "Stuebe", "Kennedy"]
ALL_OWNERS: List[str] = LEAGUE_OWNERS + ["Unassigned"]
TOTAL_SEASON_ROUNDS: int = 23  # 2026 F1 calendar (Saudi Arabian GP cancelled)

CRASH_KEYWORDS = (
    "collision", "accident", "spun", "spin", "damage", "debris", "crash", "contact"
)
MECHANICAL_KEYWORDS = (
    "engine", "gearbox", "hydraulic", "electrical", "power", "brake", "suspension",
    "oil", "water", "fuel", "overheating", "driveshaft", "clutch", "turbo", "ers",
    "exhaust", "wheel", "puncture", "mechanical", "transmission", "throttle",
    "steering", "battery", "cooling", "radiator", "differential", "electronics",
    "ignition", "alternator", "vibrations", "undertray", "floor", "wing"
)


def compute_points(position) -> int:
    """Compute MusCup reverse-position points: max(0, 23 - position), 0 for DNF/NaN."""
    if position == "DNF" or pd.isna(position):
        return 0
    try:
        pos = int(float(position))
        return max(0, 23 - pos)
    except Exception:
        return 0


def process_standings(config: dict, results: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Map each race row to its historical seat_id via config['history'] (falling back
    to current_driver) so mid-season driver swaps preserve fantasy seat ownership.
    """
    df = results.copy()
    seat_owner = {seat_id: seat_data["player_owner"] for seat_id, seat_data in config["seats"].items()}
    current_driver_seat = {seat_data["current_driver"]: seat_id for seat_id, seat_data in config["seats"].items()}
    history_seat = {
        (int(h["round"]), h["driver"]): h["seat_id"]
        for h in config.get("history", [])
        if h.get("round") is not None and h.get("driver") and h.get("seat_id")
    }

    df["points"] = df["position"].apply(compute_points)
    df["seat_id"] = df.apply(
        lambda row: history_seat.get((int(row["round"]), row["driver"]), current_driver_seat.get(row["driver"])),
        axis=1
    )
    df["owner"] = df["seat_id"].map(seat_owner).fillna("Unassigned")

    standings = df.groupby("owner")["points"].sum().reset_index()
    standings.rename(columns={"owner": "player_owner"}, inplace=True)
    standings = standings.sort_values(by="points", ascending=False).reset_index(drop=True)
    standings.index += 1

    return standings, df


def classify_dnf_cause(status) -> str:
    """Classify a non-finishing FIA status string into Crash, Mechanical, or Other."""
    if pd.isna(status) or not str(status).strip():
        return "Other / Retired"
    s = str(status).strip().lower()
    if any(k in s for k in CRASH_KEYWORDS):
        return "Crash / Collision"
    if any(k in s for k in MECHANICAL_KEYWORDS):
        return "Mechanical / Reliability"
    return "Other / Retired"


def has_grid_data(df: pd.DataFrame) -> bool:
    return "grid" in df.columns and df["grid"].notna().any()


def has_quali_data(df: pd.DataFrame) -> bool:
    return "quali_pos" in df.columns and df["quali_pos"].notna().any()


def has_status_data(df: pd.DataFrame) -> bool:
    return "status" in df.columns and df["status"].dropna().astype(str).str.strip().ne("").any()


def enrich_results(processed_df: pd.DataFrame) -> pd.DataFrame:
    """
    Add row-level analytics columns:
      - is_dnf, finish_pos
      - grid_eff, x_pts, delta_x_pts, pos_gained (when grid data is present)
      - dnf_cause (when status data is present)
    Gracefully handles pre-backfill CSVs lacking grid/quali_pos/status columns.
    """
    df = processed_df.copy()
    df["is_dnf"] = df["position"].astype(str).str.upper().eq("DNF") | df["position"].isna()
    df["finish_pos"] = pd.to_numeric(df["position"], errors="coerce")

    if has_grid_data(df):
        grid_num = pd.to_numeric(df["grid"], errors="coerce")
        # In Ergast/Jolpica, grid == 0 indicates a pit-lane start -> treat as P22
        df["grid_eff"] = grid_num.apply(lambda g: 22.0 if pd.notna(g) and g == 0 else g)
        df["x_pts"] = df["grid_eff"].apply(lambda g: max(0.0, 23.0 - g) if pd.notna(g) else np.nan)
        df["delta_x_pts"] = df["points"] - df["x_pts"]
        df["pos_gained"] = np.where(~df["is_dnf"] & df["grid_eff"].notna(), df["grid_eff"] - df["finish_pos"], np.nan)
    else:
        df["grid_eff"] = np.nan
        df["x_pts"] = np.nan
        df["delta_x_pts"] = np.nan
        df["pos_gained"] = np.nan

    if has_status_data(df):
        df["dnf_cause"] = np.where(df["is_dnf"], df["status"].apply(classify_dnf_cause), None)
    else:
        df["dnf_cause"] = np.where(df["is_dnf"], "Other / Retired", None)

    return df


def compute_seat_analytics(
    enriched_df: pd.DataFrame,
    config: dict,
    recent_window: int = 5
) -> pd.DataFrame:
    """Compute per-seat performance vs expectations, recent form, and reliability metrics."""
    all_rounds = sorted(enriched_df["round"].dropna().astype(int).unique().tolist())
    recent_rounds = set(all_rounds[-recent_window:]) if all_rounds else set()
    first_round = all_rounds[0] if all_rounds else None

    use_quali = has_quali_data(enriched_df)
    use_grid = has_grid_data(enriched_df)

    # Pre-season baseline per seat from Round 1 Qualifying (fallback to Round 1 Grid)
    r1_baseline_map: Dict[str, float] = {}
    if first_round is not None and (use_quali or use_grid):
        r1_df = enriched_df[enriched_df["round"] == first_round]
        for _, row in r1_df.iterrows():
            sid = row.get("seat_id")
            if not sid:
                continue
            base_pos = None
            if use_quali and pd.notna(row.get("quali_pos")):
                base_pos = float(row["quali_pos"])
            elif use_grid and pd.notna(row.get("grid_eff")):
                base_pos = float(row["grid_eff"])
            if base_pos is not None and base_pos > 0:
                r1_baseline_map[sid] = max(0.0, 23.0 - base_pos)

    records = []
    for seat_id, seat_info in config["seats"].items():
        sdf = enriched_df[enriched_df["seat_id"] == seat_id].sort_values("round")
        races = len(sdf)
        if races == 0:
            continue

        total_pts = float(sdf["points"].sum())
        avg_pts = total_pts / races
        std_pts = float(sdf["points"].std(ddof=0)) if races > 1 else 0.0

        recent_sdf = sdf[sdf["round"].isin(recent_rounds)]
        recent_avg = float(recent_sdf["points"].mean()) if not recent_sdf.empty else avg_pts
        momentum = recent_avg - avg_pts

        dnf_mask = sdf["is_dnf"]
        dnf_count = int(dnf_mask.sum())
        dnf_rate = (dnf_count / races) * 100.0

        dnf_mech = int((sdf["dnf_cause"] == "Mechanical / Reliability").sum())
        dnf_crash = int((sdf["dnf_cause"] == "Crash / Collision").sum())
        dnf_other = int((sdf["dnf_cause"] == "Other / Retired").sum())

        if use_grid and sdf["x_pts"].notna().any():
            total_x_pts = float(sdf["x_pts"].sum())
            avg_x_pts = float(sdf["x_pts"].mean())
            delta_x_pts = float(sdf["delta_x_pts"].sum())
            dnf_pts_lost = float(sdf.loc[dnf_mask, "x_pts"].sum())
            avg_pos_gained = float(sdf["pos_gained"].mean()) if sdf["pos_gained"].notna().any() else np.nan
        else:
            total_x_pts = np.nan
            avg_x_pts = np.nan
            delta_x_pts = np.nan
            dnf_pts_lost = np.nan
            avg_pos_gained = np.nan

        r1_base = r1_baseline_map.get(seat_id, np.nan)
        vs_preseason_avg = (avg_pts - r1_base) if pd.notna(r1_base) else np.nan
        vs_preseason_total = (total_pts - r1_base * races) if pd.notna(r1_base) else np.nan

        # Latest team name for this seat
        latest_team = str(sdf["team"].iloc[-1])

        records.append({
            "seat_id": seat_id,
            "current_driver": seat_info["current_driver"],
            "owner": seat_info["player_owner"],
            "team": latest_team,
            "races": races,
            "total_pts": total_pts,
            "avg_pts": avg_pts,
            "recent_avg": recent_avg,
            "momentum": momentum,
            "std_pts": std_pts,
            "dnf_count": dnf_count,
            "dnf_rate": dnf_rate,
            "dnf_pts_lost": dnf_pts_lost,
            "dnf_mech": dnf_mech,
            "dnf_crash": dnf_crash,
            "dnf_other": dnf_other,
            "total_x_pts": total_x_pts,
            "avg_x_pts": avg_x_pts,
            "delta_x_pts": delta_x_pts,
            "avg_pos_gained": avg_pos_gained,
            "r1_baseline_pts": r1_base,
            "vs_preseason_avg": vs_preseason_avg,
            "vs_preseason_total": vs_preseason_total,
        })

    seat_df = pd.DataFrame(records)
    if not seat_df.empty:
        seat_df = seat_df.sort_values("total_pts", ascending=False).reset_index(drop=True)
    return seat_df


def aggregate_team_analytics(seat_df: pd.DataFrame, group_by: str = "owner") -> pd.DataFrame:
    """
    Aggregate seat-level analytics by Fantasy Owner ('owner') or Real F1 Constructor ('team').
    """
    if seat_df.empty:
        return pd.DataFrame()

    rows = []
    for key, grp in seat_df.groupby(group_by):
        total_starts = int(grp["races"].sum())
        seats_count = len(grp)
        total_pts = float(grp["total_pts"].sum())
        avg_pts_per_race = float(grp["avg_pts"].sum())       # Team's expected total pts per race weekend
        recent_avg_per_race = float(grp["recent_avg"].sum()) # Team's last-5 total pts per race weekend
        momentum_per_race = recent_avg_per_race - avg_pts_per_race

        dnf_count = int(grp["dnf_count"].sum())
        dnf_rate = (dnf_count / total_starts * 100.0) if total_starts > 0 else 0.0
        dnf_mech = int(grp["dnf_mech"].sum())
        dnf_crash = int(grp["dnf_crash"].sum())
        dnf_other = int(grp["dnf_other"].sum())

        has_x = grp["total_x_pts"].notna().any()
        total_x_pts = float(grp["total_x_pts"].sum()) if has_x else np.nan
        delta_x_pts = float(grp["delta_x_pts"].sum()) if has_x else np.nan
        dnf_pts_lost = float(grp["dnf_pts_lost"].sum()) if has_x else np.nan
        avg_pos_gained = float(grp["avg_pos_gained"].mean()) if grp["avg_pos_gained"].notna().any() else np.nan

        pre_valid = grp[grp["r1_baseline_pts"].notna()]
        has_pre = not pre_valid.empty
        r1_baseline_per_race = float(pre_valid["r1_baseline_pts"].sum()) if has_pre else np.nan
        vs_preseason_per_race = float(pre_valid["vs_preseason_avg"].sum()) if has_pre else np.nan
        vs_preseason_total = float(pre_valid["vs_preseason_total"].sum()) if has_pre else np.nan

        rows.append({
            group_by: key,
            "seats": seats_count,
            "starts": total_starts,
            "total_pts": total_pts,
            "avg_pts_per_race": avg_pts_per_race,
            "recent_avg_per_race": recent_avg_per_race,
            "momentum_per_race": momentum_per_race,
            "dnf_count": dnf_count,
            "dnf_rate": dnf_rate,
            "dnf_pts_lost": dnf_pts_lost,
            "dnf_mech": dnf_mech,
            "dnf_crash": dnf_crash,
            "dnf_other": dnf_other,
            "total_x_pts": total_x_pts,
            "delta_x_pts": delta_x_pts,
            "avg_pos_gained": avg_pos_gained,
            "r1_baseline_per_race": r1_baseline_per_race,
            "vs_preseason_per_race": vs_preseason_per_race,
            "vs_preseason_total": vs_preseason_total,
        })

    agg_df = pd.DataFrame(rows).sort_values("total_pts", ascending=False).reset_index(drop=True)
    return agg_df


def run_monte_carlo_simulation(
    enriched_df: pd.DataFrame,
    config: dict,
    total_rounds: int = TOTAL_SEASON_ROUNDS,
    num_simulations: int = 2000,
    recency_weight: float = 0.0,
    recent_window: int = 5,
    seed: Optional[int] = None
) -> dict:
    """
    Upgraded seat-based Monte Carlo simulator:
      - Models Empirical-Bayes smoothed per-seat DNF probabilities.
      - Samples surviving cars' race performance from Normal(mu_seat, sigma_seat),
        blending full-season and recent-form pace via `recency_weight` in [0, 1].
      - Awards MusCup points max(0, 23 - rank) to finishers and 0 to DNFs.
      - Computes championship finish probabilities (1st-4th) across the 4 league owners.
    """
    completed_rounds = int(enriched_df["round"].nunique()) if not enriched_df.empty else 0
    remaining_races = max(0, total_rounds - completed_rounds)

    current_totals = enriched_df.groupby("owner")["points"].sum().to_dict()
    for p in ALL_OWNERS:
        current_totals.setdefault(p, 0)

    if remaining_races == 0:
        return {
            "remaining_races": 0,
            "sim_df": pd.DataFrame(),
            "finish_matrix": pd.DataFrame(),
            "summary_df": pd.DataFrame(),
        }

    rng = np.random.default_rng(seed)
    active_seats = list(config["seats"].keys())
    n_seats = len(active_seats)

    all_rounds = sorted(enriched_df["round"].dropna().astype(int).unique().tolist())
    recent_rounds = set(all_rounds[-recent_window:]) if all_rounds else set()

    # League-wide priors for Empirical Bayes smoothing
    league_dnf_rate = float(enriched_df["is_dnf"].mean()) if len(enriched_df) > 0 else 0.15
    finished_all = enriched_df[~enriched_df["is_dnf"]]
    league_finish_mean = float(finished_all["points"].mean()) if not finished_all.empty else 11.5
    league_finish_std = float(finished_all["points"].std(ddof=0)) if len(finished_all) > 1 else 4.0

    dnf_probs = np.zeros(n_seats, dtype=float)
    mus = np.zeros(n_seats, dtype=float)
    sigmas = np.zeros(n_seats, dtype=float)
    seat_owner_idx = np.zeros(n_seats, dtype=int)
    owner_to_idx = {p: i for i, p in enumerate(ALL_OWNERS)}

    prior_strength = 1.5
    for idx, seat_id in enumerate(active_seats):
        owner = config["seats"][seat_id]["player_owner"]
        seat_owner_idx[idx] = owner_to_idx.get(owner, owner_to_idx["Unassigned"])

        sdf = enriched_df[enriched_df["seat_id"] == seat_id]
        n_starts = len(sdf)
        n_dnfs = int(sdf["is_dnf"].sum())
        dnf_probs[idx] = (n_dnfs + prior_strength * league_dnf_rate) / (n_starts + prior_strength)

        fin = sdf[~sdf["is_dnf"]]
        if not fin.empty:
            full_mu = float(fin["points"].mean())
            full_sigma = float(fin["points"].std(ddof=0)) if len(fin) > 1 else league_finish_std * 0.6
            rec_fin = fin[fin["round"].isin(recent_rounds)]
            rec_mu = float(rec_fin["points"].mean()) if not rec_fin.empty else full_mu
            blended_mu = (1.0 - recency_weight) * full_mu + recency_weight * rec_mu
        else:
            blended_mu = league_finish_mean * 0.5
            full_sigma = league_finish_std * 0.7

        mus[idx] = blended_mu
        sigmas[idx] = max(1.5, full_sigma)

    # Vectorized simulation: shape (num_simulations, remaining_races, n_seats)
    dnf_draws = rng.random((num_simulations, remaining_races, n_seats)) < dnf_probs[None, None, :]
    perf_scores = rng.normal(loc=mus[None, None, :], scale=sigmas[None, None, :], size=(num_simulations, remaining_races, n_seats))
    # Force DNF cars below all finishers
    perf_scores = np.where(dnf_draws, -1e9, perf_scores)

    # Rank descending along seat axis: rank 0 -> P1 (22 pts), rank 1 -> P2 (21 pts), ...
    order = np.argsort(-perf_scores, axis=2)
    ranks = np.empty_like(order)
    sim_idx = np.arange(num_simulations)[:, None, None]
    race_idx = np.arange(remaining_races)[None, :, None]
    ranks[sim_idx, race_idx, order] = np.arange(n_seats)[None, None, :]

    pts_awarded = np.where(dnf_draws, 0, np.maximum(0, 22 - ranks))
    seat_sim_totals = pts_awarded.sum(axis=1)  # shape (num_simulations, n_seats)

    # Aggregate simulated seat points into owner totals
    sim_data = {}
    for o_idx, player in enumerate(ALL_OWNERS):
        mask = seat_owner_idx == o_idx
        added = seat_sim_totals[:, mask].sum(axis=1) if mask.any() else np.zeros(num_simulations, dtype=int)
        sim_data[player] = added + current_totals[player]

    sim_df = pd.DataFrame(sim_data)

    # Championship Finish Position Matrix (1st - 4th) across the 4 league owners only
    league_vals = sim_df[LEAGUE_OWNERS].to_numpy(dtype=float)
    # Tiny random jitter to break exact integer ties fairly
    jitter = rng.uniform(0.0, 1e-6, size=league_vals.shape)
    league_order = np.argsort(-(league_vals + jitter), axis=1)
    league_ranks = np.empty_like(league_order)
    league_ranks[np.arange(num_simulations)[:, None], league_order] = np.arange(len(LEAGUE_OWNERS))[None, :]

    finish_rows = []
    summary_rows = []
    for p_idx, player in enumerate(LEAGUE_OWNERS):
        p_ranks = league_ranks[:, p_idx]
        probs = [(p_ranks == pos).mean() * 100.0 for pos in range(len(LEAGUE_OWNERS))]
        finish_rows.append({
            "Player": player,
            "1st (%)": probs[0],
            "2nd (%)": probs[1],
            "3rd (%)": probs[2],
            "4th (%)": probs[3],
        })
        vals = sim_df[player].to_numpy(dtype=float)
        summary_rows.append({
            "Player": player,
            "Current Points": int(current_totals[player]),
            "Projected Mean": float(vals.mean()),
            "P10 (Floor)": float(np.percentile(vals, 10)),
            "P50 (Median)": float(np.percentile(vals, 50)),
            "P90 (Ceiling)": float(np.percentile(vals, 90)),
            "Win Probability (%)": probs[0],
        })

    finish_matrix = pd.DataFrame(finish_rows).sort_values("1st (%)", ascending=False).reset_index(drop=True)
    summary_df = pd.DataFrame(summary_rows).sort_values("Projected Mean", ascending=False).reset_index(drop=True)

    return {
        "remaining_races": remaining_races,
        "sim_df": sim_df,
        "finish_matrix": finish_matrix,
        "summary_df": summary_df,
    }
