#!/usr/bin/env python3
"""First-Five Grid: compare the satellite-imagery observations with the saved OSRM routing. NO network calls.

  python compare_imagery_routing.py

Two independent desk checks of the southern bypass are set side by side:
  - routing: the saved OSRM corridor routes and the 16 southern-gap routes (southern_gap.py)
  - imagery: evidence/visual_observations.csv, an AI-assisted inspection of satellite imagery of unknown capture
    date, spot-checked by a team member. No screenshots were saved. It is not a field visit.

Writes outputs/southern_gap/imagery_vs_routing.csv (every observed feature placed against the modelled stretch) and
imagery_vs_routing.txt (distances, agreement, and open discrepancies). Nothing here verifies a site, a crossing or
a legal turn; proximity in imagery is not road access.
"""
from __future__ import annotations
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import corridor_osrm as C
import southern_gap as G

ON_STRETCH_M = 150.0   # an observed feature further than this from both carriageway lines is flagged


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default=str(here / "outputs" / "southern_gap"))
    args = ap.parse_args()
    out, rdir = Path(args.out_dir), here / "routing_output"
    nb, _ = C.route_to_line(G.latest_raw(rdir, "corridor_route_northbound")["routes"][0])
    sb, _ = C.route_to_line(G.latest_raw(rdir, "corridor_route_southbound")["routes"][0])
    pts = pd.read_csv(rdir / "corridor_sample_points.csv")
    p0 = pts[pts.direction.eq("northbound") & pts.sequence.eq(0)].iloc[0]
    k0 = nb.project(p0.latitude, p0.longitude)[0]
    dist = lambda a, b, c, d: float(C.haversine_m(a, b, c, d))  # noqa: E731

    obs = pd.read_csv(here / "evidence" / "visual_observations.csv", keep_default_na=False)
    rows = []
    for r in obs.itertuples():
        if r.latitude == "" or r.longitude == "":
            rows.append({"feature_type": r.feature_type, "latitude": "", "longitude": "", "description": r.description, "confidence": r.confidence,
                         "km_along_modelled_stretch": "", "offset_from_northbound_line_m": "", "offset_from_southbound_line_m": "",
                         "position_check": "no coordinates in the report"})
            continue
        la, lo = float(r.latitude), float(r.longitude)
        s, dn = nb.project(la, lo)
        ds = sb.project(la, lo)[1]
        rows.append({"feature_type": r.feature_type, "latitude": la, "longitude": lo, "description": r.description, "confidence": r.confidence,
                     "km_along_modelled_stretch": round((s - k0) / 1000, 2), "offset_from_northbound_line_m": round(dn), "offset_from_southbound_line_m": round(ds),
                     "position_check": "on or beside the modelled stretch" if min(dn, ds) <= ON_STRETCH_M
                     else f"CHECK: {min(dn, ds):.0f} m from the modelled stretch; the report's coordinate or the OSRM line may be off here"})
    feat = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    feat.to_csv(out / "imagery_vs_routing.csv", index=False)

    acc = pd.read_csv(out / "access_points.csv")
    cross = pd.read_csv(out / "crossings_used.csv")
    inter = feat[feat.feature_type.eq("interchange")].iloc[0]
    rejoin = feat[feat.feature_type.eq("old_nh16_rejoin")].iloc[0]
    strip = feat[feat.feature_type.eq("unpaved_frontage_strip")].iloc[0]
    cr = feat[feat.feature_type.eq("grade_separated_crossing_no_visible_ramps")]
    off = feat[feat.position_check.str.startswith("CHECK")]
    used = cross[cross.inside_km_0_to_14].iloc[0]
    sites = pd.read_csv(here / "candidate_sites_merged.csv", keep_default_na=False).set_index("site_id")
    snaps = pd.read_csv(rdir / "corridor_site_snap_audit_merged.csv", keep_default_na=False).set_index("site_id")
    lead = pd.read_csv(here / "evidence" / "unverified_leads.csv").iloc[0]
    # Where the routes ran at the northern end of the bypass.
    near, s26_merge = {}, None
    for sid in G.SITES:
        route = G.latest_raw(rdir, f"southern_gap_route_{sid}_to_nb14")["routes"][0]
        line, steps = C.route_to_line(route)
        near[sid] = min(dist(rejoin.latitude, rejoin.longitude, a, b) for a, b in zip(line.lat, line.lon))
        if sid == "S26":
            mv = next(st for st in steps if st.get("maneuver", {}).get("type") == "merge")
            s26_merge = (mv["maneuver"]["location"][1], mv["maneuver"]["location"][0], steps[0].get("distance", 0))
    old_road_used = any("Main Road" in (st.get("name") or "") and dist(rejoin.latitude, rejoin.longitude, *st["maneuver"]["location"][::-1]) < 2000
                        for sid in G.SITES for q in G.POINTS
                        for st in G.latest_raw(rdir, f"southern_gap_route_{sid}_to_nb{q:02d}")["routes"][0]["legs"][0]["steps"])
    s28_snap_sb = sb.project(float(snaps.at["S28", "snapped_latitude"]), float(snaps.at["S28", "snapped_longitude"]))[1]
    s26_snap_sb = sb.project(float(snaps.at["S26", "snapped_latitude"]), float(snaps.at["S26", "snapped_longitude"]))[1]
    merge_km = (nb.project(s26_merge[0], s26_merge[1])[0] - k0) / 1000
    # km range of the partially obscured longitudes, read off the northbound line.
    band = (nb.lat >= 16.13) & (nb.lat <= 16.16)   # the line runs west to east here, so longitude increases with distance
    km_at = lambda lon: float(np.interp(lon, nb.lon[band], (nb.cum[band] - k0) / 1000))  # noqa: E731
    gap2 = f"about km {km_at(80.1710):.1f} to {km_at(80.1790):.1f}" if band.sum() > 1 else "position along the stretch not determined"

    t = ["FIRST-FIVE GRID: SOUTHERN BYPASS, IMAGERY COMPARED WITH ROUTING",
         "Imagery: AI-assisted inspection of satellite imagery, spot-checked by a team member; capture date unknown; no screenshots saved; not a field visit.",
         "Routing: OSRM fastest car routes on its OpenStreetMap graph. Sites are unverified desk candidates.",
         "",
         "1. INTERCHANGE AND ACCESS POINTS",
         f"   Observed interchange ({inter.latitude}, {inter.longitude}) lies at km {inter.km_along_modelled_stretch} of the modelled stretch.",
         *[f"   Distance to access point {a.access_id} ({a.latitude}, {a.longitude}; km {a.km_along_modelled_stretch}): {dist(inter.latitude, inter.longitude, a.latitude, a.longitude):.0f} m" for a in acc.itertuples()],
         f"   Distance to the point where routes left the southbound carriageway ({used.leaves_southbound_at_latitude}, {used.leaves_southbound_at_longitude}): "
         f"{dist(inter.latitude, inter.longitude, used.leaves_southbound_at_latitude, used.leaves_southbound_at_longitude):.0f} m",
         "   Agreement: the junction OSRM used to turn southbound traffic northward is the interchange seen in the imagery.",
         "",
         "2. DOES ANY OBSERVED FEATURE CONTRADICT 'NO CROSSING USED BETWEEN KM 0.8 AND KM 15'?",
         "   No. The imagery reports a continuous median with no opening observed, and the only feature with ramps is the interchange at "
         f"km {inter.km_along_modelled_stretch}.",
         f"   {len(cr)} grade-separated crossings are itemised without visible ramps (the report's summary says 13); "
         f"{int((~cr.position_check.str.startswith('CHECK')).sum())} of them fall on the modelled stretch, between km {cr[~cr.position_check.str.startswith('CHECK')].km_along_modelled_stretch.min()} "
         f"and km {cr[~cr.position_check.str.startswith('CHECK')].km_along_modelled_stretch.max()}. A crossing without ramps is not a way between carriageways.",
         "   Not settled by the imagery, so they could still change this: the frontage strip's tie-ins "
         f"(km {strip.km_along_modelled_stretch}), the access rules at the Old NH-16 rejoin (km {rejoin.km_along_modelled_stretch}), the 190 m inspection gap near km "
         f"{feat[feat.feature_type.eq('inspection_gap')].iloc[0].km_along_modelled_stretch}, and the partially obscured stretch at longitude 80.1710 to 80.1790 ({gap2}).",
         "",
         "3. THE OLD NH-16 REJOIN AND THE ROUTES AT THE NORTHERN END",
         f"   Observed rejoin ({rejoin.latitude}, {rejoin.longitude}): km {rejoin.km_along_modelled_stretch}, {rejoin.offset_from_northbound_line_m} m from the northbound line and "
         f"{rejoin.offset_from_southbound_line_m} m from the southbound line.",
         f"   All four routes to northbound point 14 pass within {max(near.values()):.0f} m of it while running along the mainline; none turns there.",
         f"   No route used Old NH-16 / Chilakaluripet Main Road to reach the northern end: {'one did' if old_road_used else 'F001 and S17 went through the NH-167A interchange and up the northbound carriageway instead'}.",
         f"   S26's routes leave its pin on an unnamed road for {s26_merge[2] / 1000:.2f} km and merge onto the southbound carriageway at ({s26_merge[0]:.6f}, {s26_merge[1]:.6f}), km {merge_km:.2f}. "
         f"That is {dist(rejoin.latitude, rejoin.longitude, s26_merge[0], s26_merge[1]):.0f} m from the observed rejoin, so it is a different point.",
         "",
         "4. OPEN DISCREPANCIES",
         f"   a. Crossing count: the report's summary says 13 grade-separated crossings; 14 are itemised. Not reconciled.",
         f"   b. {len(off)} observed feature(s) lie more than {ON_STRETCH_M:g} m from the modelled stretch: "
         + "; ".join(f"{r.feature_type} at ({r.latitude}, {r.longitude}), {min(r.offset_from_northbound_line_m, r.offset_from_southbound_line_m)} m" for r in off.itertuples())
         + ". Either the report's approximate coordinates or the OSRM line is off there.",
         f"   c. S28 snap: OSRM snapped the S28 pin {float(snaps.at['S28', 'snap_distance_m']):.0f} m onto a point {s28_snap_sb:.0f} m from the southbound line, i.e. onto the mainline itself, and its routes "
         "start by driving on NH16. The imagery shows a walled plot about 45 m from the mainline edge behind a shoulder/barrier, beside an unpaved strip. "
         "OSRM's start point may not be physically reachable from the plot.",
         f"   d. S26 access: OSRM merges S26's access road onto the southbound carriageway {s26_merge[2] / 1000:.2f} km from the pin (km {merge_km:.2f}). The imagery reports a raised barrier between the "
         "southbound mainline and the east-side service road with no opening visible at the pin, and names the rejoin at km "
         f"{rejoin.km_along_modelled_stretch} as the visible access. Whether a merge exists where OSRM puts it is unverified.",
         f"   e. Rejoin side: the report places the rejoin on the east (southbound) side, but its coordinate is {rejoin.offset_from_northbound_line_m} m from the northbound line and "
         f"{rejoin.offset_from_southbound_line_m} m from the southbound line. The coordinate is approximate.",
         f"   f. Shiva Filling Station lead ({lead.latitude}, {lead.longitude}) is {dist(lead.latitude, lead.longitude, float(sites.at['S26', 'latitude']), float(sites.at['S26', 'longitude'])):.0f} m from the S26 pin. "
         "Whether the S26 listing and this lead are the same business is unknown. The lead is in no candidate list.",
         "   g. F001 and S17: the imagery shows a constructed station at F001 and farmland at the S17 pin, both on Old NH-16. OSRM reaches the northbound carriageway from both in about the same time, "
         "because it routes from a road position and knows nothing about what is built there.",
         "   h. Imagery capture date is unknown, so anything built since would not appear.",
         "",
         "Neither check is a field visit. Legal turning rules, signage, one-way restrictions and current operation are not established by either."]
    (out / "imagery_vs_routing.txt").write_text("\n".join(t) + "\n", encoding="utf-8")
    print("\n".join(t))


if __name__ == "__main__":
    main()
