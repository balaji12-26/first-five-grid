#!/usr/bin/env python3
"""First-Five Grid: review OSM-mapped facilities against the modelled stretch and its uncovered gaps. NO network calls.

  python review_osm_facilities.py

Reads the latest saved Overpass facility response in routing_output/raw/ (or routing_output/osm_facilities_bbox.csv
if fetch-sites completed), the saved corridor geometry (both carriageways, including the Old NH16 Road section) and
the uncovered stretches in outputs/desk_baseline/. Writes to outputs/osm_facility_review/:

  facilities_near_modelled_stretch.csv   every facility within 500 m of either carriageway line
  facilities_in_gaps.csv                 facilities inside each uncovered stretch (two-wheeler 45 km/h, T = 10),
                                         the southern 15 km and the Guntur bypass gap, by direction

These are LEADS FOR A FIELD CHECK. They are OpenStreetMap pins: not visited, possibly outdated or misplaced, and an
empty stretch is not proof that nothing is there. Nothing here is added to candidate_sites.csv. The side of the
road cannot be told from an OSM pin, so a facility near the highway is listed against both directions.
No phone number is written (phone tags are already stripped from the saved response).
"""
from __future__ import annotations
import argparse
import glob
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

NEAR_M = 500.0
SAME_SITE_M = 150.0
GAP_SCENARIO_PREFIX = "two-wheeler (ASSUMPTION: 45 km/h"
GAP_T = 10.0
SOUTH_END_KM = 15.0
# Uncovered stretches labelled here as the Guntur bypass gap (by their position south of Guntur city).
GUNTUR_BYPASS = {"northbound": (35.0, 48.0), "southbound": (34.0, 45.0)}
LEAD_NOTE = "OSM-mapped lead for a field check; NOT VISITED; not a candidate site; side of road not determined"


class Line:
    def __init__(self, lat: np.ndarray, lon: np.ndarray):
        self.lat, self.lon = np.asarray(lat, float), np.asarray(lon, float)
        p1, p2 = np.radians(self.lat[:-1]), np.radians(self.lat[1:])
        a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(self.lon[1:] - self.lon[:-1]) / 2) ** 2
        self.cum = np.concatenate([[0.0], np.cumsum(2 * 6371000.0 * np.arcsin(np.sqrt(a)))])
        self.lat0, self.lon0 = float(self.lat.mean()), float(self.lon.mean())
        self.k = math.cos(math.radians(self.lat0)) * 6371000.0
        self.x, self.y = np.radians(self.lon - self.lon0) * self.k, np.radians(self.lat - self.lat0) * 6371000.0

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        """(km along the line, offset from the line in m) of the nearest point on the line."""
        px, py = math.radians(lon - self.lon0) * self.k, math.radians(lat - self.lat0) * 6371000.0
        ax, ay, dx, dy = self.x[:-1], self.y[:-1], np.diff(self.x), np.diff(self.y)
        den = dx * dx + dy * dy
        t = np.clip(((px - ax) * dx + (py - ay) * dy) / np.where(den == 0, 1.0, den), 0.0, 1.0)
        d = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
        i = int(np.argmin(d))
        return float(self.cum[i] + t[i] * (self.cum[i + 1] - self.cum[i])) / 1000, float(d[i])


