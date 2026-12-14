#!/usr/bin/env python3
"""First-Five Grid: merge three desk sources into candidate_sites_merged.csv. Local files only; no network calls.

  python merge_desk_sites.py

Sources, in priority order (an earlier source keeps its site_id and coordinates when records are merged):
  1. candidate_sites.csv                       (never modified)
  2. round5_candidate_register.csv             rows that have both latitude and longitude
  3. outputs/osm_facility_review/facilities_near_modelled_stretch.csv   fuel and restaurant rows (OSM pins)

EVERY SITE IS AN UNVERIFIED DESK CANDIDATE: a locator listing, a register row or an OSM pin. None has been visited
and nothing here shows a site exists on the ground, is open, or could respond.

Rules:
  - A register row with the same site_id as a candidate site is the same record; a coordinate difference is kept
    as a conflict note and the candidate_sites.csv coordinates stay.
  - Otherwise, records of the same type from DIFFERENT sources within 150 m are treated as one place. Matching is
    one-to-one, nearest pair first. Two records from the same source are never merged; such pairs within 150 m
    are listed as kept separate.
  - F014 is sensitivity_only whatever its distance (approximate coordinates). A register note saying
    "sensitivity only" is honoured. candidate_sites.csv's own sensitivity_only flags are kept.
  - Any site more than 300 m from the modelled stretch (either carriageway line) is sensitivity_only, except S29
    and S30, which are exempt (beyond the northern end but on the same road).
  - pos_km in the merged file is the site's projected position along the northbound modelled stretch.
  - Rows without coordinates are written out with their notes. Nothing is geocoded or guessed.

Also writes candidate_sites_merged_visual.csv: the same list with S28 and S26 sensitivity_only, because no station
structure was visible at their pins in satellite imagery of unknown date (visual desk evidence, not a field visit).
The five visual columns are filled from evidence/site_visual_assessments.csv for the sites that report assessed.

Writes candidate_sites_merged.csv and, in outputs/desk_merged/: round5_register_counts.csv,
round5_rows_without_coordinates.csv, merge_log.csv, site_distances.csv.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from review_osm_facilities import Line

SAME_PLACE_M = 150.0
OFF_STRETCH_M = 300.0
ALWAYS_SENSITIVITY = {"F014": "coordinates are approximate (register note); sensitivity_only whatever its distance"}
# Sites kept as main although they are more than 300 m from the modelled stretch (team decision, 14 Dec 2026).
EXEMPT_FROM_OFF_STRETCH_RULE = {
    "S29": "beyond the northern end of the modelled stretch but on the same road; exempt from the 300 m rule",
    "S30": "beyond the northern end of the modelled stretch but on the same road; exempt from the 300 m rule",
}
# Visual desk evidence (evidence/site_visual_assessments.csv): AI-assisted inspection of satellite imagery of unknown
# capture date, spot-checked by a team member. Not a field visit. The five columns below are filled only for the
# sites the report assessed.
VISUAL_COLUMNS = ["visual_status", "alignment_observed", "side_observed", "inspection_confidence", "inspected_on"]
# Second site list: these sites are sensitivity_only because no station structure was visible at the pin.
VISUAL_SENSITIVITY = {
    sid: ("no station structure visible at the pin in imagery of unknown date; walled cleared plot with a POI label only; "
          "browser agent observation confirmed by a team member's spot check; may have been built since")
    for sid in ("S28", "S26")
}
STATUS = "unverified desk candidate; not visited"
SRC_CAND, SRC_REG, SRC_OSM = "candidate_sites.csv", "round5 register", "OSM pin (Overpass 2026-12-14)"


def dist_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(a))


def kind(t: str) -> str:
    t = str(t).strip().lower()
    return "toll" if t.startswith("toll") else t


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(here / "candidate_sites_merged.csv"))
    ap.add_argument("--report-dir", default=str(here / "outputs" / "desk_merged"))
    args = ap.parse_args()
    rep = Path(args.report_dir); rep.mkdir(parents=True, exist_ok=True)
    cand = pd.read_csv(here / "candidate_sites.csv", keep_default_na=False)
    reg = pd.read_csv(here / "round5_candidate_register.csv", dtype=str, keep_default_na=False)
    osm = pd.read_csv(here / "outputs" / "osm_facility_review" / "facilities_near_modelled_stretch.csv", keep_default_na=False)
    osm = osm[osm.facility_type.isin(["fuel", "restaurant"])].reset_index(drop=True)

    # Step 1: counts in the register (site records only).
    has_xy = (reg.latitude != "") & (reg.longitude != "")
    counts = (reg.assign(has_coordinates=np.where(has_xy, "with latitude and longitude", "without coordinates"))
              .groupby(["facility_type", "has_coordinates"]).size().unstack(fill_value=0))
    counts["total"] = counts.sum(axis=1)
    counts.loc["ALL TYPES"] = counts.sum()
    counts.to_csv(rep / "round5_register_counts.csv")
    # Step 2: rows without coordinates, as given.
    reg[~has_xy].to_csv(rep / "round5_rows_without_coordinates.csv", index=False)

    sites, log = [], []
    for r in cand.to_dict("records"):
        sites.append({"site_id": str(r["site_id"]), "name": r["name"], "facility_type": r["facility_type"], "latitude": float(r["latitude"]),
                      "longitude": float(r["longitude"]), "source_url": r["source_url"], "opening_hours_listed": r["opening_hours_listed"],
                      "model_use": r["model_use"], "pos_km": r["pos_km"], "sources": [SRC_CAND], "merged_from": [], "reasons": [],
                      "notes": r["notes"], "register_notes": "", "osm_ref": ""})
        if r["model_use"] != "main":
            sites[-1]["reasons"].append(f"{r['model_use']} in candidate_sites.csv")
    by_id = {s["site_id"]: s for s in sites}

    def near_pairs(new_rows: list[dict], source: str) -> dict[int, tuple[dict, float]]:
        """One-to-one nearest matching between new rows and existing sites that have no record from this source yet."""
        pairs = []
        for i, n in enumerate(new_rows):
            for s in sites:
                if source in s["sources"] or kind(s["facility_type"]) != kind(n["facility_type"]):
                    continue
                d = dist_m(n["latitude"], n["longitude"], s["latitude"], s["longitude"])
                if d <= SAME_PLACE_M:
                    pairs.append((d, i, s["site_id"]))
        taken_new, taken_site, out = set(), set(), {}
        for d, i, sid in sorted(pairs):
            if i in taken_new or sid in taken_site:
                if i not in taken_new:
                    log.append({"action": "KEPT SEPARATE", "kept_site_id": sid, "other_record": new_rows[i]["label"], "type": new_rows[i]["facility_type"],
                                "distance_m": round(d, 1), "detail": f"within {SAME_PLACE_M:g} m, but {sid} was already matched to a nearer {source} record"})
                continue
            taken_new.add(i); taken_site.add(sid); out[i] = (by_id[sid], d)
        return out

    # Source 2: register rows with coordinates.
    new_reg = []
    for r in reg[has_xy].to_dict("records"):
        lat, lon = float(r["latitude"]), float(r["longitude"])
        if r["site_id"] in by_id:
            s = by_id[r["site_id"]]
            d = dist_m(lat, lon, s["latitude"], s["longitude"])
            s["sources"].append(SRC_REG); s["register_notes"] = r["notes"]
            if d > 1.0:
                s["notes"] += f"; COORDINATE CONFLICT: round5 register gives {r['latitude']} {r['longitude']} ({d:.0f} m away); candidate_sites.csv coordinates kept"
                log.append({"action": "SAME SITE_ID, COORDINATE CONFLICT", "kept_site_id": s["site_id"], "other_record": f"register {r['site_id']}", "type": r["facility_type"],
                            "distance_m": round(d, 1), "detail": f"register pair {r['latitude']} {r['longitude']} recorded in the note; candidate_sites.csv coordinates kept"})
            else:
                log.append({"action": "SAME SITE_ID", "kept_site_id": s["site_id"], "other_record": f"register {r['site_id']}", "type": r["facility_type"],
                            "distance_m": round(d, 1), "detail": "same record in both files; coordinates agree"})
        else:
            new_reg.append({**r, "latitude": lat, "longitude": lon, "label": f"register {r['site_id']}"})
    matched = near_pairs(new_reg, SRC_REG)
    for i, r in enumerate(new_reg):
        if i in matched:
            s, d = matched[i]
            s["sources"].append(SRC_REG); s["merged_from"].append(r["site_id"]); s["register_notes"] = r["notes"]
            log.append({"action": "MERGED (same type within 150 m)", "kept_site_id": s["site_id"], "other_record": r["label"], "type": r["facility_type"],
                        "distance_m": round(d, 1), "detail": f"register name: {r['name']}; register coordinates {r['latitude']} {r['longitude']}; kept {s['site_id']} coordinates"})
            continue
        s = {"site_id": r["site_id"], "name": r["name"], "facility_type": r["facility_type"], "latitude": r["latitude"], "longitude": r["longitude"],
             "source_url": r["source_url"], "opening_hours_listed": r["opening_hours_listed"], "model_use": "main", "pos_km": "",
             "sources": [SRC_REG], "merged_from": [], "reasons": [], "notes": r["notes"], "register_notes": r["notes"], "osm_ref": ""}
        if "sensitivity only" in r["notes"].lower():
            s["model_use"] = "sensitivity_only"; s["reasons"].append("register note says sensitivity only")
        sites.append(s); by_id[s["site_id"]] = s

    # Source 3: OSM fuel and restaurant pins.
    new_osm = [{"label": f"OSM {r['osm_key']} ({r['name'] or 'unnamed'})", "facility_type": r["facility_type"], "latitude": float(r["latitude"]),
                "longitude": float(r["longitude"]), "osm_key": r["osm_key"], "name": r["name"], "brand": r["brand"], "osm_url": r["osm_url"],
                "opening_hours": r["opening_hours"]} for r in osm.to_dict("records")]
    matched = near_pairs(new_osm, SRC_OSM)
    for i, r in enumerate(new_osm):
        if i in matched:
            s, d = matched[i]
            s["sources"].append(SRC_OSM); s["merged_from"].append(r["osm_key"]); s["osm_ref"] = r["osm_url"]
            log.append({"action": "MERGED (same type within 150 m)", "kept_site_id": s["site_id"], "other_record": r["label"], "type": r["facility_type"],
                        "distance_m": round(d, 1), "detail": f"OSM pin at {r['latitude']} {r['longitude']}; kept {s['site_id']} coordinates"})
            continue
        sid = "OSM_" + r["osm_key"].replace("node/", "n").replace("way/", "w").replace("relation/", "r")
        s = {"site_id": sid, "name": r["name"] or f"unnamed {r['facility_type']} ({r['osm_key']})", "facility_type": r["facility_type"],
             "latitude": r["latitude"], "longitude": r["longitude"], "source_url": r["osm_url"], "opening_hours_listed": r["opening_hours"],
             "model_use": "main", "pos_km": "", "sources": [SRC_OSM], "merged_from": [], "reasons": [],
             "notes": "OSM pin; lead for a field check" + (f"; brand tag {r['brand']}" if r["brand"] else ""), "register_notes": "", "osm_ref": r["osm_url"]}
        sites.append(s); by_id[sid] = s
    # Same-source pairs of the same type within 150 m: kept separate, listed so they can be checked.
    for a in range(len(sites)):
        for b in range(a + 1, len(sites)):
            A, B = sites[a], sites[b]
            if kind(A["facility_type"]) == kind(B["facility_type"]) and set(A["sources"]) & set(B["sources"]):
                d = dist_m(A["latitude"], A["longitude"], B["latitude"], B["longitude"])
                if d <= SAME_PLACE_M:
                    log.append({"action": "KEPT SEPARATE", "kept_site_id": A["site_id"], "other_record": B["site_id"], "type": A["facility_type"],
                                "distance_m": round(d, 1), "detail": "same source lists both; two records from one source are not merged"})

    # Distance to the modelled stretch and the 300 m rule.
    lines = {}
    for d in ("northbound", "southbound"):
        xy = np.asarray(json.loads((here / "routing_output" / f"corridor_{d}.geojson").read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"], float)
        lines[d] = Line(xy[:, 1], xy[:, 0])
    for s in sites:
        pr = {d: ln.project(s["latitude"], s["longitude"]) for d, ln in lines.items()}
        s["distance_to_modelled_stretch_m"] = round(min(p[1] for p in pr.values()), 1)
        s["nearest_point_northbound_km"] = round(pr["northbound"][0], 2)
        s["nearest_point_southbound_km"] = round(pr["southbound"][0], 2)
        if s["site_id"] in ALWAYS_SENSITIVITY:
            s["reasons"].append(ALWAYS_SENSITIVITY[s["site_id"]])
        if s["site_id"] in EXEMPT_FROM_OFF_STRETCH_RULE:
            s["notes"] += "; " + EXEMPT_FROM_OFF_STRETCH_RULE[s["site_id"]]
        elif s["distance_to_modelled_stretch_m"] > OFF_STRETCH_M:
            s["reasons"].append(f"more than {OFF_STRETCH_M:g} m from the modelled stretch ({s['distance_to_modelled_stretch_m']:.0f} m)")
        if s["reasons"]:
            s["model_use"] = "sensitivity_only"
    rows = [{"site_id": s["site_id"], "name": s["name"], "facility_type": s["facility_type"], "latitude": s["latitude"], "longitude": s["longitude"],
             "source_url": s["source_url"], "opening_hours_listed": s["opening_hours_listed"],
             # pos_km here is each site's projected position along the northbound modelled stretch (km from its southern
             # end), so every merged site has one and the evenly spaced baseline can be computed. It is not chainage.
             "pos_km": s["nearest_point_northbound_km"], "pos_km_basis": "projection onto the northbound modelled stretch; not official chainage",
             "pos_km_in_candidate_sites": s["pos_km"], "model_use": s["model_use"],
             "model_use_reason": " | ".join(s["reasons"]), "provenance": " + ".join(s["sources"]), "merged_from": " | ".join(s["merged_from"]),
             "distance_to_modelled_stretch_m": s["distance_to_modelled_stretch_m"], "nearest_point_northbound_km": s["nearest_point_northbound_km"],
             "nearest_point_southbound_km": s["nearest_point_southbound_km"], "status": STATUS, "field_verification": "not verified",
             "notes": s["notes"], "register_notes": s["register_notes"], "osm_ref": s["osm_ref"]} for s in sites]
    merged = pd.DataFrame(rows).sort_values("nearest_point_northbound_km", kind="stable").reset_index(drop=True)
    for col in VISUAL_COLUMNS:
        merged[col] = ""
    vis_path = here / "evidence" / "site_visual_assessments.csv"
    if vis_path.exists():
        vis = pd.read_csv(vis_path, dtype=str, keep_default_na=False).set_index("site_id")
        for sid in vis.index:
            if sid in set(merged.site_id):
                for col in VISUAL_COLUMNS:
                    merged.loc[merged.site_id.eq(sid), col] = vis.at[sid, col]
    merged.to_csv(args.out, index=False)
    # Same list with the visually unbuilt pins moved out of the main set. No record is deleted.
    visual = merged.copy()
    for sid, reason in VISUAL_SENSITIVITY.items():
        m = visual.site_id.eq(sid)
        visual.loc[m, "model_use"] = "sensitivity_only"
        visual.loc[m, "model_use_reason"] = [(old + " | " if old else "") + reason for old in visual.loc[m, "model_use_reason"]]
    visual.to_csv(Path(args.out).with_name(Path(args.out).stem + "_visual.csv"), index=False)
    pd.DataFrame(log, columns=["action", "kept_site_id", "other_record", "type", "distance_m", "detail"]).to_csv(rep / "merge_log.csv", index=False)
    merged[["site_id", "name", "facility_type", "provenance", "distance_to_modelled_stretch_m", "nearest_point_northbound_km", "nearest_point_southbound_km",
            "model_use", "model_use_reason", "status"]].to_csv(rep / "site_distances.csv", index=False)

    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 110); pd.set_option("display.max_rows", 300)
    print("ROUND-5 REGISTER (unverified desk candidates): rows by facility type"); print(counts.to_string())
    print(f"\nRows without coordinates written with their notes: {int((~has_xy).sum())} -> {rep / 'round5_rows_without_coordinates.csv'}")
    print(f"\nMERGED FILE (unverified desk candidates): {len(merged)} sites -> {args.out}")
    print(pd.crosstab(merged.provenance, merged.model_use, margins=True).to_string())
    print("\nMERGE LOG"); print(pd.DataFrame(log)[["action", "kept_site_id", "other_record", "distance_m"]].to_string(index=False))


if __name__ == "__main__":
    main()
