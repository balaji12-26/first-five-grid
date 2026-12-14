#!/usr/bin/env python3
"""First-Five Grid: segment coverage on the modelled stretch. Reads saved files only; makes NO network calls.

Input: a saved OSRM corridor matrix (default routing_output/corridor_travel_time_matrix_osrm.csv, from
corridor_osrm.py matrix) and a site list (default candidate_sites.csv).

  python segment_coverage.py                                   # desk baseline -> outputs/desk_baseline/
  python segment_coverage.py --sites candidate_sites_field.csv --label field_14dec --matrix <new matrix>

A NEW SITE LIST NEEDS A NEW OSRM TABLE FIRST (a network step: corridor_osrm.py matrix --sites ...). This script
refuses to run if a site in the list is missing from the matrix or has moved since the matrix was built.

For every scenario column and T = 5, 10, 15 minutes it reports:
  a. coverage (share of 1 km sample points reachable within T) with all main sites active
  b. best achievable coverage for p = 1..8 posts by exact enumeration, with greedy and evenly spaced for comparison
  c. every uncovered stretch longer than 2 km with all main sites active, by direction, with start/end coordinates

Read the output with these limits in mind:
  - All scenario times are ASSUMPTIONS, not measurements.
  - Sites are unverified mapped candidates unless a census row marks them field-checked: otherwise not visited,
    not confirmed open, staffed, willing or able to respond.
  - The sample points lie on a MODELLED STRETCH taken from an OSRM route. It is not official chainage, and points
    flagged on_NH16_ref_step = False are on another road. Coverage is reported for all points and for the
    NH16-ref points separately.
  - This is modelled reachability of points on a line. It is not crash coverage and not response performance.
"""
from __future__ import annotations
import argparse
import itertools
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

SCENARIOS = [
    ("car (ASSUMPTION: OSRM car time + 1 min delay)", "assumed_scenario_osrm_car_time_plus_1min_delay_min"),
    ("two-wheeler (ASSUMPTION: 45 km/h + 3 min delay)", "assumed_scenario_two_wheeler_45kmh_plus_3min_delay_min"),
    ("two-wheeler sensitivity (ASSUMPTION: 60 km/h + 2 min delay)", "assumed_sensitivity_two_wheeler_60kmh_plus_2min_delay_min"),
]
SUBSETS = ["all sample points", "NH16-ref sample points only"]
SITE_NOTE = "sites are unverified mapped candidates"
STRETCH_NOTE = "modelled stretch from an OSRM route; not official chainage"
DESK_NOTE = "sites are unverified desk candidates (locator listings, register rows and OSM pins; none visited)"
DEFAULT_LABEL = "desk_baseline"
ENUMERATION_LIMIT = 20000  # combinations; above this the exact optimum is found by branch and bound instead
OUTPUT_FILES = ("segment_coverage_all_sites.csv", "segment_coverage_by_posts.csv", "segment_uncovered_stretches.csv")


def pct(mask: np.ndarray) -> float:
    return round(100.0 * float(mask.mean()), 2) if mask.size else float("nan")


def exact_best(cov: np.ndarray, p: int) -> tuple[tuple[int, ...], int, int]:
    """Best combination by exact enumeration; also how many combinations tie for best."""
    best, best_n, ties = None, -1, 0
    for combo in itertools.combinations(range(cov.shape[0]), p):
        n = int(cov[list(combo)].any(axis=0).sum())
        if n > best_n:
            best, best_n, ties = combo, n, 1
        elif n == best_n:
            ties += 1
    return best, best_n, ties


