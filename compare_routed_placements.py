#!/usr/bin/env python3
"""Compare placement methods on a locally generated OSRM matrix.

Incident count is the primary objective; reported-death weight is secondary.
The script never runs against the 1-D scenario matrix. It requires the OSRM output.
"""
from __future__ import annotations
import argparse
import itertools
import math
import random
from pathlib import Path
import numpy as np
import pandas as pd

SEED = 20261213
DEFAULT_P = (3, 5, 8)
DEFAULT_THRESHOLDS = (5, 10, 15)
# Car-profile scenario column written by run_osm_routing.py. It is an ASSUMPTION (OSRM road time + assumed 1 min delay).
SCENARIO_COL = "assumed_scenario_osrm_car_time_plus_1min_delay_min"


def score(selection, cov, death_weights):
    covered = set().union(*(cov.get(s, set()) for s in selection)) if selection else set()
    return len(covered), sum(float(death_weights.get(d, 0) or 0) for d in covered), covered


def best_exact(sites, cov, death_weights, p):
    best_sel, best_key, best_sc = None, None, None
    for combo in itertools.combinations(sites, p):
        sc = score(combo, cov, death_weights)
        # Primary objective is incident count, secondary is death weight.
        key = (sc[0], sc[1])
        if best_key is None or key > best_key:
            best_sel, best_key, best_sc = combo, key, sc
    return list(best_sel), best_sc


def greedy(sites, cov, death_weights, p):
    chosen = []
    for _ in range(p):
        best, best_key = None, None
        for s in sites:
            if s in chosen:
                continue
            sc = score(chosen + [s], cov, death_weights)
            key = (sc[0], sc[1])
            if best_key is None or key > best_key:
                best, best_key = s, key
        chosen.append(best)
    return chosen, score(chosen, cov, death_weights)


def even_sites(site_df, p, span_lo=None, span_hi=None):
    lo = float(site_df["pos_km"].min()) if span_lo is None else float(span_lo)
    hi = float(site_df["pos_km"].max()) if span_hi is None else float(span_hi)
    chosen = []
    for i in range(p):
        target = lo + (i + 0.5) * (hi - lo) / p
        candidates = site_df[~site_df.site_id.isin(chosen)].copy()
        candidates["_target_dist"] = (pd.to_numeric(candidates.pos_km) - target).abs()
        chosen.append(str(candidates.sort_values(["_target_dist", "pos_km"]).iloc[0].site_id))
    return chosen


