#!/usr/bin/env python3
"""First-Five Grid: why the northbound km 0-14 stretch is hard to reach, read from OSRM routes.

  python southern_gap.py --fetch     # NETWORK: 16 OSRM route requests (4 sites x 4 northbound sample points)
  python southern_gap.py             # no network: redo the analysis from the saved responses

Routes are requested from S28, S26, F001 and S17 to northbound sample points 0, 5, 10 and 14, with full geometry
and steps. For each route the script reports length, time, and where the route joins the northbound carriageway,
measured against the saved full northbound OSRM route (so a join south of the modelled stretch is found too).

Writes to outputs/southern_gap/: routes.geojson, routes_summary.csv, access_points.csv, carriageway_separation.csv,
findings.txt.

Limits. Sites are unverified desk candidates (F001 is a locator listing, not a verified or operating site). OSRM
returns the fastest route on its OpenStreetMap-based graph for a car: it shows which turns and crossings THESE
routes used. It does not list every crossing that is mapped, and it knows nothing about crossings or median
openings that exist on the ground but are not in OpenStreetMap. No request is retried.
"""
from __future__ import annotations
import argparse
import glob
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

import corridor_osrm as C
import run_osm_routing as R

SITES = ["S28", "S26", "F001", "S17"]
POINTS = [0, 5, 10, 14]
ON_LINE_M = 8.0          # a route vertex this close to a carriageway line counts as on it
SAME_ACCESS_M = 150.0    # join points this close together are one access point
GAP_KM = (0.0, 14.0)
SITE_NOTE = "unverified desk candidate"


def latest_raw(rdir: Path, label: str) -> dict:
    files = sorted(glob.glob(str(rdir / "raw" / f"osrm_{label}_*.json")))
    if not files:
        raise FileNotFoundError(f"No saved OSRM response for {label}. Run: python southern_gap.py --fetch (network step).")
    return json.loads(Path(files[-1]).read_text(encoding="utf-8"))["response"]


def on_line_run_back(line: C.Line, lat: np.ndarray, lon: np.ndarray) -> tuple[int, np.ndarray, np.ndarray]:
    """Index where the final stretch of the route that follows `line` in its direction of travel begins."""
    proj = [line.project(a, b) for a, b in zip(lat, lon)]
    s, d = np.array([p[0] for p in proj]), np.array([p[1] for p in proj])
    j = len(lat) - 1
    if d[j] > ON_LINE_M:
        return -1, s, d
    while j > 0 and d[j - 1] <= ON_LINE_M and s[j - 1] <= s[j] + 1.0:
        j -= 1
    return j, s, d