def exact_best_branch_and_bound(cov: np.ndarray, p: int) -> tuple[tuple[int, ...], int]:
    """Exact best coverage with p sites for site lists too long to enumerate. Same optimum VALUE as exact_best.

    Depth-first search over sites ordered by marginal gain, cut off whenever the points already covered plus the
    k largest remaining gains cannot beat the best set found so far. Sites that cover nothing new are skipped.
    The number of tied combinations is not counted. The returned set is padded to p sites if fewer suffice.
    """
    n, npts = cov.shape
    masks = [int("".join("1" if x else "0" for x in row), 2) for row in cov]
    start, covered0 = greedy(cov, p)
    best = {"n": covered0, "set": tuple(start)}

    def search(cands: list[int], chosen: tuple[int, ...], covered: int, count: int, left: int) -> None:
        if count > best["n"]:
            best["n"], best["set"] = count, chosen
        if left == 0:
            return
        gains = sorted(((masks[i] & ~covered).bit_count(), i) for i in cands)
        gains = [(g, i) for g, i in reversed(gains) if g > 0]
        for j, (g, i) in enumerate(gains):
            if count + sum(x for x, _ in gains[j:j + left]) <= best["n"]:
                return  # even the best remaining gains cannot improve on the current best
            search([k for _, k in gains[j + 1:]], chosen + (i,), covered | masks[i], count + g, left - 1)

    search(list(range(n)), (), 0, 0, p)
    chosen = list(best["set"])
    chosen += [i for i in range(n) if i not in chosen][:max(0, p - len(chosen))]
    return tuple(sorted(chosen)), best["n"]


def greedy(cov: np.ndarray, p: int) -> tuple[list[int], int]:
    chosen: list[int] = []
    covered = np.zeros(cov.shape[1], dtype=bool)
    for _ in range(p):
        gains = [(-1 if i in chosen else int((covered | cov[i]).sum())) for i in range(cov.shape[0])]
        i = int(np.argmax(gains))  # first site wins a tie
        chosen.append(i); covered |= cov[i]
    return chosen, int(covered.sum())


def evenly_spaced(pos_km: np.ndarray, p: int) -> list[int]:
    """Same rule as compare_routed_placements.py: nearest unused site to each of p equal-interval midpoints of pos_km."""
    lo, hi = float(pos_km.min()), float(pos_km.max())
    chosen: list[int] = []
    for i in range(p):
        target = lo + (i + 0.5) * (hi - lo) / p
        order = sorted((j for j in range(len(pos_km)) if j not in chosen), key=lambda j: (abs(pos_km[j] - target), pos_km[j]))
        chosen.append(order[0])
    return chosen


def uncovered_runs(uncovered: np.ndarray) -> list[tuple[int, int]]:
    """Runs of consecutive True values as (first index, last index), in order."""
    runs, start = [], None
    for k in range(len(uncovered) + 1):
        if k < len(uncovered) and uncovered[k]:
            start = k if start is None else start
            continue
        if start is not None:
            runs.append((start, k - 1))
            start = None
    return runs


