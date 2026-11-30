import json
import unittest
import numpy as np
import pandas as pd

from analytics import (
    LEAGUE_OWNERS,
    TOTAL_SEASON_ROUNDS,
    aggregate_team_analytics,
    classify_dnf_cause,
    compute_points,
    compute_seat_analytics,
    enrich_results,
    has_grid_data,
    has_quali_data,
    has_status_data,
    process_standings,
    run_monte_carlo_simulation,
)


class TestMusCupAnalytics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open("seats_config.json", "r") as f:
            cls.config = json.load(f)
        cls.raw_df = pd.read_csv("race_results.csv")
        cls.standings, cls.processed = process_standings(cls.config, cls.raw_df)
        cls.enriched = enrich_results(cls.processed)

    def test_audited_standings_exact(self):
        totals = self.standings.set_index("player_owner")["points"].to_dict()
        self.assertEqual(totals["Chief"], 1435)
        self.assertEqual(totals["Stuebe"], 1277)
        self.assertEqual(totals["Carly"], 1098)
        self.assertEqual(totals["Kennedy"], 1062)
        self.assertEqual(totals["Unassigned"], 161)

    def test_classify_dnf_cause(self):
        self.assertEqual(classify_dnf_cause("Collision"), "Crash / Collision")
        self.assertEqual(classify_dnf_cause("Accident"), "Crash / Collision")
        self.assertEqual(classify_dnf_cause("Spun off"), "Crash / Collision")
        self.assertEqual(classify_dnf_cause("Engine"), "Mechanical / Reliability")
        self.assertEqual(classify_dnf_cause("Hydraulics"), "Mechanical / Reliability")
        self.assertEqual(classify_dnf_cause("Gearbox"), "Mechanical / Reliability")
        self.assertEqual(classify_dnf_cause("Retired"), "Other / Retired")
        self.assertEqual(classify_dnf_cause("Did not start"), "Other / Retired")
        self.assertEqual(classify_dnf_cause(None), "Other / Retired")

    def test_pre_backfill_graceful_fallback(self):
        # Current race_results.csv has 5 columns until GitHub Action backfills grid/quali_pos/status
        seat_df = compute_seat_analytics(self.enriched, self.config, recent_window=5)
        self.assertEqual(len(seat_df), 22)
        owner_df = aggregate_team_analytics(seat_df, group_by="owner")
        self.assertEqual(set(owner_df["owner"]), set(LEAGUE_OWNERS + ["Unassigned"]))
        team_df = aggregate_team_analytics(seat_df, group_by="team")
        self.assertEqual(len(team_df), 11)

    def test_enriched_grid_quali_status_metrics(self):
        # Simulate backfilled columns on top of real processed results
        df = self.processed.copy()
        df["grid"] = [((i % 22) + 1) for i in range(len(df))]
        # Pit-lane start edge case: grid == 0 -> treated as P22 (xPts = 1)
        df.loc[df.index[0], "grid"] = 0
        df["quali_pos"] = [((i % 22) + 1) for i in range(len(df))]
        df["status"] = np.where(df["position"].astype(str) == "DNF", "Engine", "Finished")
        # Mark one DNF as collision
        dnf_indices = df[df["position"].astype(str) == "DNF"].index
        if len(dnf_indices) > 0:
            df.loc[dnf_indices[0], "status"] = "Collision"

        enr = enrich_results(df)
        self.assertTrue(has_grid_data(enr))
        self.assertTrue(has_quali_data(enr))
        self.assertTrue(has_status_data(enr))
        self.assertEqual(enr.loc[enr.index[0], "grid_eff"], 22.0)
        self.assertEqual(enr.loc[enr.index[0], "x_pts"], 1.0)

        seat_df = compute_seat_analytics(enr, self.config, recent_window=5)
        self.assertTrue(seat_df["total_x_pts"].notna().all())
        self.assertTrue(seat_df["r1_baseline_pts"].notna().all())
        self.assertGreater(seat_df["dnf_mech"].sum(), 0)
        self.assertEqual(seat_df["dnf_crash"].sum(), 1)

        owner_df = aggregate_team_analytics(seat_df, group_by="owner")
        self.assertTrue(owner_df["delta_x_pts"].notna().all())
        self.assertTrue(owner_df["vs_preseason_per_race"].notna().all())

    def test_upgraded_monte_carlo_simulation(self):
        out_full = run_monte_carlo_simulation(
            self.enriched,
            self.config,
            total_rounds=TOTAL_SEASON_ROUNDS,
            num_simulations=1000,
            recency_weight=0.0,
            seed=42,
        )
        out_recent = run_monte_carlo_simulation(
            self.enriched,
            self.config,
            total_rounds=TOTAL_SEASON_ROUNDS,
            num_simulations=1000,
            recency_weight=1.0,
            seed=42,
        )
        self.assertEqual(out_full["remaining_races"], 2)
        self.assertEqual(len(out_full["sim_df"]), 1000)

        fm = out_full["finish_matrix"]
        self.assertEqual(set(fm["Player"]), set(LEAGUE_OWNERS))
        # Each player's 1st..4th probabilities sum to ~100%
        for _, row in fm.iterrows():
            total_p = row["1st (%)"] + row["2nd (%)"] + row["3rd (%)"] + row["4th (%)"]
            self.assertAlmostEqual(total_p, 100.0, places=5)
        # Each position column sums to ~100% across the 4 owners
        for col in ["1st (%)", "2nd (%)", "3rd (%)", "4th (%)"]:
            self.assertAlmostEqual(fm[col].sum(), 100.0, places=5)

        # Projected floor <= median <= ceiling
        summ = out_full["summary_df"]
        for _, row in summ.iterrows():
            self.assertLessEqual(row["P10 (Floor)"], row["P50 (Median)"])
            self.assertLessEqual(row["P50 (Median)"], row["P90 (Ceiling)"])
            self.assertGreaterEqual(row["P10 (Floor)"], row["Current Points"])

        # Recency weighting changes projections
        mean_full = out_full["summary_df"].set_index("Player")["Projected Mean"].to_dict()
        mean_rec = out_recent["summary_df"].set_index("Player")["Projected Mean"].to_dict()
        self.assertNotEqual(mean_full, mean_rec)


if __name__ == "__main__":
    unittest.main()
