import os
import json
import requests
import pandas as pd
import base64
from io import StringIO
import sys
import time
import unicodedata

# Configuration Setup
GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
CONFIG_PATH = "seats_config.json"
RESULTS_PATH = "race_results.csv"

HEADERS = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json"
}

def normalize_string(s):
    return unicodedata.normalize('NFKD', s).encode('ASCII', 'ignore').decode('utf-8').lower()

def get_team_key(api_team_name):
    t = api_team_name.lower().replace(" ", "")
    if "redbull" in t: return "red_bull"
    if "mercedes" in t: return "mercedes"
    if "mclaren" in t: return "mclaren"
    if "ferrari" in t: return "ferrari"
    if "williams" in t: return "williams"
    if "alpine" in t: return "alpine"
    if "haas" in t: return "haas"
    if "aston" in t: return "aston_martin"
    if "audi" in t or "sauber" in t or "alfaromeo" in t: return "audi"
    # --- FIX: Changed '==' to 'in' so 'rbf1team' is successfully caught ---
    if "rb" in t or "alphatauri" in t or "racingbulls" in t: return "racing_bulls"
    if "cadillac" in t or "andretti" in t: return "cadillac"
    return t

def fetch_file_from_github(path, is_json=True):
    url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{path}"
    res = requests.get(url, headers=HEADERS)
    if res.status_code == 200:
        content = base64.b64decode(res.json()["content"]).decode("utf-8")
        if is_json:
            return json.loads(content), res.json()["sha"]
        else:
            return pd.read_csv(StringIO(content)), res.json()["sha"]
    return (None, None) if is_json else (pd.DataFrame(), None)

def push_file_to_github(path, content_str, sha, message):
    url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{path}"
    payload = {
        "message": message,
        "content": base64.b64encode(content_str.encode("utf-8")).decode("utf-8")
    }
    if sha:
        payload["sha"] = sha
    requests.put(url, json=payload, headers=HEADERS)

def fetch_qualifying_positions(round_num):
    """Fetch official qualifying positions for a given round from Jolpica API."""
    try:
        q_url = f"https://api.jolpi.ca/ergast/f1/current/{round_num}/qualifying.json"
        res = requests.get(q_url, timeout=15)
        if res.status_code != 200:
            return {}
        races = res.json().get("MRData", {}).get("RaceTable", {}).get("Races", [])
        if not races:
            return {}
        quali_map = {}
        for q in races[0].get("QualifyingResults", []):
            d_name = f"{q['Driver']['givenName']} {q['Driver']['familyName']}"
            pos_val = q.get("position")
            if pos_val is not None:
                quali_map[d_name] = int(float(pos_val))
        return quali_map
    except Exception:
        return {}