def label_slug(label: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", label.strip()).strip("._")
    if not slug:
        raise ValueError("--label must contain at least one letter or digit")
    return slug


POS_NOTE = "evenly spaced uses provisional pos_km"
POS_NOTE_PROJECTED = "evenly spaced uses each site's projected position along the northbound modelled stretch"


def position_note(sites_path: Path) -> str:
    cols = pd.read_csv(sites_path, nrows=0).columns
    return POS_NOTE_PROJECTED if "pos_km_basis" in cols else POS_NOTE


def load_sites(sites_path: Path, matrix: pd.DataFrame, baseline_sites_path: Path) -> tuple[list[str], np.ndarray, str]:
    """Main sites in pos_km order, checked against the matrix. Returns ids, pos_km and the note describing the sites."""
    sites = pd.read_csv(sites_path)
    sites["site_id"] = sites.site_id.astype(str)
    sites = sites[sites.model_use.eq("main")].sort_values("pos_km")
    in_matrix = set(matrix.site_id.astype(str))
    site_ids = [x for x in sites.site_id if x in in_matrix]
    missing = [x for x in sites.site_id if x not in in_matrix]
    if missing:
        raise ValueError(f"Main sites missing from the matrix: {missing}. A new site list needs a new OSRM table first: "
                         f"python corridor_osrm.py matrix --sites {sites_path.name} --matrix-out <new file> (network step).")
    # A site that has moved needs new routing. Use coordinates stored in the matrix if present; otherwise compare
    # with the site list the saved matrix was built from.
    if {"site_latitude", "site_longitude"}.issubset(matrix.columns):
        ref = matrix.drop_duplicates("site_id").assign(site_id=lambda d: d.site_id.astype(str)).set_index("site_id")[["site_latitude", "site_longitude"]]
        ref.columns = ["latitude", "longitude"]
    else:
        base = pd.read_csv(baseline_sites_path)
        ref = base.assign(site_id=base.site_id.astype(str)).set_index("site_id")[["latitude", "longitude"]]
    cur = sites.set_index("site_id")
    moved = [x for x in site_ids if x in ref.index and (abs(float(cur.at[x, "latitude"]) - float(ref.at[x, "latitude"])) > 1e-6
                                                         or abs(float(cur.at[x, "longitude"]) - float(ref.at[x, "longitude"])) > 1e-6)]
    if moved:
        raise ValueError(f"Sites whose coordinates differ from those the matrix was built with: {moved}. "
                         "Fetch a new OSRM table for this site list first (network step); coverage was not computed.")
    pos_km = cur.loc[site_ids, "pos_km"].to_numpy(float)
    note = DESK_NOTE if "provenance" in sites.columns else SITE_NOTE
    if "field_checked" in sites.columns:
        n_fc = int(cur.loc[site_ids, "field_checked"].astype(str).str.lower().eq("yes").sum())
        note = f"{n_fc} of {len(site_ids)} sites marked field-checked in the census; the rest are unverified mapped candidates"
    return site_ids, pos_km, note


def compute(m: pd.DataFrame, site_ids: list[str], pos_km: np.ndarray, thresholds: list[float], max_posts: int = 8,
            min_uncovered_km: float = 2.0, site_note: str = SITE_NOTE, pos_note: str = POS_NOTE) -> dict:
    """Coverage tables from a saved matrix. Pure arithmetic: no file or network access."""
    pts = (m[["direction", "sequence", "distance_along_modelled_stretch_km", "sample_latitude", "sample_longitude", "on_NH16_ref_step"]]
           .drop_duplicates(["direction", "sequence"]).sort_values(["direction", "sequence"]).reset_index(drop=True))
    on16 = pts.on_NH16_ref_step.astype(str).str.lower().eq("true").to_numpy()
    spacing = float(pts.distance_along_modelled_stretch_km.diff().dropna().abs().replace(0, np.nan).min())
    key = pd.MultiIndex.from_frame(pts[["direction", "sequence"]])
    have_pos = not np.isnan(pos_km).any()
    scenarios = [(label, col) for label, col in SCENARIOS if col in m.columns]
    skipped = [col for _, col in SCENARIOS if col not in m.columns]

    all_rows, place_rows, gap_rows = [], [], []
    for label, col in scenarios:
        wide = m.pivot(index="site_id", columns=["direction", "sequence"], values=col).loc[site_ids, key].to_numpy(float)
        for T in thresholds:
            cov_all = np.nan_to_num(wide, nan=np.inf) <= T
            any_all = cov_all.any(axis=0)
            # a. all main sites active
            row = {"scenario": label, "T_min": T, "main_sites": len(site_ids), "sample_points": len(pts),
                   "covered_pct_all_points": pct(any_all), "covered_pct_NH16_ref_points": pct(any_all[on16])}
            for d in pts.direction.unique():
                row[f"covered_pct_{d}"] = pct(any_all[(pts.direction == d).to_numpy()])
            all_rows.append(row)
            # b. placements
            for subset in SUBSETS:
                keep = np.ones(len(pts), bool) if subset == SUBSETS[0] else on16
                cov = cov_all[:, keep]
                ceiling = pct(cov.any(axis=0))
                for p in range(1, min(max_posts, len(site_ids)) + 1):
                    if math.comb(len(site_ids), p) <= ENUMERATION_LIMIT:
                        ex, ex_n, ties = exact_best(cov, p)
                    else:  # too many combinations to list; ties are not counted
                        (ex, ex_n), ties = exact_best_branch_and_bound(cov, p), None
                    gr, gr_n = greedy(cov, p)
                    ev = evenly_spaced(pos_km, p) if have_pos else []
                    ev_n = int(cov[ev].any(axis=0).sum()) if have_pos else None
                    n = cov.shape[1]
                    if not have_pos:
                        verdict = ("tie: exact = greedy" if ex_n == gr_n else "exact highest; greedy lower") + "; evenly spaced not computed (a site has no pos_km)"
                    elif ex_n == gr_n == ev_n:
                        verdict = "tie: exact = greedy = evenly spaced"
                    elif ex_n == gr_n:
                        verdict = "tie: exact = greedy; evenly spaced lower"
                    elif ex_n == ev_n:
                        verdict = "tie: exact = evenly spaced; greedy lower"
                    else:
                        verdict = "exact highest; greedy and evenly spaced lower"
                    place_rows.append({
                        "scenario": label, "T_min": T, "sample_subset": subset, "posts_p": p, "points_in_subset": n,
                        "exact_best_pct": round(100 * ex_n / n, 2), "greedy_pct": round(100 * gr_n / n, 2),
                        "evenly_spaced_pct": round(100 * ev_n / n, 2) if have_pos else None, "all_main_sites_pct": ceiling, "comparison": verdict,
                        "exact_combinations_tied_for_best": ties,
                        "exact_sites": "|".join(site_ids[i] for i in ex), "greedy_sites": "|".join(site_ids[i] for i in gr),
                        "evenly_spaced_sites": "|".join(site_ids[i] for i in ev),
                        "note": f"{site_note}; scenario time is an assumption; {STRETCH_NOTE}; {pos_note}",
                    })
            # c. uncovered stretches with all main sites active
            for d in pts.direction.unique():
                g = pts[(pts.direction == d).to_numpy()]
                unc = ~any_all[g.index.to_numpy()]
                g16 = g.on_NH16_ref_step.astype(str).str.lower().eq("true")
                for first, last in uncovered_runs(unc):
                    a, b, npts = g.iloc[first], g.iloc[last], last - first + 1
                    length = npts * spacing
                    if length > min_uncovered_km:
                        gap_rows.append({
                            "scenario": label, "T_min": T, "direction": d,
                            "from_km": a.distance_along_modelled_stretch_km, "to_km": b.distance_along_modelled_stretch_km,
                            "uncovered_sample_points": npts, "approx_uncovered_length_km": round(length, 1),
                            "start_latitude": a.sample_latitude, "start_longitude": a.sample_longitude,
                            "end_latitude": b.sample_latitude, "end_longitude": b.sample_longitude,
                            "points_not_on_NH16_ref_step": int((~g16).iloc[first:last + 1].sum()),
                            "note": f"length = uncovered points x {spacing:g} km spacing (resolution {spacing:g} km); start/end are the first and last uncovered sample points; {STRETCH_NOTE}",
                        })
    return {"all_sites": pd.DataFrame(all_rows), "by_posts": pd.DataFrame(place_rows), "uncovered": pd.DataFrame(gap_rows),
            "points": pts, "on16": on16, "spacing": spacing, "scenarios": scenarios, "skipped_columns": skipped}


def run(matrix_path: Path, sites_path: Path, baseline_sites_path: Path, out_root: Path, label: str = DEFAULT_LABEL,
        thresholds: list[float] | None = None, max_posts: int = 8, min_uncovered_km: float = 2.0, quiet: bool = False) -> Path:
    thresholds = thresholds or [5.0, 10.0, 15.0]
    m = pd.read_csv(matrix_path)
    site_ids, pos_km, site_note = load_sites(sites_path, m, baseline_sites_path)
    res = compute(m, site_ids, pos_km, thresholds, max_posts, min_uncovered_km, site_note, position_note(sites_path))
    a_df, p_df, g_df = res["all_sites"], res["by_posts"], res["uncovered"]
    out_dir = out_root / label_slug(label)
    out_dir.mkdir(parents=True, exist_ok=True)
    a_df.to_csv(out_dir / OUTPUT_FILES[0], index=False)
    p_df.to_csv(out_dir / OUTPUT_FILES[1], index=False)
    g_df.to_csv(out_dir / OUTPUT_FILES[2], index=False)
    (out_dir / "run_info.txt").write_text(
        f"label: {label}\nsites file: {sites_path.name}\nmatrix file: {matrix_path.name}\nmain sites ({len(site_ids)}): {' '.join(site_ids)}\n"
        f"sites: {site_note}\nscenario times: assumptions, not measurements\nstretch: {STRETCH_NOTE}\n", encoding="utf-8")
    if quiet:
        return out_dir
    pts, on16, spacing = res["points"], res["on16"], res["spacing"]
    for col in res["skipped_columns"]:
        print(f"WARNING: scenario column {col} is not in the saved matrix; rerun corridor_osrm.py matrix to add it. Skipped.\n")
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 500); pd.set_option("display.max_colwidth", 60)
    print(f"SEGMENT COVERAGE ON THE MODELLED STRETCH [{label}]: modelled reachability of 1 km sample points, not crash coverage")
    print(f"Limits: {site_note}; all scenario times are assumptions; {STRETCH_NOTE}.")
    print(f"Sample points: {len(pts)} ({int(on16.sum())} on an NH16-ref step, {int((~on16).sum())} on another road); main sites: {len(site_ids)}; spacing {spacing:g} km\n")
    print("(a) COVERAGE WITH ALL MAIN SITES ACTIVE (% of sample points within T)")
    print(a_df.to_string(index=False))
    for subset in SUBSETS:
        print(f"\n(b) COVERAGE BY NUMBER OF POSTS, {subset.upper()} (% of points; exact / greedy / evenly spaced)")
        for label_s, _ in res["scenarios"]:
            sub = p_df[(p_df.sample_subset == subset) & (p_df.scenario == label_s)]
            print(f"\n  {label_s}")
            print(sub[["T_min", "posts_p", "exact_best_pct", "greedy_pct", "evenly_spaced_pct", "all_main_sites_pct", "comparison", "exact_sites"]].to_string(index=False))
    print(f"\n(c) UNCOVERED STRETCHES LONGER THAN {min_uncovered_km:g} km WITH ALL MAIN SITES ACTIVE")
    print(g_df.drop(columns=["note"]).to_string(index=False) if len(g_df) else "  none")
    print(f"\nWrote {', '.join(str(out_dir / f) for f in OUTPUT_FILES)}")
    return out_dir


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=str(here))
    ap.add_argument("--routing-dir", default=str(here / "routing_output"))
    ap.add_argument("--sites", default=None, help="Site list CSV (default: candidate_sites.csv in --data-dir). A new list needs a new OSRM table first.")
    ap.add_argument("--matrix", default=None, help="Saved corridor matrix (default: corridor_travel_time_matrix_osrm.csv in --routing-dir)")
    ap.add_argument("--label", default=DEFAULT_LABEL, help="Name of this run; outputs go to <out-root>/<label>/")
    ap.add_argument("--out-root", default=str(here / "outputs"))
    ap.add_argument("--thresholds", default="5,10,15")
    ap.add_argument("--max-posts", type=int, default=8)
    ap.add_argument("--min-uncovered-km", type=float, default=2.0)
    args = ap.parse_args()
    data_dir, rdir = Path(args.data_dir), Path(args.routing_dir)
    run(Path(args.matrix) if args.matrix else rdir / "corridor_travel_time_matrix_osrm.csv",
        Path(args.sites) if args.sites else data_dir / "candidate_sites.csv", data_dir / "candidate_sites.csv",
        Path(args.out_root), args.label, [float(x) for x in args.thresholds.split(",") if x.strip()], args.max_posts, args.min_uncovered_km)


if __name__ == "__main__":
    main()