def load_facilities(rdir: Path) -> tuple[pd.DataFrame, str]:
    csv = rdir / "osm_facilities_bbox.csv"
    raws = sorted(glob.glob(str(rdir / "raw" / "overpass_facilities_*.json")), reverse=True)
    for f in raws:
        j = json.loads(Path(f).read_text(encoding="utf-8"))
        if j.get("http_status") == 200 and j.get("response_is_json") and "elements" in j["response"]:
            if csv.exists() and csv.stat().st_mtime >= Path(f).stat().st_mtime:
                break
            rows = []
            for e in j["response"]["elements"]:
                tags = e.get("tags", {})
                lat, lon = (e.get("lat"), e.get("lon")) if e.get("type") == "node" else (e.get("center", {}).get("lat"), e.get("center", {}).get("lon"))
                if lat is None or lon is None:
                    continue
                rows.append({"osm_key": f"{e['type']}/{e['id']}", "name": tags.get("name", ""),
                             "facility_type": tags.get("amenity", tags.get("highway", tags.get("barrier", "other"))),
                             "latitude": float(lat), "longitude": float(lon), "brand": tags.get("brand", ""),
                             "operator": tags.get("operator", ""), "opening_hours": tags.get("opening_hours", ""),
                             "osm_url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}"})
            src = f"{Path(f).name} (OSM data as of {j['response'].get('osm3s', {}).get('timestamp_osm_base', 'unknown')})"
            return pd.DataFrame(rows), src
    if csv.exists():
        return pd.read_csv(csv, keep_default_na=False), csv.name
    raise FileNotFoundError("No saved Overpass facility response found. Run: python run_osm_routing.py fetch-sites (network step).")


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--routing-dir", default=str(here / "routing_output"))
    ap.add_argument("--coverage-dir", default=str(here / "outputs" / "desk_baseline"))
    ap.add_argument("--sites", default=str(here / "candidate_sites.csv"))
    ap.add_argument("--out-dir", default=str(here / "outputs" / "osm_facility_review"))
    args = ap.parse_args()
    rdir, out = Path(args.routing_dir), Path(args.out_dir)
    fac, source = load_facilities(rdir)
    lines = {}
    for d in ("northbound", "southbound"):
        xy = np.asarray(json.loads((rdir / f"corridor_{d}.geojson").read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"], float)
        lines[d] = Line(xy[:, 1], xy[:, 0])
    sites = pd.read_csv(args.sites)
    k0 = math.cos(math.radians(16.27)) * 6371000.0

    def nearest_site(lat: float, lon: float) -> tuple[str, float, str]:
        d = np.hypot(np.radians(sites.longitude - lon) * k0, np.radians(sites.latitude - lat) * 6371000.0)
        i = int(np.argmin(d))
        return str(sites.site_id.iloc[i]), float(d.iloc[i]), str(sites.facility_type.iloc[i])

    for d, ln in lines.items():
        proj = [ln.project(a, b) for a, b in zip(fac.latitude, fac.longitude)]
        fac[f"km_along_{d}"] = [round(p[0], 2) for p in proj]
        fac[f"offset_from_{d}_m"] = [round(p[1], 1) for p in proj]
    fac["distance_to_modelled_stretch_m"] = fac[[f"offset_from_{d}_m" for d in lines]].min(axis=1)
    ns = [nearest_site(a, b) for a, b in zip(fac.latitude, fac.longitude)]
    fac["nearest_candidate_site"] = [n[0] for n in ns]
    fac["distance_to_nearest_candidate_site_m"] = [round(n[1], 1) for n in ns]
    same_kind = [(t == "fuel" and st == "fuel") or (t == "toll_booth" and "toll" in st) for t, (_, _, st) in zip(fac.facility_type, ns)]
    fac["already_in_candidate_sites"] = [f"likely the same place as {n[0]} ({n[1]:.0f} m away, same type)" if n[1] <= SAME_SITE_M and sk
                                         else (f"no; but only {n[1]:.0f} m from {n[0]} (different type)" if n[1] <= SAME_SITE_M else "no")
                                         for n, sk in zip(ns, same_kind)]
    fac["status"] = LEAD_NOTE
    near = fac[fac.distance_to_modelled_stretch_m <= NEAR_M].sort_values("km_along_northbound").reset_index(drop=True)

    gaps = pd.read_csv(Path(args.coverage_dir) / "segment_uncovered_stretches.csv")
    gaps = gaps[gaps.scenario.str.startswith(GAP_SCENARIO_PREFIX) & gaps.T_min.eq(GAP_T)]
    areas = [{"area": f"uncovered stretch, {g.direction} km {g.from_km:g}-{g.to_km:g} (two-wheeler 45 km/h assumption, T = 10)",
              "direction": g.direction, "from_km": float(g.from_km), "to_km": float(g.to_km), "kind": "uncovered stretch",
              "guntur": GUNTUR_BYPASS[g.direction][0] <= g.from_km and g.to_km <= GUNTUR_BYPASS[g.direction][1]} for g in gaps.itertuples()]
    areas.append({"area": f"southern {SOUTH_END_KM:g} km (Chilakaluripet end), northbound km 0-{SOUTH_END_KM:g}", "direction": "northbound",
                  "from_km": 0.0, "to_km": SOUTH_END_KM, "kind": "southern 15 km", "guntur": False})
    L = lines["southbound"].cum[-1] / 1000
    areas.append({"area": f"southern {SOUTH_END_KM:g} km (Chilakaluripet end), southbound km {L - SOUTH_END_KM:.1f}-{L:.1f}", "direction": "southbound",
                  "from_km": L - SOUTH_END_KM, "to_km": L, "kind": "southern 15 km", "guntur": False})
    rows, summary = [], []
    for a in areas:
        d = a["direction"]
        half = 0.5 if a["kind"] == "uncovered stretch" else 0.0  # each 1 km sample point stands for half a km either side
        inside = near[(near[f"offset_from_{d}_m"] <= NEAR_M) & (near[f"km_along_{d}"] >= a["from_km"] - half) & (near[f"km_along_{d}"] <= a["to_km"] + half)]
        label = a["area"] + (" [Guntur bypass gap]" if a["guntur"] else "")
        summary.append({"area": label, "facilities_within_500m": len(inside),
                        "by_type": ", ".join(f"{k} {v}" for k, v in inside.facility_type.value_counts().items()) or "none mapped",
                        "not_in_candidate_sites": int((~inside.already_in_candidate_sites.str.startswith("likely")).sum())})
        for r in inside.sort_values(f"km_along_{d}").itertuples():
            rows.append({"area": label, "area_kind": a["kind"], "guntur_bypass_gap": a["guntur"], "direction": d,
                         "km_along_this_direction": getattr(r, f"km_along_{d}"), "offset_from_this_carriageway_line_m": getattr(r, f"offset_from_{d}_m"),
                         "name": r.name, "facility_type": r.facility_type, "latitude": r.latitude, "longitude": r.longitude,
                         "brand": r.brand, "operator": r.operator, "opening_hours": r.opening_hours, "osm_url": r.osm_url,
                         "already_in_candidate_sites": r.already_in_candidate_sites, "nearest_candidate_site": r.nearest_candidate_site,
                         "distance_to_nearest_candidate_site_m": r.distance_to_nearest_candidate_site_m, "status": LEAD_NOTE})
    out.mkdir(parents=True, exist_ok=True)
    near.to_csv(out / "facilities_near_modelled_stretch.csv", index=False)
    cols = ["area", "area_kind", "guntur_bypass_gap", "direction", "km_along_this_direction", "offset_from_this_carriageway_line_m", "name",
            "facility_type", "latitude", "longitude", "brand", "operator", "opening_hours", "osm_url", "already_in_candidate_sites",
            "nearest_candidate_site", "distance_to_nearest_candidate_site_m", "status"]
    pd.DataFrame(rows, columns=cols).to_csv(out / "facilities_in_gaps.csv", index=False)
    pd.DataFrame(summary).to_csv(out / "gap_summary.csv", index=False)
    (out / "READ_ME_FIRST.txt").write_text(
        f"Source: {source}\nThese rows are OpenStreetMap pins: leads for a field check, not visited, not candidate sites.\n"
        "An area with no rows is not proof that no facility exists there. The side of the road is not known from a pin.\n"
        f"'Inside' means within {NEAR_M:g} m of that direction's modelled carriageway line and within the stretch's km range (plus 0.5 km at each end of an uncovered stretch).\n"
        "The modelled stretch is an OSRM route geometry, not official chainage. Coverage gaps are for the two-wheeler 45 km/h + 3 min assumption at T = 10.\n",
        encoding="utf-8")
    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 90); pd.set_option("display.max_rows", 300)
    print(f"Source: {source}")
    print(f"Facilities in the bounding box: {len(fac)}"); print(fac.facility_type.value_counts().to_string())
    print(f"\nWithin {NEAR_M:g} m of the modelled stretch (either carriageway line): {len(near)}"); print(near.facility_type.value_counts().to_string())
    print(f"  of these, not matching a site in candidate_sites.csv: {int((~near.already_in_candidate_sites.str.startswith('likely')).sum())}")
    print("\nBy area:"); print(pd.DataFrame(summary).to_string(index=False))
    print(f"\nWrote {out / 'facilities_in_gaps.csv'} ({len(rows)} rows), facilities_near_modelled_stretch.csv, gap_summary.csv")
    print("Leads for a field check only: OSM pins, not visited. Nothing was added to candidate_sites.csv.")


if __name__ == "__main__":
    main()