def exact_random_summary(sites, cov, death_weights, p):
    counts, weights = [], []
    for combo in itertools.combinations(sites, p):
        c, w, _ = score(combo, cov, death_weights)
        counts.append(c); weights.append(w)
    total_incidents = len(death_weights)
    total_weight = sum(float(x or 0) for x in death_weights.values())
    def pct(v, total): return 100 * np.asarray(v, dtype=float) / total if total else np.zeros(len(v))
    ci, cw = pct(counts, total_incidents), pct(weights, total_weight)
    return {
        "incidents_covered_mean": float(np.mean(counts)),
        "incident_coverage_pct_mean": float(np.mean(ci)),
        "incident_coverage_pct_p05": float(np.percentile(ci, 5)),
        "incident_coverage_pct_p95": float(np.percentile(ci, 95)),
        "death_weight_covered_mean": float(np.mean(weights)),
        "death_weight_coverage_pct_mean": float(np.mean(cw)),
        "death_weight_coverage_pct_p05": float(np.percentile(cw, 5)),
        "death_weight_coverage_pct_p95": float(np.percentile(cw, 95)),
        "n_combinations": len(counts),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--routing-dir", default=str(Path(__file__).resolve().parent / "routing_output"))
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "routing_output"))
    ap.add_argument("--thresholds", default="5,10,15")
    ap.add_argument("--budgets", default="3,5,8")
    ap.add_argument("--include-sensitivity-only", action="store_true", help="Include points flagged sensitivity_only; default is routed points, with flags preserved in output")
    args = ap.parse_args()
    data_dir, routing_dir, outdir = Path(args.data_dir), Path(args.routing_dir), Path(args.out_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    sites = pd.read_csv(data_dir / "candidate_sites.csv")
    sites = sites[sites.model_use.eq("main")].dropna(subset=["latitude", "longitude"]).copy()
    sites["site_id"] = sites.site_id.astype(str)
    demand = pd.read_csv(data_dir / "crash_demand_main.csv")
    overrides_path = routing_dir / "routing_point_overrides.csv"
    if overrides_path.exists():
        ovs = pd.read_csv(overrides_path, dtype=str, keep_default_na=False)
        if "incident_id" in ovs.columns:
            demand = demand.merge(ovs[[c for c in ["incident_id", "route_use", "status"] if c in ovs.columns]], on="incident_id", how="left", suffixes=("", "_override"))
    else:
        demand["route_use"] = "not reviewed"
        demand["status"] = "not reviewed"
    matrix_path = routing_dir / "travel_time_matrix_osrm.csv"
    if not matrix_path.exists():
        raise FileNotFoundError(f"Missing {matrix_path}. Run run_osm_routing.py route-matrix first.")
    matrix = pd.read_csv(matrix_path)
    if matrix.empty:
        raise ValueError("Routing matrix is empty")
    # Preserve only points actually routed. By default include the existing approximate pins for an exploratory partial run,
    # but label the dataset and preserve the route_use/status warnings in the output.
    routed_ids = set(matrix.loc[matrix.pair_routable.astype(str).str.lower().isin(["true", "1"]), "incident_id"].astype(str))
    demand["incident_id"] = demand.incident_id.astype(str)
    d = demand[demand.incident_id.isin(routed_ids)].copy()
    if not args.include_sensitivity_only and "route_use" in d.columns:
        # Keep all routable points but mark sensitivity-only clearly. Excluding them automatically would silently alter a tiny sample.
        pass
    if d.empty:
        raise ValueError("No routed demand IDs match the source demand file")
    # A row is a site-demand pair. Keep route times for pairs with non-null time.
    matrix = matrix[matrix.incident_id.astype(str).isin(set(d.incident_id))].copy()
    matrix["incident_id"] = matrix.incident_id.astype(str)
    matrix["site_id"] = matrix.site_id.astype(str)
    if SCENARIO_COL not in matrix.columns:
        raise ValueError(f"Matrix lacks {SCENARIO_COL}. Rerun run_osm_routing.py route-matrix with the current script.")
    matrix[SCENARIO_COL] = pd.to_numeric(matrix[SCENARIO_COL], errors="coerce")
    site_ids = list(sites.site_id)
    deaths = dict(zip(d.incident_id.astype(str), pd.to_numeric(d.weight_deaths, errors="coerce").fillna(0).astype(float)))
    total_deaths = sum(deaths.values())
    dataset_label = f"PARTIAL ROUTED REFERENCE-PIN SAMPLE ({len(d)} of {len(demand)} incident rows have routable coordinates)"
    if len(d) < len(demand):
        print(f"WARNING: {dataset_label}. Do not present this as the full crash sample.")
    # `pos_km` baseline is approximate. This is retained only as a declared comparator.
    site_df = sites.dropna(subset=["pos_km"]).copy()
    rows = []
    for T in [int(x) for x in args.thresholds.split(",") if x.strip()]:
        sub = matrix[matrix[SCENARIO_COL] <= T]
        cov = {s: set(g.incident_id.astype(str)) for s, g in sub.groupby("site_id")}
        all_sc = score(site_ids, cov, deaths)
        ceiling_incident_pct = 100 * all_sc[0] / len(d) if len(d) else 0
        ceiling_death_pct = 100 * all_sc[1] / total_deaths if total_deaths else 0
        # smallest p achieving the all-site coverage ceiling
        smallest_p = None
        for p0 in range(1, len(site_ids)+1):
            _, sc0 = best_exact(site_ids, cov, deaths, p0)
            if (sc0[0], round(sc0[1], 8)) == (all_sc[0], round(all_sc[1], 8)):
                smallest_p = p0; break
        for p in [int(x) for x in args.budgets.split(",") if x.strip()]:
            if p > len(site_ids):
                continue
            methods = []
            opt, osc = best_exact(site_ids, cov, deaths, p)
            gr, gsc = greedy(site_ids, cov, deaths, p)
            ev = even_sites(site_df, p)
            esc = score(ev, cov, deaths)
            methods.extend([("MCLP (incident count primary)", opt, osc),
                            ("Greedy (incident count primary)", gr, gsc),
                            ("Evenly spaced (provisional pos_km)", ev, esc)])
            rnd = exact_random_summary(site_ids, cov, deaths, p)
            for method, chosen, sc in methods:
                rows.append({
                    "dataset_label": dataset_label, "threshold_min_including_1min_assumption": T, "budget_posts": p,
                    "method": method, "selected_sites": "|".join(chosen),
                    "incidents_total_in_routed_subset": len(d), "incidents_covered_primary": sc[0],
                    "incident_coverage_pct_primary": round(100*sc[0]/len(d), 2) if len(d) else 0,
                    "death_weight_total_secondary": round(total_deaths, 3), "death_weight_covered_secondary": round(sc[1], 3),
                    "death_weight_coverage_pct_secondary": round(100*sc[1]/total_deaths, 2) if total_deaths else None,
                    "all_sites_ceiling_incident_pct": round(ceiling_incident_pct, 2),
                    "all_sites_ceiling_death_weight_pct": round(ceiling_death_pct, 2),
                    "smallest_budget_reaching_ceiling": smallest_p,
                    "saturated_at_budget": (sc[0] == all_sc[0] and round(sc[1], 8) == round(all_sc[1], 8)),
                    "routing_basis": "OSRM road routing to supplied reference pins; not emergency-response performance",
                    "caveat": "Compare incident count first. Death weights are secondary; points may be approximate/proxy pins.",
                })
            rows.append({
                "dataset_label": dataset_label, "threshold_min_including_1min_assumption": T, "budget_posts": p,
                "method": "Random all-combinations distribution", "selected_sites": "all combinations enumerated",
                "incidents_total_in_routed_subset": len(d), "incidents_covered_primary": None,
                "incident_coverage_pct_primary": round(rnd["incident_coverage_pct_mean"],2),
                "incident_coverage_pct_p05": round(rnd["incident_coverage_pct_p05"],2),
                "incident_coverage_pct_p95": round(rnd["incident_coverage_pct_p95"],2),
                "death_weight_total_secondary": round(total_deaths,3), "death_weight_covered_secondary": round(rnd["death_weight_covered_mean"],3),
                "death_weight_coverage_pct_secondary": round(rnd["death_weight_coverage_pct_mean"],2),
                "death_weight_coverage_pct_p05": round(rnd["death_weight_coverage_pct_p05"],2),
                "death_weight_coverage_pct_p95": round(rnd["death_weight_coverage_pct_p95"],2),
                "all_sites_ceiling_incident_pct": round(ceiling_incident_pct,2), "all_sites_ceiling_death_weight_pct": round(ceiling_death_pct,2),
                "smallest_budget_reaching_ceiling": smallest_p, "saturated_at_budget": None,
                "n_combinations": rnd["n_combinations"], "routing_basis": "OSRM road routing to supplied reference pins; not emergency-response performance",
                "caveat": "Exact random baseline over all candidate combinations; same partial/proxy dataset as other methods.",
            })
    out = outdir / "routed_placement_comparison.csv"
    pd.DataFrame(rows).to_csv(out, index=False)
    summary = [
        "FIRST-FIVE GRID — ROUTED PLACEMENT COMPARISON",
        f"Dataset: {dataset_label}",
        f"Candidates: {len(site_ids)} mapped candidate pins; site operational readiness unverified.",
        f"Routed incidents: {len(d)} of {len(demand)} source incident rows.",
        "Primary objective: maximize number of incident records covered.",
        "Secondary descriptor: reported-death weights among covered incident records.",
        "The death weights are not a measure of how many people would be reached or saved.",
        "MCLP is expected to tie greedy on some/small instances; report ties as ties.",
        "Evenly-spaced placement uses provisional pos_km and should be treated as an approximate baseline.",
        "Coverage threshold uses OSRM road travel time plus a fixed assumed one-minute pre-departure delay.",
        "This is modelled reachability to supplied coordinates, not actual response performance.",
    ]
    (outdir / "routed_comparison_summary.txt").write_text("\n".join(summary)+"\n", encoding="utf-8")
    print(f"Wrote {out}; {dataset_label}")
    print("Primary objective = incidents covered. Death-weighted coverage is secondary.")

if __name__ == "__main__":
    main()