def ingest_latest_race():
    print("Starting Jolpica API ingestion sequence with Seat-Inheritance & Analytics Enrichment...")
    config, config_sha = fetch_file_from_github(CONFIG_PATH, is_json=True)
    if not config:
        sys.exit(1)
    
    existing_df, csv_sha = fetch_file_from_github(RESULTS_PATH, is_json=False)
    enriched_cols = ["grid", "quali_pos", "status"]
    if not existing_df.empty:
        existing_df["position"] = existing_df["position"].astype("object")
        for col in enriched_cols:
            if col not in existing_df.columns:
                existing_df[col] = pd.Series([pd.NA] * len(existing_df), dtype="object")
            elif col == "status":
                existing_df[col] = existing_df[col].astype("object")
            else:
                existing_df[col] = existing_df[col].astype("object")

    all_new_results = []
    config_updated = False
    results_updated = False

    for round_num in range(1, 25):
        time.sleep(1) 
        api_url = f"https://api.jolpi.ca/ergast/f1/current/{round_num}/results.json"
        response = requests.get(api_url, timeout=15)
        if response.status_code != 200:
            break
            
        race_data = response.json().get("MRData", {}).get("RaceTable", {}).get("Races", [])
        if not race_data:
            break 
            
        race = race_data[0]
        round_id = int(race["round"])
        race_id = race["raceName"].lower().replace(" ", "_")
        
        historical_rounds = {int(h.get("round")) for h in config.get("history", []) if h.get("round") is not None}

        # Check if we need qualifying data (either new round or missing quali_pos in existing_df)
        need_quali = round_id not in historical_rounds
        if not need_quali and not existing_df.empty:
            round_rows = existing_df[existing_df["round"] == round_id]
            if round_rows["quali_pos"].isna().any():
                need_quali = True
        quali_map = fetch_qualifying_positions(round_num) if need_quali else {}
        if need_quali:
            time.sleep(0.5)
        
        team_drivers = {}
        api_meta_by_driver = {}
        for r in race.get("Results", []):
            driver_name = f"{r['Driver']['givenName']} {r['Driver']['familyName']}"
            last_name = r['Driver']['familyName']
            team_name = r["Constructor"]["name"]
            team_key = get_team_key(team_name)
            
            # --- STRICT DNF ENFORCEMENT ---
            raw_status = str(r.get("status", "")).strip()
            status_lower = raw_status.lower()
            if "lap" in status_lower or status_lower == "finished":
                pos_val = r.get("position")
                position = int(float(pos_val)) if pos_val else "DNF"
            else:
                position = "DNF"

            grid_raw = r.get("grid")
            try:
                grid_val = int(float(grid_raw)) if grid_raw is not None and str(grid_raw).strip() != "" else None
            except Exception:
                grid_val = None

            quali_val = quali_map.get(driver_name)

            api_meta_by_driver[driver_name] = {
                "position": str(position),
                "grid": grid_val,
                "quali_pos": quali_val,
                "status": raw_status
            }
            team_drivers.setdefault(team_key, []).append({
                "driver_name": driver_name,
                "last_name": last_name,
                "position": position,
                "team_name": team_name,
                "grid": grid_val,
                "quali_pos": quali_val,
                "status": raw_status
            })

        if round_id in historical_rounds:
            # Reconcile retroactive FIA position changes and backfill grid/quali_pos/status
            if not existing_df.empty:
                round_mask = existing_df["round"] == round_id
                for idx, row in existing_df[round_mask].iterrows():
                    drv = row["driver"]
                    if drv in api_meta_by_driver:
                        meta = api_meta_by_driver[drv]
                        old_pos = str(row["position"])
                        if old_pos != meta["position"]:
                            print(f"  -> Retroactive update R{round_id} ({race_id}): {drv} {old_pos} -> {meta['position']}")
                            existing_df.at[idx, "position"] = meta["position"]
                            results_updated = True
                        if pd.isna(row["grid"]) and meta["grid"] is not None:
                            existing_df.at[idx, "grid"] = meta["grid"]
                            results_updated = True
                        if pd.isna(row["quali_pos"]) and meta["quali_pos"] is not None:
                            existing_df.at[idx, "quali_pos"] = meta["quali_pos"]
                            results_updated = True
                        if (pd.isna(row["status"]) or str(row["status"]).strip() == "") and meta["status"]:
                            existing_df.at[idx, "status"] = meta["status"]
                            results_updated = True
            continue
            
        print(f"Catching up Round {round_id}: {race_id}")
        config_updated = True
        results_updated = True

        for team_key, drivers_list in team_drivers.items():
            team_seats = sorted([k for k in config["seats"].keys() if k.startswith(team_key + "_")])
            unmatched_drivers = []
            
            for d_info in drivers_list:
                placed = False
                for s in team_seats:
                    current_d = config["seats"][s]["current_driver"]
                    if normalize_string(d_info["last_name"]) in normalize_string(current_d) or normalize_string(current_d.split()[-1]) in normalize_string(d_info["last_name"]):
                        config["seats"][s]["current_driver"] = d_info["driver_name"] 
                        placed = True
                        all_new_results.append({
                            "race_id": race_id, "round": round_id, 
                            "driver": d_info["driver_name"], "team": d_info["team_name"], 
                            "position": d_info["position"],
                            "grid": d_info["grid"],
                            "quali_pos": d_info["quali_pos"],
                            "status": d_info["status"]
                        })
                        break
                if not placed:
                    unmatched_drivers.append(d_info)
                    
            for s in team_seats:
                current_d = config["seats"][s]["current_driver"]
                is_in_race = any(normalize_string(current_d.split()[-1]) in normalize_string(dr["last_name"]) for dr in drivers_list)
                
                if not is_in_race and unmatched_drivers:
                    new_d_info = unmatched_drivers.pop(0)
                    print(f"  -> Mid-Season Swap: {new_d_info['driver_name']} takes over {s} from {current_d}")
                    config["seats"][s]["current_driver"] = new_d_info["driver_name"]
                    
                    all_new_results.append({
                        "race_id": race_id, "round": round_id, 
                        "driver": new_d_info["driver_name"], "team": new_d_info["team_name"], 
                        "position": new_d_info["position"],
                        "grid": new_d_info["grid"],
                        "quali_pos": new_d_info["quali_pos"],
                        "status": new_d_info["status"]
                    })

        for seat_key, seat_data in config["seats"].items():
            config["history"].append({
                "round": round_id,
                "seat_id": seat_key,
                "driver": seat_data["current_driver"]
            })
            
    if config_updated:
        push_file_to_github(CONFIG_PATH, json.dumps(config, indent=2), config_sha, "Ingested configurations")
    if results_updated:
        if all_new_results:
            new_results_df = pd.DataFrame(all_new_results)
            final_df = pd.concat([existing_df, new_results_df], ignore_index=True) if not existing_df.empty else new_results_df
        else:
            final_df = existing_df
        push_file_to_github(RESULTS_PATH, final_df.to_csv(index=False), csv_sha, "Appended race results")
        print("Catch-up complete!")

if __name__ == "__main__":
    ingest_latest_race()