def analyse(here: Path, out: Path) -> None:
    rdir = here / "routing_output"
    sites = pd.read_csv(here / "candidate_sites_merged.csv", keep_default_na=False).set_index("site_id")
    pts = pd.read_csv(rdir / "corridor_sample_points.csv")
    nb_pts = pts[pts.direction.eq("northbound")].set_index("sequence")
    nb_full, _ = C.route_to_line(latest_raw(rdir, "corridor_route_northbound")["routes"][0])
    sb_full, _ = C.route_to_line(latest_raw(rdir, "corridor_route_southbound")["routes"][0])
    k0, _ = nb_full.project(float(nb_pts.at[0, "latitude"]), float(nb_pts.at[0, "longitude"]))   # stretch km 0 on the full route

    def nb_km(s_m: float) -> float:
        return round((s_m - k0) / 1000, 2)

    rows, features, joins = [], [], []
    for sid in SITES:
        for q in POINTS:
            payload = latest_raw(rdir, f"southern_gap_route_{sid}_to_nb{q:02d}")
            if payload.get("code") != "Ok" or not payload.get("routes"):
                rows.append({"site_id": sid, "to_northbound_point": q, "problem": f"OSRM code {payload.get('code')}"})
                continue
            route = payload["routes"][0]
            line, steps = C.route_to_line(route)
            j, s_nb, d_nb = on_line_run_back(nb_full, line.lat, line.lon)
            # Last vertex before the join that lies on the southbound carriageway (if the route used it at all).
            sb_proj = [sb_full.project(a, b) for a, b in zip(line.lat[:max(j, 0) + 1], line.lon[:max(j, 0) + 1])]
            on_sb = [i for i, p in enumerate(sb_proj) if p[1] <= ON_LINE_M and (j < 0 or d_nb[i] > ON_LINE_M)]
            sb_m = float(sum(line.cum[i + 1] - line.cum[i] for i in on_sb if i + 1 in on_sb))
            leave_sb = on_sb[-1] if on_sb else None
            # The OSRM manoeuvre nearest (along the route) to the join.
            step_start = {}
            for seg_i, k in enumerate(line.seg_step):
                step_start.setdefault(int(k), float(line.cum[seg_i]))
            man = {"type": "", "name": "", "ref": "", "dist": float("nan"), "lat": "", "lon": ""}
            if j >= 0:
                best = min((k for k in step_start if steps[k].get("maneuver", {}).get("type") not in ("depart", "arrive")),
                           key=lambda k: abs(step_start[k] - line.cum[j]), default=None)
                if best is not None:
                    mv = steps[best].get("maneuver", {})
                    man = {"type": f"{mv.get('type', '')} {mv.get('modifier', '')}".strip(), "name": steps[best].get("name", ""),
                           "ref": steps[best].get("ref", ""), "dist": abs(step_start[best] - float(line.cum[j])),
                           "lat": round(mv.get("location", [None, None])[1], 6), "lon": round(mv.get("location", [None, None])[0], 6)}
            seq = "; ".join(f"{st.get('maneuver', {}).get('type', '')} {st.get('maneuver', {}).get('modifier', '')}".strip()
                            + f" [{st.get('name') or 'unnamed'}{' ' + st['ref'] if st.get('ref') else ''}, {st.get('distance', 0) / 1000:.2f} km]" for st in steps)
            uturns = [st for st in steps if "uturn" in str(st.get("maneuver", {}).get("modifier", "")) or st.get("maneuver", {}).get("type") == "uturn"]
            straight = float(C.haversine_m(sites.at[sid, "latitude"], sites.at[sid, "longitude"], nb_pts.at[q, "latitude"], nb_pts.at[q, "longitude"])) / 1000
            row = {"site_id": sid, "site_name": sites.at[sid, "name"], "site_status": SITE_NOTE, "to_northbound_point": q,
                   "point_km": float(nb_pts.at[q, "distance_along_modelled_stretch_km"]),
                   "route_length_km": round(route["distance"] / 1000, 2), "route_time_min": round(route["duration"] / 60, 2),
                   "straight_line_km": round(straight, 2), "detour_factor": round(route["distance"] / 1000 / straight, 1) if straight else "",
                   "joins_northbound_at_latitude": round(float(line.lat[j]), 6) if j >= 0 else "",
                   "joins_northbound_at_longitude": round(float(line.lon[j]), 6) if j >= 0 else "",
                   "join_km_along_modelled_stretch": nb_km(s_nb[j]) if j >= 0 else "",
                   "km_driven_on_northbound_after_join": round(float(line.length_m - line.cum[j]) / 1000, 2) if j >= 0 else "",
                   "nearest_manoeuvre": man["type"], "manoeuvre_onto": (man["name"] or "unnamed") + (f" {man['ref']}" if man["ref"] else ""),
                   "manoeuvre_latitude": man["lat"], "manoeuvre_longitude": man["lon"],
                   "manoeuvre_distance_from_join_m": round(man["dist"], 0) if man["dist"] == man["dist"] else "",
                   "km_on_southbound_carriageway_before_join": round(sb_m / 1000, 2),
                   "leaves_southbound_at_latitude": round(float(line.lat[leave_sb]), 6) if leave_sb is not None else "",
                   "leaves_southbound_at_longitude": round(float(line.lon[leave_sb]), 6) if leave_sb is not None else "",
                   "leaves_southbound_at_km_along_modelled_stretch": nb_km(nb_full.project(float(line.lat[leave_sb]), float(line.lon[leave_sb]))[0]) if leave_sb is not None else "",
                   "crossing_connector_km": round(float(line.cum[j] - line.cum[leave_sb]) / 1000, 2) if leave_sb is not None and j >= 0 else "",
                   "crossing_roads": " > ".join(dict.fromkeys((steps[k].get("name") or "unnamed") + (f" {steps[k]['ref']}" if steps[k].get("ref") else "")
                                                               for k in sorted(set(int(x) for x in line.seg_step[leave_sb:j])))) if leave_sb is not None and j >= 0 else "",
                   "origin_km_along_modelled_stretch": float(sites.at[sid, "nearest_point_northbound_km"]),
                   "uturn_manoeuvres": len(uturns), "manoeuvres": seq}
            rows.append(row)
            if j >= 0:
                joins.append({"lat": float(line.lat[j]), "lon": float(line.lon[j]), "km": nb_km(s_nb[j]), "route": f"{sid}->NB{q}",
                              "manoeuvre": man["type"], "onto": row["manoeuvre_onto"]})
            features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[round(float(x), 6), round(float(y), 6)] for x, y in zip(line.lon, line.lat)]},
                             "properties": {k: row[k] for k in ("site_id", "site_status", "to_northbound_point", "route_length_km", "route_time_min",
                                                                "joins_northbound_at_latitude", "joins_northbound_at_longitude", "join_km_along_modelled_stretch", "nearest_manoeuvre")}
                             | {"note": "OSRM fastest car route on its OpenStreetMap graph; not a measured journey"}})
    # Distinct access points: join points clustered within SAME_ACCESS_M.
    access = []
    for jn in sorted(joins, key=lambda x: x["km"]):
        for a in access:
            if float(C.haversine_m(a["latitude"], a["longitude"], jn["lat"], jn["lon"])) <= SAME_ACCESS_M:
                a["routes"].append(jn["route"]); a["manoeuvres"].add(jn["manoeuvre"]); a["onto"].add(jn["onto"])
                break
        else:
            access.append({"latitude": round(jn["lat"], 6), "longitude": round(jn["lon"], 6), "km_along_modelled_stretch": jn["km"],
                           "routes": [jn["route"]], "manoeuvres": {jn["manoeuvre"]}, "onto": {jn["onto"]}})
    acc_rows = [{"access_id": f"A{i}", "latitude": a["latitude"], "longitude": a["longitude"], "km_along_modelled_stretch": a["km_along_modelled_stretch"],
                 "inside_km_0_to_14": GAP_KM[0] <= a["km_along_modelled_stretch"] <= GAP_KM[1],
                 "where": ("south of the modelled stretch" if a["km_along_modelled_stretch"] < GAP_KM[0] else
                           ("between km 0 and km 14" if a["km_along_modelled_stretch"] <= GAP_KM[1] else "north of km 14")),
                 "routes_using_it": len(a["routes"]), "used_by": " | ".join(a["routes"]),
                 "osrm_manoeuvre": " / ".join(sorted(x for x in a["manoeuvres"] if x)), "road_joined_from_or_onto": " / ".join(sorted(a["onto"])),
                 "note": "point where an OSRM route first follows the northbound carriageway line; from routes for unverified desk candidates; not a field observation"}
                for i, a in enumerate(access, start=1)]
    # How far apart the two carriageway lines are along km 0-14.
    nb_clip = C.Line(*(np.array(json.loads((rdir / "corridor_northbound.geojson").read_text())["features"][0]["geometry"]["coordinates"], float).T[::-1]), np.zeros(1, int))
    sb_clip = C.Line(*(np.array(json.loads((rdir / "corridor_southbound.geojson").read_text())["features"][0]["geometry"]["coordinates"], float).T[::-1]), np.zeros(1, int))
    sep = [{"northbound_km": float(r.distance_along_modelled_stretch_km), "latitude": r.latitude, "longitude": r.longitude,
            "distance_to_southbound_line_m": round(sb_clip.project(r.latitude, r.longitude)[1], 1)}
           for r in pts[pts.direction.eq("northbound") & pts.distance_along_modelled_stretch_km.le(GAP_KM[1])].itertuples()]
    del nb_clip
    out.mkdir(parents=True, exist_ok=True)
    summ, acc, sepd = pd.DataFrame(rows), pd.DataFrame(acc_rows), pd.DataFrame(sep)
    # Crossings from the southbound to the northbound carriageway that the routes used.
    cr = summ[summ.leaves_southbound_at_latitude.astype(str).ne("")].copy()
    cross = (cr.groupby(["leaves_southbound_at_latitude", "leaves_southbound_at_longitude", "joins_northbound_at_latitude", "joins_northbound_at_longitude"], as_index=False)
             .agg(leaves_southbound_at_km=("leaves_southbound_at_km_along_modelled_stretch", "first"), joins_northbound_at_km=("join_km_along_modelled_stretch", "first"),
                  connector_km=("crossing_connector_km", "first"), roads=("crossing_roads", "first"), routes_using_it=("site_id", "size"),
                  used_by=("site_id", lambda x: " | ".join(f"{a}->NB{b}" for a, b in zip(x, cr.loc[x.index, "to_northbound_point"]))))
             .sort_values("joins_northbound_at_km"))
    cross["inside_km_0_to_14"] = cross.joins_northbound_at_km.between(*GAP_KM)
    cross.to_csv(out / "crossings_used.csv", index=False)
    # For routes that start on the southbound side: how far south of the origin was the first crossing they used?
    sb_origin = cr[cr.km_on_southbound_carriageway_before_join.astype(float) > 0.5]
    skipped = [f"{r.site_id} (at km {r.origin_km_along_modelled_stretch:g}) to northbound point {r.to_northbound_point}: drove {r.km_on_southbound_carriageway_before_join:g} km "
               f"on the southbound carriageway and crossed at km {r.leaves_southbound_at_km_along_modelled_stretch:g}; route {r.route_length_km:g} km for {r.straight_line_km:g} km in a straight line"
               for r in sb_origin.itertuples()]
    summ.to_csv(out / "routes_summary.csv", index=False)
    acc.to_csv(out / "access_points.csv", index=False)
    sepd.to_csv(out / "carriageway_separation.csv", index=False)
    (out / "routes.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
    inside = acc[acc.inside_km_0_to_14] if len(acc) else acc
    text = ["FIRST-FIVE GRID: SOUTHERN GAP (northbound km 0-14), from OSRM routes. Sites are unverified desk candidates.",
            f"Routes analysed: {len(summ)} ({', '.join(SITES)} to northbound sample points {', '.join(map(str, POINTS))}).",
            f"Distinct points where a route joined the northbound carriageway: {len(acc)}; inside km 0-14: {len(inside)}.",
            f"Carriageway lines along km 0-14 are {sepd.distance_to_southbound_line_m.min():.0f} to {sepd.distance_to_southbound_line_m.max():.0f} m apart "
            f"(median {sepd.distance_to_southbound_line_m.median():.0f} m) at the {len(sepd)} sample points.",
            "",
            f"Crossings from the southbound to the northbound carriageway used by any route: {len(cross)}; with the northbound join inside km 0-14: {int(cross.inside_km_0_to_14.sum())}.",
            *[f"  leaves southbound at ({r.leaves_southbound_at_latitude}, {r.leaves_southbound_at_longitude}), km {r.leaves_southbound_at_km:g}; joins northbound at "
              f"({r.joins_northbound_at_latitude}, {r.joins_northbound_at_longitude}), km {r.joins_northbound_at_km:g}; {r.connector_km:g} km via {r.roads}; used by {r.routes_using_it} route(s)"
              for r in cross.itertuples()],
            "Routes that started on the southbound side:",
            *[f"  {x}" for x in skipped],
            "Reading: OSRM returns the fastest route. A route that drives many km south before crossing means OSRM's graph offers a car no",
            "quicker crossing in between. So no crossing usable by OSRM's car routing lies between the crossing listed above and those origin sites.",
            "",
            "WHAT THIS DATA CANNOT TELL: it shows the joins and crossings these 16 fastest car routes used. It is not a list of",
            "every crossing mapped in OpenStreetMap (that needs the Overpass road query, which has not succeeded), and it says",
            "nothing about median openings, underpasses or service-road links that exist on the ground but are not mapped."]
    (out / "findings.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 60); pd.set_option("display.max_rows", 200)
    print("\n".join(text))
    print(summ[["site_id", "to_northbound_point", "route_length_km", "route_time_min", "straight_line_km", "joins_northbound_at_latitude",
                "joins_northbound_at_longitude", "join_km_along_modelled_stretch", "nearest_manoeuvre", "manoeuvre_onto",
                "km_on_southbound_carriageway_before_join", "uturn_manoeuvres"]].to_string(index=False))
    print(acc.drop(columns=["note"]).to_string(index=False) if len(acc) else "no access points")


def fetch(here: Path, osrm_base: str) -> None:
    rdir = here / "routing_output"
    sites = pd.read_csv(here / "candidate_sites_merged.csv", keep_default_na=False).set_index("site_id")
    pts = pd.read_csv(rdir / "corridor_sample_points.csv")
    nb = pts[pts.direction.eq("northbound")].set_index("sequence")
    s = R.session()
    n = 0
    for sid in SITES:
        for q in POINTS:
            if n:
                time.sleep(C.PAUSE_S)
            url = (f"{osrm_base.rstrip('/')}/route/v1/driving/{float(sites.at[sid, 'longitude']):.6f},{float(sites.at[sid, 'latitude']):.6f};"
                   f"{float(nb.at[q, 'longitude']):.6f},{float(nb.at[q, 'latitude']):.6f}?overview=full&geometries=geojson&steps=true")
            payload = C.get_json(s, url, rdir, "osrm", f"southern_gap_route_{sid}_to_nb{q:02d}")   # one request, no retry; stops on rejection
            n += 1
            print(f"OSRM route {sid} -> northbound point {q}: code {payload.get('code')}")
    print(f"Requests: {n}")


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="NETWORK: request the 16 routes from the OSRM server before analysing")
    ap.add_argument("--osrm-base", default=R.DEFAULT_OSRM)
    ap.add_argument("--out-dir", default=str(here / "outputs" / "southern_gap"))
    args = ap.parse_args()
    if args.fetch:
        fetch(here, args.osrm_base)
    analyse(here, Path(args.out_dir))


if __name__ == "__main__":
    main()
