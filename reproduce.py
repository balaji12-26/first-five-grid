#!/usr/bin/env python3
"""First-Five Grid: rebuild every table and the map from the saved matrices. NO NETWORK ACCESS.

  python reproduce.py

Network use is blocked inside this process before anything runs, so a step that tried to reach Nominatim,
Overpass, OSRM or anything else would fail instead of silently fetching new data.

Rebuilds, under outputs/:
  desk_baseline/segment_coverage_all_sites.csv, segment_coverage_by_posts.csv, segment_uncovered_stretches.csv
      from routing_output/corridor_travel_time_matrix_osrm.csv and candidate_sites.csv
  crash_pin_pipeline_check/nearest_three_sites_by_incident.csv, routed_placement_comparison.csv, routed_comparison_summary.txt
      from routing_output/travel_time_matrix_osrm.csv. PARTIAL PROXY-PIN SAMPLE: a pipeline check, not a result.
  osm_facility_review/facilities_in_gaps.csv and two companion files
      from the saved Overpass facility response in routing_output/raw/ (OSM pins: leads for a field check only)
  map.html (Leaflet is embedded from vendor/, so the page itself needs no CDN)

Then compares the rebuilt coverage tables with the saved run-5 tables in routing_output/ and exits with status 1
if any differs. Sites are unverified mapped candidates; scenario times are assumptions.
"""
from __future__ import annotations
import argparse
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def block_network() -> None:
    def refuse(*args, **kwargs):
        raise RuntimeError("reproduce.py blocks all network access; this step tried to open a connection")
    socket.socket.connect = refuse          # type: ignore[method-assign]
    socket.socket.connect_ex = refuse       # type: ignore[method-assign]
    socket.create_connection = refuse       # type: ignore[assignment]
    socket.getaddrinfo = refuse             # type: ignore[assignment]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-root", default=str(HERE / "outputs"), help="Where to write the rebuilt files (default outputs/)")
    args = ap.parse_args()
    out_root = Path(args.out_root).resolve()
    block_network()
    print("Network access blocked for this process.")

    import pandas as pd
    import segment_coverage as SC
    import build_map
    import compare_routed_placements as CMP

    rdir = HERE / "routing_output"
    sites, matrix = HERE / "candidate_sites.csv", rdir / "corridor_travel_time_matrix_osrm.csv"

    cov_dir = SC.run(matrix, sites, sites, out_root, SC.DEFAULT_LABEL, quiet=True)
    print(f"1. Coverage tables rebuilt in {cov_dir}")

    pin_dir = out_root / "crash_pin_pipeline_check"
    pin_dir.mkdir(parents=True, exist_ok=True)
    m = pd.read_csv(rdir / "travel_time_matrix_osrm.csv")
    nearest = m[m.pair_routable].sort_values(["incident_id", "road_travel_time_min", "road_distance_km"])
    nearest.groupby("incident_id", as_index=False, group_keys=False).head(3).to_csv(pin_dir / "nearest_three_sites_by_incident.csv", index=False)
    argv, sys.argv = sys.argv, ["compare_routed_placements.py", "--data-dir", str(HERE), "--routing-dir", str(rdir), "--out-dir", str(pin_dir)]
    try:
        CMP.main()
    finally:
        sys.argv = argv
    (pin_dir / "READ_ME_FIRST.txt").write_text(
        "PARTIAL PROXY-PIN SAMPLE. These tables are a pipeline check, not a result.\n"
        "Only incidents with a reference pin are routed; the pins are approximate proxies, not crash locations.\n", encoding="utf-8")
    print(f"2. Crash-pin tables rebuilt in {pin_dir} (PARTIAL PROXY-PIN SAMPLE: pipeline check, not a result)")

    import review_osm_facilities as REV
    argv, sys.argv = sys.argv, ["review_osm_facilities.py", "--routing-dir", str(rdir), "--coverage-dir", str(cov_dir),
                                "--sites", str(sites), "--out-dir", str(out_root / "osm_facility_review")]
    try:
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            REV.main()
        print(f"3. OSM facility review rebuilt in {out_root / 'osm_facility_review'} (OSM pins: leads for a field check, not candidate sites)")
    except FileNotFoundError as exc:
        print(f"3. OSM facility review skipped: {exc}")
    finally:
        sys.argv = argv

    merged_sites, merged_matrix = HERE / "candidate_sites_merged.csv", rdir / "corridor_travel_time_matrix_osrm_merged.csv"
    extra = None
    if merged_sites.exists() and merged_matrix.exists():
        merged_dir = SC.run(merged_matrix, merged_sites, sites, out_root, "desk_merged", quiet=True)
        print(f"   Merged-list coverage tables rebuilt in {merged_dir} (unverified desk candidates)")
        extra = [("desk merged, 14 Dec 2026, unverified desk candidates", merged_sites, merged_matrix)]
        visual_sites = HERE / "candidate_sites_merged_visual.csv"
        if visual_sites.exists():
            visual_dir = SC.run(merged_matrix, visual_sites, sites, out_root, "desk_merged_visual", quiet=True)
            print(f"   Visual-list coverage tables rebuilt in {visual_dir} (S28 and S26 out of the main set: no structure visible in imagery of unknown date)")
            extra.append(("desk merged visual, 14 Dec 2026, S28 and S26 not counted", visual_sites, merged_matrix))
    access = None
    try:
        import contextlib, io
        import southern_gap
        with contextlib.redirect_stdout(io.StringIO()):
            southern_gap.analyse(HERE, out_root / "southern_gap")
        access = out_root / "southern_gap" / "access_points.csv"
        if (HERE / "evidence" / "visual_observations.csv").exists():
            import compare_imagery_routing
            argv, sys.argv = sys.argv, ["compare_imagery_routing.py", "--out-dir", str(out_root / "southern_gap")]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    compare_imagery_routing.main()
            finally:
                sys.argv = argv
        print(f"   Southern-gap route analysis rebuilt in {out_root / 'southern_gap'} from the saved OSRM routes")
    except FileNotFoundError as exc:
        print(f"   Southern-gap analysis skipped: {exc}")
    map_path = build_map.write_map(HERE, rdir, sites, matrix, out_root / "map.html", "desk baseline, 13 Dec 2026, unverified candidate sites", extra, access)
    print(f"4. Map rebuilt: {map_path}")

    ok = True
    print("5. Rebuilt coverage tables against the saved run-5 tables in routing_output/:")
    for name in SC.OUTPUT_FILES:
        same = (cov_dir / name).read_bytes() == (rdir / name).read_bytes()
        ok &= same
        print(f"   {'MATCH   ' if same else 'MISMATCH'} {name}")
    print("All rebuilt coverage tables match run 5." if ok else "At least one rebuilt table differs from run 5.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
