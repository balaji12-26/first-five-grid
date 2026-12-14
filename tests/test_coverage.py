"""Tests for the coverage arithmetic (tiny hand-made fixture, NOT real data) and for reproduce.py."""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import segment_coverage as SC  # noqa: E402

CAR = "assumed_scenario_osrm_car_time_plus_1min_delay_min"


@pytest.fixture
def toy():
    """3 made-up sites x 6 made-up points, 1 km apart. Minutes to each point; 9 means far away.

    Within 5 min: A reaches points 0,1; B reaches 2,3; C reaches 1,2; nobody reaches 4,5. Point 3 is off NH16.
    """
    minutes = {"A": [1, 2, 9, 9, 9, 9], "B": [9, 9, 3, 4, 9, 9], "C": [9, 2, 3, 9, 9, 9]}
    rows = [{"site_id": s, "direction": "northbound", "sequence": i, "distance_along_modelled_stretch_km": float(i),
             "sample_latitude": 0.0, "sample_longitude": float(i), "on_NH16_ref_step": i != 3, CAR: float(t)}
            for s, ts in minutes.items() for i, t in enumerate(ts)]
    return pd.DataFrame(rows), ["A", "B", "C"], np.array([0.0, 5.0, 10.0])


def test_all_sites_coverage(toy):
    m, ids, pos = toy
    a = SC.compute(m, ids, pos, [5.0])["all_sites"].iloc[0]
    assert a.covered_pct_all_points == 66.67          # 4 of 6 points
    assert a.covered_pct_NH16_ref_points == 60.0      # 3 of the 5 NH16 points (0, 1, 2)
    assert a.main_sites == 3 and a.sample_points == 6


def test_exact_greedy_and_evenly_spaced(toy):
    m, ids, pos = toy
    p = SC.compute(m, ids, pos, [5.0], max_posts=3)["by_posts"]
    p = p[p.sample_subset == "all sample points"].set_index("posts_p")
    assert p.loc[1, "exact_best_pct"] == 33.33 and p.loc[1, "exact_combinations_tied_for_best"] == 3   # each site alone reaches 2 points
    assert p.loc[1, "evenly_spaced_pct"] == 33.33 and p.loc[1, "evenly_spaced_sites"] == "B"           # middle site
    assert p.loc[2, "exact_best_pct"] == 66.67 and p.loc[2, "exact_sites"] == "A|B"
    assert p.loc[2, "greedy_pct"] == 66.67 and p.loc[2, "comparison"] == "tie: exact = greedy = evenly spaced"
    assert p.loc[3, "exact_best_pct"] == 66.67 == p.loc[3, "all_main_sites_pct"]                      # a third post adds nothing


def test_exact_beats_greedy_when_greedy_is_trapped():
    # One site reaches the 4 middle points; two others reach 3 each and together reach all 6. Greedy takes the big one first.
    cov = np.array([[0, 1, 1, 1, 1, 0], [1, 1, 1, 0, 0, 0], [0, 0, 0, 1, 1, 1]], dtype=bool)
    assert SC.exact_best(cov, 2)[:2] == ((1, 2), 6)
    assert SC.greedy(cov, 2) == ([0, 1], 5)


def test_uncovered_stretches(toy):
    m, ids, pos = toy
    assert SC.uncovered_runs(np.array([False, True, True, False, True])) == [(1, 2), (4, 4)]
    assert len(SC.compute(m, ids, pos, [5.0])["uncovered"]) == 0                 # 2 points x 1 km is not longer than 2 km
    g = SC.compute(m, ids, pos, [5.0], min_uncovered_km=1.5)["uncovered"]
    assert len(g) == 1 and g.iloc[0].from_km == 4.0 and g.iloc[0].to_km == 5.0 and g.iloc[0].approx_uncovered_length_km == 2.0


def test_threshold_is_inclusive(toy):
    m, ids, pos = toy
    assert SC.compute(m, ids, pos, [1.0])["all_sites"].iloc[0].covered_pct_all_points == 16.67   # only point 0, at exactly 1 min
    assert SC.compute(m, ids, pos, [0.99])["all_sites"].iloc[0].covered_pct_all_points == 0.0


def test_reproduce_matches_saved_run5_tables(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "reproduce.py"), "--out-root", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Network access blocked" in r.stdout
    for name in SC.OUTPUT_FILES:
        rebuilt, saved = pd.read_csv(tmp_path / "desk_baseline" / name), pd.read_csv(ROOT / "routing_output" / name)
        pd.testing.assert_frame_equal(rebuilt, saved)
        assert (tmp_path / "desk_baseline" / name).read_bytes() == (ROOT / "routing_output" / name).read_bytes()
    html = (tmp_path / "map.html").read_text(encoding="utf-8")
    assert "SIMULATION" in html and "NOT response times" in html


def test_importer_refuses_the_example_file():
    r = subprocess.run([sys.executable, str(ROOT / "import_census.py"), str(ROOT / "census_EXAMPLE_not_real.csv")], capture_output=True, text=True)
    assert r.returncode == 2 and "REFUSED" in r.stderr


def test_branch_and_bound_gives_the_same_optimum_as_enumeration():
    rng = np.random.default_rng(7)
    for _ in range(60):
        cov = rng.random((int(rng.integers(3, 11)), int(rng.integers(5, 30)))) < 0.25
        for p in range(1, min(cov.shape[0], 5) + 1):
            chosen, n = SC.exact_best_branch_and_bound(cov, p)
            assert n == SC.exact_best(cov, p)[1]
            assert len(chosen) == p and int(cov[list(chosen)].any(axis=0).sum()) == n


def test_evenly_spaced_uses_the_position_column():
    # Positions 0, 1, 2, 10: with two posts the targets are 2.5 and 7.5, so the picks are the sites at 2 and 10.
    assert SC.evenly_spaced(np.array([0.0, 1.0, 2.0, 10.0]), 2) == [2, 3]
