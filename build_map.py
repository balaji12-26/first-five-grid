#!/usr/bin/env python3
"""First-Five Grid: build outputs/map.html from saved files. No network calls.

  python build_map.py                       # desk baseline
  python build_map.py --sites candidate_sites_field.csv --matrix <matrix for that list> --label field_14dec

The page is one self-contained HTML file: the data is embedded as JSON and the Leaflet library (vendor/leaflet-1.9.4,
BSD 2-Clause) is embedded too. Only the background map tiles need a connection; without one the corridor, sites and
coverage are drawn on a plain background. It has two modes:
  Coverage  both carriageways with every 1 km sample point coloured covered/uncovered for the chosen scenario,
            threshold and number of posts (exact-optimal set), uncovered stretches longer than 2 km, candidate
            sites, the Old NH16 Road section, and crash proxy pins drawn as approximate.
  Dispatch  SIMULATION ONLY. Nothing is sent to any person or service.

Everything shown is modelled reachability under assumed speeds, from unverified mapped candidate sites unless a
census row marks a site field-checked. It is not a response time.
"""
from __future__ import annotations
import argparse
import base64
import json
import math
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

import segment_coverage as SC

SCENARIO_KEYS = {
    "assumed_scenario_osrm_car_time_plus_1min_delay_min": ("car", "Car (assumed: OSRM car time + 1 min delay)"),
    "assumed_scenario_two_wheeler_45kmh_plus_3min_delay_min": ("tw45", "Two-wheeler 45 (assumed: 45 km/h + 3 min delay)"),
    "assumed_sensitivity_two_wheeler_60kmh_plus_2min_delay_min": ("tw60", "Two-wheeler 60 (assumed sensitivity: 60 km/h + 2 min delay)"),
}
VENDOR_LEAFLET = Path(__file__).resolve().parent / "vendor" / "leaflet-1.9.4"
CAVEAT = ("Unverified mapped candidate sites · assumed speeds and delays · modelled reachability on a modelled stretch "
          "(not official chainage) · NOT response times")


def cumdist_m(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    p1, p2 = np.radians(lat[:-1]), np.radians(lat[1:])
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon[1:] - lon[:-1]) / 2) ** 2
    return np.concatenate([[0.0], np.cumsum(2 * 6371000.0 * np.arcsin(np.sqrt(a)))])


def clean(v):
    """JSON-safe scalar: NaN becomes an empty string."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return v.item() if hasattr(v, "item") else v


def build_data(data_dir: Path, rdir: Path, sites_path: Path, matrix_path: Path, label: str) -> dict:
    m = pd.read_csv(matrix_path)
    site_ids, pos_km, site_note = SC.load_sites(sites_path, m, data_dir / "candidate_sites.csv")
    res = SC.compute(m, site_ids, pos_km, [5.0, 10.0, 15.0], 8, 2.0, site_note, SC.position_note(sites_path))
    pts_meta = pd.read_csv(rdir / "corridor_sample_points.csv")
    steps = pd.read_csv(rdir / "corridor_step_audit.csv")
    scenarios = [{"key": SCENARIO_KEYS[col][0], "label": SCENARIO_KEYS[col][1], "column": col} for _, col in res["scenarios"]]

    dirs = {}
    for d in ("northbound", "southbound"):
        gj = json.loads((rdir / f"corridor_{d}.geojson").read_text(encoding="utf-8"))["features"][0]
        xy = np.asarray(gj["geometry"]["coordinates"], dtype=float)
        lat, lon = xy[:, 1], xy[:, 0]
        cum = cumdist_m(lat, lon)
        pm = pts_meta[pts_meta.direction.eq(d)].sort_values("sequence")
        pts = [{"seq": int(r.sequence), "km": float(r.distance_along_modelled_stretch_km), "lat": float(r.latitude), "lon": float(r.longitude),
                "status": clean(getattr(r, "alignment_status", "")) or ("NH16 ref" if str(r.on_NH16_ref_step).lower() == "true" else "other road"),
                "nh16": str(r.on_NH16_ref_step).lower() == "true",
                "vi": int(min(np.searchsorted(cum, float(r.distance_along_modelled_stretch_km) * 1000, side="right") - 1, len(cum) - 1))}
               for r in pm.itertuples()]
        pending = []
        st = steps[steps.direction.eq(d)]
        if "accepted_by_name_no_NH16_ref" in st.columns:
            for r in st[st.accepted_by_name_no_NH16_ref.astype(str).str.lower().eq("true")].itertuples():
                i0 = int(np.searchsorted(cum, r.start_along_modelled_stretch_km * 1000, side="left"))
                i1 = int(np.searchsorted(cum, r.end_along_modelled_stretch_km * 1000, side="right"))
                seg = [[round(float(a), 6), round(float(b), 6)] for a, b in zip(lat[i0:i1], lon[i0:i1])]
                if len(seg) >= 2:
                    pending.append({"coords": seg, "name": clean(r.step_name), "km": [float(r.start_along_modelled_stretch_km), float(r.end_along_modelled_stretch_km)]})
        dirs[d] = {"coords": [[round(float(a), 6), round(float(b), 6)] for a, b in zip(lat, lon)],
                   "length_km": gj["properties"].get("modelled_stretch_length_km"), "points": pts, "pending": pending}

    times = {}
    for sc in scenarios:
        wide = m.pivot(index="site_id", columns=["direction", "sequence"], values=sc["column"])
        times[sc["key"]] = {d: [[clean(float(wide.at[s, (d, p["seq"])])) for p in dirs[d]["points"]] for s in site_ids] for d in dirs}

    by_posts = res["by_posts"]
    best = {}
    for sc in scenarios:
        label_s = next(lab for lab, col in res["scenarios"] if col == sc["column"])
        sub = by_posts[(by_posts.scenario == label_s) & (by_posts.sample_subset == SC.SUBSETS[0])]
        best[sc["key"]] = {str(int(T)): {str(int(r.posts_p)): {"sites": r.exact_sites.split("|"), "pct": float(r.exact_best_pct),
                                                                "greedy_pct": float(r.greedy_pct), "even_pct": clean(r.evenly_spaced_pct),
                                                                "tied": clean(r.exact_combinations_tied_for_best), "comparison": r.comparison}
                                             for r in g.itertuples()} for T, g in sub.groupby("T_min")}

    sites = pd.read_csv(sites_path)
    site_rows = []
    for r in sites.dropna(subset=["latitude", "longitude"]).itertuples():
        field = str(getattr(r, "field_checked", "")).lower() == "yes"
        desk = "provenance" in sites.columns
        site_rows.append({"provenance": clean(getattr(r, "provenance", "")), "use_reason": clean(getattr(r, "model_use_reason", "")),
                          "visual": clean(getattr(r, "visual_status", "")), "visual_conf": clean(getattr(r, "inspection_confidence", "")),
                          "id": str(r.site_id), "name": clean(r.name), "lat": float(r.latitude), "lon": float(r.longitude),
                          "use": clean(r.model_use), "type": clean(getattr(r, "facility_type", "")), "field": field,
                          "in_matrix": str(r.site_id) in site_ids,
                          "status": "field-checked (census)" if field else ("unverified desk candidate" if desk else "unverified mapped candidate"),
                          "note": clean(getattr(r, "notes", ""))})

    crashes, pending_crashes = [], []
    dpath = rdir / "demand_routing_points_used.csv"
    if dpath.exists():
        for r in pd.read_csv(dpath).itertuples():
            if str(r.coordinate_available).lower() == "true":
                crashes.append({"id": str(r.incident_id), "lat": float(r.latitude), "lon": float(r.longitude),
                                "reported": clean(r.location_as_reported), "basis": clean(r.coordinate_basis),
                                "route_use": clean(r.route_use), "uncertainty_km": clean(r.uncertainty_km)})
            else:
                pending_crashes.append({"id": str(r.incident_id), "reported": clean(r.location_as_reported)})

    return {"label": label, "generated": time.strftime("%Y-%m-%d %H:%M"), "caveat": CAVEAT, "site_note": site_note,
            "sites_file": sites_path.name, "matrix_file": matrix_path.name, "scenarios": scenarios, "thresholds": [5, 10, 15],
            "matrix_sites": site_ids, "sites": site_rows, "dirs": dirs, "times": times, "best": best,
            "crashes": crashes, "pending_crashes": pending_crashes, "ack_window_s": 60}


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>First-Five Grid: modelled reachability map</title>
<style>/* Leaflet 1.9.4 CSS, BSD 2-Clause, embedded from vendor/leaflet-1.9.4 */
__LEAFLET_CSS__</style>
<style>
  .leaflet-container { background: #f3f1ec; }
  .tile-note { background: rgba(255,255,255,.92); border: 1px solid #ccc; border-radius: 6px; padding: 4px 8px; font-size: 12px; color: #444; max-width: 260px; }
  :root { --covered:#1a7f5a; --uncovered:#d1495b; --pending:#7b3fa0; --main:#1f5fbf; --ink:#1c1c1c; --muted:#5f6368; --line:#d9d9d9; --sim:#b45309; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; font: 14px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--ink); }
  #app { display: grid; grid-template-columns: 360px 1fr; grid-template-rows: auto 1fr auto; height: 100%; }
  #simbar { grid-column: 1 / 3; display: none; background: var(--sim); color: #fff; text-align: center; font-weight: 700; letter-spacing: .08em; padding: 6px 8px; }
  body.dispatch #simbar { display: block; }
  #side { grid-row: 2; overflow-y: auto; border-right: 1px solid var(--line); padding: 12px 14px; background: #fafafa; }
  #map { grid-row: 2; min-height: 300px; }
  #caveat { grid-column: 1 / 3; background: #fff7e0; border-top: 1px solid #e6c766; padding: 6px 12px; font-size: 13px; font-weight: 600; }
  h1 { font-size: 17px; margin: 0 0 2px; } h2 { font-size: 14px; margin: 16px 0 6px; }
  .sub { color: var(--muted); font-size: 12px; margin-bottom: 10px; }
  label { display: block; font-size: 12px; color: var(--muted); margin: 8px 0 2px; }
  select, button { font: inherit; padding: 5px 8px; border: 1px solid #bbb; border-radius: 6px; background: #fff; }
  select { width: 100%; } button { cursor: pointer; } button:disabled { opacity: .5; cursor: default; }
  .tabs { display: flex; gap: 6px; margin: 10px 0 4px; } .tabs button { flex: 1; }
  .tabs button.on { background: var(--ink); color: #fff; border-color: var(--ink); }
  .stat { background: #fff; border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin-top: 8px; }
  .big { font-size: 24px; font-weight: 700; } .muted { color: var(--muted); font-size: 12px; }
  ul.plain { list-style: none; padding: 0; margin: 4px 0 0; } ul.plain li { padding: 3px 0; border-bottom: 1px dotted var(--line); font-size: 13px; }
  ul.plain li a { color: inherit; }
  .legend span.sw { display: inline-block; width: 12px; height: 12px; vertical-align: -1px; margin-right: 6px; }
  .legend div { margin: 3px 0; font-size: 13px; }
  .dot { border-radius: 50%; }
  .site-main { width: 16px; height: 16px; border-radius: 50%; background: var(--main); border: 2px solid #fff; box-shadow: 0 0 0 1px #173f80; }
  .site-main.off { background: #9db4d8; box-shadow: 0 0 0 1px #9db4d8; }
  .access-pt { width: 14px; height: 14px; background: #e08a00; border: 2px solid #fff; box-shadow: 0 0 0 1px #7a4b00; transform: rotate(45deg); }
  .obs { width: 16px; height: 16px; background: #fff; border: 2px solid #5b2a86; border-radius: 3px; color: #5b2a86; font: 700 10px/12px system-ui, sans-serif; text-align: center; }
  .obs.lead { background: #5b2a86; color: #fff; }
  .site-sens { width: 14px; height: 14px; background: #fff; border: 2px dashed #777; }
  .site-field { width: 18px; height: 18px; border-radius: 50%; background: #0b7a3b; border: 2px solid #fff; box-shadow: 0 0 0 1px #064d25; color: #fff; font-size: 12px; line-height: 14px; text-align: center; font-weight: 700; }
  .site-field.off { background: #8fbfa3; }
  .crash-label, .pending-label { background: rgba(255,255,255,.9); border: 1px dashed #444; border-radius: 4px; padding: 1px 5px; font-size: 11px; color: #222; box-shadow: none; }
  .pending-label { border-color: var(--pending); color: var(--pending); font-weight: 600; }
  body:not(.dispatch) .only-dispatch { display: none; } body.dispatch .only-coverage { display: none; }
  .simtag { display: inline-block; background: var(--sim); color: #fff; font-weight: 700; font-size: 11px; padding: 1px 6px; border-radius: 4px; letter-spacing: .06em; }
  table.log { width: 100%; border-collapse: collapse; font-size: 12px; } table.log th, table.log td { border-bottom: 1px solid var(--line); padding: 3px 4px; text-align: left; vertical-align: top; }
  .cand { border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; margin-top: 6px; background: #fff; }
  .cand.active { border-color: var(--sim); box-shadow: 0 0 0 2px #f5d7b0; } .cand.done { opacity: .55; } .cand.ack { border-color: var(--covered); box-shadow: 0 0 0 2px #bfe3d3; }
  .bar { height: 8px; background: #eee; border-radius: 4px; overflow: hidden; margin: 6px 0; } .bar i { display: block; height: 100%; background: var(--sim); width: 0; }
  .row { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
  @media (max-width: 800px) { #app { grid-template-columns: 1fr; grid-template-rows: auto auto 60vh auto; } #side { grid-row: 2; border-right: 0; max-height: 45vh; } #map { grid-row: 3; } #simbar, #caveat { grid-column: 1; } }
</style>
</head>
<body>
<div id="app">
  <div id="simbar">SIMULATION · dispatch demo · no alert is sent, no person or service is contacted</div>
  <div id="side">
    <h1>First-Five Grid</h1>
    <div class="sub" id="subtitle"></div>
    <div class="tabs"><button id="tab-coverage" class="on">Coverage</button><button id="tab-dispatch">Dispatch SIMULATION</button></div>

    <div id="siteset-row"><label for="siteset">Site set</label><select id="siteset"></select></div>
    <label for="scen">Scenario (assumption)</label><select id="scen"></select>
    <label for="thr">Threshold</label><select id="thr"></select>

    <div class="only-coverage">
      <label for="posts">Number of posts</label><select id="posts"></select>
      <div class="stat"><div class="muted">Sample points within the threshold</div><div class="big" id="cov-pct"></div><div class="muted" id="cov-detail"></div></div>
      <div class="stat" id="set-box"></div>
      <h2>Uncovered stretches longer than 2 km</h2>
      <div class="muted">Consecutive uncovered 1 km sample points, for the sites in use. Click to zoom.</div>
      <ul class="plain" id="gaps"></ul>
      <h2>Crash reference pins</h2>
      <div class="muted" id="crash-note"></div>
    </div>

    <div class="only-dispatch">
      <div class="stat"><span class="simtag">SIMULATION</span> Click any sample point on the map to create a simulated incident there.
        <div class="row"><label style="margin:0;align-self:center" for="speed">Demo speed</label>
          <select id="speed" style="width:auto"><option value="1">1× (real 60 s)</option><option value="10" selected>10×</option><option value="60">60×</option></select></div>
      </div>
      <div id="incident"></div>
      <h2><span class="simtag">SIMULATION</span> Event log</h2>
      <div class="row"><button id="dl">Download log as CSV</button><button id="clr">Clear log</button></div>
      <table class="log"><thead><tr><th>#</th><th>Clock time</th><th>Sim s</th><th>Event</th></tr></thead><tbody id="log"></tbody></table>
    </div>

    <h2>Legend</h2>
    <div class="legend">
      <div><span class="sw dot" style="background:var(--covered)"></span>sample point within the threshold</div>
      <div><span class="sw dot" style="background:var(--uncovered)"></span>sample point not within the threshold</div>
      <div><span class="sw" style="background:var(--uncovered);opacity:.35;height:6px"></span>uncovered stretch longer than 2 km</div>
      <div><span class="sw" style="background:var(--pending);opacity:.5;height:6px"></span>Old NH16 Road section: alignment pending field check</div>
      <div><span class="sw dot" style="background:var(--main)"></span>main site (unverified mapped candidate)</div>
      <div><span class="sw" style="border:2px dashed #777;background:#fff"></span>sensitivity_only site (not used in coverage)</div>
      <div><span class="sw dot" style="background:#0b7a3b"></span>field-checked site (census)</div>
      <div><span class="sw dot" style="border:2px dashed #222;background:transparent"></span>crash reference pin: approximate</div>
      <div id="legend-obs" style="display:none"><span class="sw" style="border:2px solid #5b2a86;background:#fff"></span>imagery observation (I interchange, R rejoin, F frontage strip, X crossing without visible ramps, B bridge, G inspection gap, L unverified lead): AI-assisted inspection of satellite imagery, spot-checked by a team member; not a field visit</div>
      <div id="legend-access" style="display:none"><span class="sw" style="background:#e08a00;transform:rotate(45deg) scale(.8)"></span>southern gap: where OSRM routes joined the northbound carriageway</div>
    </div>
    <div class="muted" style="margin-top:10px" id="foot"></div>
  </div>
  <div id="map"></div>
  <div id="caveat"></div>
</div>
<script type="application/json" id="data">__DATA__</script>
<script>/* Leaflet 1.9.4, BSD 2-Clause, embedded from vendor/leaflet-1.9.4 */
__LEAFLET_JS__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const DIRS = Object.keys(D.dirs);
const state = { set: 0, scen: D.scenarios[0].key, T: 10, posts: "all", mode: "coverage" };
const SET = () => D.sets[state.set];
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const scenLabel = () => D.scenarios.find(s => s.key === state.scen).label;
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

$("caveat").textContent = D.caveat;
D.sets.forEach((x, i) => $("siteset").add(new Option(x.label + " (" + x.matrix_sites.length + " main sites)", i)));
if (D.sets.length < 2) $("siteset-row").style.display = "none";
function refreshSetUI() {
  $("subtitle").textContent = "NH-16 modelled stretch, Chilakaluripet to Vijayawada · " + SET().label + " · built " + D.generated;
  $("foot").textContent = "Sites: " + SET().sites_file + " (" + SET().site_note + "). Matrix: " + SET().matrix_file + ". Road data © OpenStreetMap contributors (ODbL); routing by OSRM.";
  const sel = $("posts"); sel.innerHTML = "";
  sel.add(new Option("All " + SET().matrix_sites.length + " main sites", "all"));
  for (let p = 1; p <= 8; p++) if (SET().best[state.scen][String(state.T)][String(p)]) sel.add(new Option(p + (p === 1 ? " post" : " posts") + " (exact-optimal set)", p));
  state.posts = "all"; sel.value = "all";
}
D.scenarios.forEach(s => $("scen").add(new Option(s.label, s.key)));
D.thresholds.forEach(t => $("thr").add(new Option(t + " minutes", t)));
$("thr").value = state.T;
refreshSetUI();

const map = L.map("map", { preferCanvas: false });
// Background tiles are the only thing fetched from the network. If they cannot load, everything else is still drawn
// on the plain background and a small note says so.
const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors (ODbL)" }).addTo(map);
let tileNote = null;
tiles.on("tileerror", () => {
  if (tileNote) return;
  tileNote = L.control({ position: "bottomleft" });
  tileNote.onAdd = () => { const d = L.DomUtil.create("div", "tile-note"); d.textContent = "Background map tiles are not available (offline). Corridor, sites and coverage are shown on a plain background."; return d; };
  tileNote.addTo(map);
});
tiles.on("tileload", () => { if (tileNote) { tileNote.remove(); tileNote = null; } });
const allLatLng = [];
const dirGroup = {}, gapGroup = {}, ptMarkers = {};
const siteGroup = L.layerGroup().addTo(map), crashGroup = L.layerGroup().addTo(map), pendingGroup = L.layerGroup().addTo(map), simGroup = L.layerGroup().addTo(map);

DIRS.forEach(d => {
  const dd = D.dirs[d];
  const line = L.polyline(dd.coords, { color: "#555", weight: 2, opacity: .7 });
  gapGroup[d] = L.layerGroup();
  const pts = L.layerGroup();
  ptMarkers[d] = dd.points.map((p, i) => {
    const mk = L.circleMarker([p.lat, p.lon], { radius: 5, weight: 1, color: "#fff", fillOpacity: 1 });
    mk.on("click", () => onPointClick(d, i));
    mk.addTo(pts);
    allLatLng.push([p.lat, p.lon]);
    return mk;
  });
  dirGroup[d] = L.layerGroup([line, gapGroup[d], pts]).addTo(map);
  dd.pending.forEach(seg => {
    L.polyline(seg.coords, { color: css("--pending"), weight: 11, opacity: .35, dashArray: "2 10", lineCap: "butt" })
      .bindTooltip("Old NH16 Road section (" + d + "): alignment pending field check", { sticky: true }).addTo(pendingGroup);
  });
});
(function pendingLabel() {
  const seg = DIRS.map(d => D.dirs[d].pending).flat().sort((a, b) => b.coords.length - a.coords.length)[0];
  if (!seg) return;
  const mid = seg.coords[Math.floor(seg.coords.length / 2)];
  L.marker(mid, { icon: L.divIcon({ className: "", html: "", iconSize: [0, 0] }), interactive: false })
    .bindTooltip("alignment pending field check", { permanent: true, direction: "right", offset: [10, 0], className: "pending-label" }).addTo(pendingGroup);
})();

D.crashes.forEach(c => {
  const excluded = String(c.route_use).startsWith("excluded");
  const text = c.id + " approximate" + (excluded ? " (excluded from main sample)" : "");
  if (c.uncertainty_km !== "" && +c.uncertainty_km > 0)
    L.circle([c.lat, c.lon], { radius: +c.uncertainty_km * 1000, color: "#222", weight: 1, dashArray: "4 6", fill: false, opacity: .6, interactive: false }).addTo(crashGroup);
  L.circleMarker([c.lat, c.lon], { radius: 9, color: "#222", weight: 2, dashArray: "3 3", fill: true, fillColor: "#fff", fillOpacity: 0.01 })
    .bindTooltip(text, { permanent: true, direction: "top", offset: [0, -8], className: "crash-label" })
    .bindPopup("<b>" + esc(c.id) + ": approximate reference pin, not a crash location</b><br>Reported: " + esc(c.reported) + "<br>Pin basis: " + esc(c.basis) +
               "<br>Use: " + esc(c.route_use) + (c.uncertainty_km !== "" ? "<br>Stated uncertainty: about " + esc(c.uncertainty_km) + " km (dashed circle)" : ""))
    .addTo(crashGroup);
});
$("crash-note").textContent = "Hollow dashed markers are approximate reference pins from news reports, not crash locations (" +
  (D.crashes.map(c => c.id).join(", ") || "none") + "). Not shown because no pin has been entered: " + (D.pending_crashes.map(c => c.id).join(", ") || "none") + ".";

const obsGroup = L.layerGroup();
const OBS_LETTER = { interchange: "I", old_nh16_rejoin: "R", unpaved_frontage_strip: "F", grade_separated_crossing_no_visible_ramps: "X", stream_or_canal_bridge: "B", inspection_gap: "G", unverified_lead: "L" };
(D.observations || []).forEach(o => {
  L.marker([o.lat, o.lon], { icon: L.divIcon({ className: "", html: '<div class="obs' + (o.type === "unverified_lead" ? " lead" : "") + '">' + (OBS_LETTER[o.type] || "?") + "</div>", iconSize: [16, 16], iconAnchor: [8, 8] }), zIndexOffset: 300 })
    .bindTooltip(o.type.replace(/_/g, " "), { direction: "top", offset: [0, -8] })
    .bindPopup("<b>Imagery observation: " + esc(o.type.replace(/_/g, " ")) + "</b><br>" + esc(o.desc) + "<br>About " + esc(o.lat) + ", " + esc(o.lon) + " · confidence: " + esc(o.conf) + " · imagery date: " + esc(o.imagery) +
               "<br><i>AI-assisted inspection of satellite imagery, spot-checked by a team member. Not a field visit; no screenshots saved.</i><br><span class='muted'>" + esc(o.lim) + "</span>", { maxWidth: 360 })
    .addTo(obsGroup);
});
if ((D.observations || []).length) { obsGroup.addTo(map); $("legend-obs").style.display = ""; }
const accessGroup = L.layerGroup();
(D.access_points || []).forEach(a => {
  L.marker([a.lat, a.lon], { icon: L.divIcon({ className: "", html: '<div class="access-pt"></div>', iconSize: [14, 14], iconAnchor: [7, 7] }), zIndexOffset: 800 })
    .bindTooltip(a.id + ": northbound access, km " + a.km, { direction: "left", offset: [-8, 0] })
    .bindPopup("<b>" + esc(a.id) + ": where OSRM routes joined the northbound carriageway</b><br>" + esc(a.lat) + ", " + esc(a.lon) + " · km " + esc(a.km) + " along the modelled stretch (" + esc(a.where) + ")" +
               "<br>OSRM manoeuvre: " + esc(a.manoeuvre) + " onto " + esc(a.road) + "<br>Used by " + esc(a.n) + " of the 16 test routes: " + esc(a.used_by) +
               "<br><i>From OSRM routes for unverified desk candidates. Not a field observation, and not a list of every crossing.</i>")
    .addTo(accessGroup);
});
if ((D.access_points || []).length) { accessGroup.addTo(map); $("legend-access").style.display = ""; }
L.control.layers(null, Object.assign({}, ...DIRS.map(d => ({ [d[0].toUpperCase() + d.slice(1) + " carriageway"]: dirGroup[d] })), {
  "Candidate sites": siteGroup, "Old NH16 Road section (pending)": pendingGroup, "Crash reference pins (approximate)": crashGroup },
  (D.access_points || []).length ? { "Southern-gap access points (OSRM routes)": accessGroup } : {},
  (D.observations || []).length ? { "Imagery observations (desk evidence)": obsGroup } : {}), { collapsed: window.innerWidth < 900 }).addTo(map);
map.fitBounds(L.latLngBounds(allLatLng).pad(0.05));

// ---------- coverage ----------
const siteIdx = id => SET().matrix_sites.indexOf(id);
function activeSites() {
  if (state.posts === "all") return SET().matrix_sites.slice();
  return SET().best[state.scen][String(state.T)][String(state.posts)].sites.slice();
}
function minTime(d, i, ids) {
  let best = Infinity, who = null;
  ids.forEach(id => { const t = SET().times[state.scen][d][siteIdx(id)][i]; if (t !== "" && t < best) { best = t; who = id; } });
  return { t: best, site: who };
}
function coverage(ids) {
  const out = { n: 0, cov: 0, n16: 0, cov16: 0, per: {}, flags: {} };
  DIRS.forEach(d => {
    out.flags[d] = D.dirs[d].points.map((p, i) => minTime(d, i, ids).t <= state.T);
    const c = out.flags[d].filter(Boolean).length;
    out.per[d] = { n: out.flags[d].length, cov: c };
    out.n += out.flags[d].length; out.cov += c;
    D.dirs[d].points.forEach((p, i) => { if (p.nh16) { out.n16++; if (out.flags[d][i]) out.cov16++; } });
  });
  return out;
}
function runs(flags) {
  const r = []; let s = null;
  for (let k = 0; k <= flags.length; k++) {
    if (k < flags.length && !flags[k]) { if (s === null) s = k; continue; }
    if (s !== null) { r.push([s, k - 1]); s = null; }
  }
  return r;
}
const pctTxt = (a, b) => b ? (100 * a / b).toFixed(1) + "%" : "n/a";

function siteIcon(s, on) {
  if (s.field) return L.divIcon({ className: "", html: '<div class="site-field' + (on ? "" : " off") + '">✓</div>', iconSize: [18, 18], iconAnchor: [9, 9] });
  if (s.use !== "main") return L.divIcon({ className: "", html: '<div class="site-sens"></div>', iconSize: [14, 14], iconAnchor: [7, 7] });
  return L.divIcon({ className: "", html: '<div class="site-main' + (on ? "" : " off") + '"></div>', iconSize: [16, 16], iconAnchor: [8, 8] });
}
function renderSites(ids) {
  siteGroup.clearLayers();
  SET().sites.forEach(s => {
    const on = ids.indexOf(s.id) >= 0;
    const role = s.use !== "main" ? "sensitivity_only: not used in coverage" : (!s.in_matrix ? "main, but not in the saved matrix (needs a new OSRM table)" : (on ? "main: in use for this view" : "main: not in the selected set"));
    L.marker([s.lat, s.lon], { icon: siteIcon(s, on), zIndexOffset: on ? 500 : 0 })
      .bindTooltip(s.id + (on ? "" : " (not in use)"), { direction: "top", offset: [0, -8] })
      .bindPopup("<b>" + esc(s.id) + " · " + esc(s.name) + "</b><br>Status: " + esc(s.status) + (s.provenance ? "<br>Source: " + esc(s.provenance) : "") + "<br>" + esc(role) + (s.use_reason ? " (" + esc(s.use_reason) + ")" : "") + (s.visual ? "<br>Imagery (unknown date): " + esc(s.visual) + " · " + esc(s.visual_conf) : "") + (s.type ? "<br>Type: " + esc(s.type) : "") + (s.note ? "<br>Note: " + esc(s.note) : ""))
      .addTo(siteGroup);
  });
}
function render() {
  const ids = activeSites(), c = coverage(ids);
  DIRS.forEach(d => {
    D.dirs[d].points.forEach((p, i) => ptMarkers[d][i].setStyle({ fillColor: c.flags[d][i] ? css("--covered") : css("--uncovered"), color: p.nh16 ? "#fff" : css("--pending"), weight: p.nh16 ? 1 : 2 }));
    gapGroup[d].clearLayers();
  });
  $("cov-pct").textContent = pctTxt(c.cov, c.n);
  $("cov-detail").innerHTML = esc(c.cov + " of " + c.n + " points · NH16-ref points only: " + pctTxt(c.cov16, c.n16) + " (" + c.cov16 + " of " + c.n16 + ")") + "<br>" +
    DIRS.map(d => esc(d + ": " + pctTxt(c.per[d].cov, c.per[d].n))).join(" · ") + "<br>" + esc(scenLabel() + ", within " + state.T + " min. Assumption, not a measurement.");
  const box = $("set-box");
  if (state.posts === "all") {
    box.innerHTML = "<div class='muted'>Sites in use</div>All " + ids.length + " main sites: " + esc(ids.join(", ")) + "<div class='muted'>" + esc(SET().site_note) + "</div>";
  } else {
    const b = SET().best[state.scen][String(state.T)][String(state.posts)];
    box.innerHTML = "<div class='muted'>Exact-optimal set for " + esc(state.posts) + (state.posts == 1 ? " post" : " posts") + " (exact optimum)</div><b>" + esc(b.sites.join(", ")) +
      "</b><div>Coverage: " + esc(b.pct.toFixed(2)) + "% of all sample points</div><div class='muted'>" + esc(b.tied === "" ? "ties not counted (branch and bound)" : b.tied + " combination(s) tie for best") + " · greedy " + esc(b.greedy_pct) + "%" +
      (b.even_pct !== "" ? " · evenly spaced " + esc(b.even_pct) + "%" : "") + " · " + esc(b.comparison) + "<br>" + esc(SET().site_note) + "</div>";
  }
  const list = $("gaps"); list.innerHTML = ""; let nG = 0;
  DIRS.forEach(d => runs(c.flags[d]).forEach(([a, b]) => {
    const n = b - a + 1; if (n * 1 <= 2) return;
    const P = D.dirs[d].points, seg = [[P[a].lat, P[a].lon]].concat(D.dirs[d].coords.slice(P[a].vi + 1, P[b].vi + 1), [[P[b].lat, P[b].lon]]);
    const pl = L.polyline(seg, { color: css("--uncovered"), weight: 14, opacity: .35, lineCap: "round" })
      .bindTooltip("Uncovered: " + d + " km " + P[a].km + "–" + P[b].km + " (about " + n + " km)", { sticky: true }).addTo(gapGroup[d]);
    const li = document.createElement("li"), lk = document.createElement("a"); lk.href = "#";
    lk.textContent = d + " km " + P[a].km + "–" + P[b].km + " · about " + n + " km · " + P[a].lat.toFixed(5) + ", " + P[a].lon.toFixed(5) + " to " + P[b].lat.toFixed(5) + ", " + P[b].lon.toFixed(5);
    lk.onclick = e => { e.preventDefault(); map.fitBounds(pl.getBounds().pad(0.3)); };
    li.appendChild(lk); list.appendChild(li); nG++;
  }));
  if (!nG) list.innerHTML = "<li>none</li>";
  renderSites(ids);
}

// ---------- dispatch SIMULATION ----------
const sim = { log: [], incident: null, timer: null, seq: 0 };
function logEvent(event, detail) {
  const e = { n: sim.log.length + 1, clock: new Date().toISOString(), sim_s: sim.incident ? Math.round(sim.incident.elapsed * 10) / 10 : 0,
              incident: sim.incident ? sim.incident.id : "", event: event, detail: detail || "" };
  sim.log.push(e);
  const tr = document.createElement("tr");
  [e.n, e.clock.slice(11, 19), e.sim_s, "SIMULATION · " + e.event + (e.detail ? " · " + e.detail : "")].forEach(v => { const td = document.createElement("td"); td.textContent = v; tr.appendChild(td); });
  $("log").prepend(tr);
}
function nearestThree(d, i) {
  return SET().matrix_sites.map(id => ({ id: id, t: SET().times[state.scen][d][siteIdx(id)][i] })).filter(x => x.t !== "").sort((a, b) => a.t - b.t).slice(0, 3);
}
function stopTimer() { if (sim.timer) { clearInterval(sim.timer); sim.timer = null; } }
function startIncident(d, i) {
  stopTimer(); simGroup.clearLayers();
  const p = D.dirs[d].points[i];
  sim.incident = { id: "SIM-" + (++sim.seq), d: d, i: i, p: p, cands: nearestThree(d, i).map(c => Object.assign(c, { state: "queued" })), cur: -1, elapsed: 0, waited: 0, closed: false, scen: scenLabel() };
  L.circleMarker([p.lat, p.lon], { radius: 12, color: css("--sim"), weight: 3, fill: false }).bindTooltip("SIMULATION incident " + sim.incident.id, { permanent: true, direction: "top", className: "crash-label" }).addTo(simGroup);
  logEvent("simulated incident created", sim.incident.id + " at sample point " + d + " km " + p.km + " (" + p.lat.toFixed(5) + ", " + p.lon.toFixed(5) + "); scenario: " + sim.incident.scen);
  logEvent("official emergency number contacted in parallel", "display only; nothing is called");
  logEvent("three nearest main sites listed", sim.incident.cands.map(c => c.id + " " + c.t.toFixed(1) + " min (assumed)").join("; "));
  alertNext();
  sim.timer = setInterval(tick, 200);
}
function alertNext() {
  const inc = sim.incident; inc.cur++; inc.waited = 0;
  if (inc.cur >= inc.cands.length) { inc.closed = true; stopTimer(); logEvent("no acknowledgement from any of the three nearest sites", "simulated outcome; incident closed"); renderIncident(); return; }
  const c = inc.cands[inc.cur]; c.state = "alerted";
  const s = SET().sites.find(x => x.id === c.id);
  simGroup.eachLayer(l => { if (l._simLine) simGroup.removeLayer(l); });
  const ln = L.polyline([[inc.p.lat, inc.p.lon], [s.lat, s.lon]], { color: css("--sim"), weight: 2, dashArray: "6 6" }); ln._simLine = true; ln.addTo(simGroup);
  logEvent("simulated alert shown for " + c.id, "acknowledgement window " + D.ack_window_s + " s; modelled time " + c.t.toFixed(1) + " min (assumed); no message sent");
  renderIncident();
}
function tick() {
  const inc = sim.incident; if (!inc || inc.closed) return;
  const dt = 0.2 * (+$("speed").value);
  inc.elapsed += dt; inc.waited += dt;
  if (inc.waited >= D.ack_window_s) {
    const c = inc.cands[inc.cur]; c.state = "timed out";
    logEvent("no acknowledgement from " + c.id + " within " + D.ack_window_s + " s", "simulated timeout; reassigning");
    alertNext();
  } else {
    const bar = document.querySelector("#incident .bar i"); if (bar) bar.style.width = (100 * inc.waited / D.ack_window_s) + "%";
    const left = document.querySelector("#incident .left"); if (left) left.textContent = Math.max(0, Math.ceil(D.ack_window_s - inc.waited)) + " s left (simulated)";
  }
}
function ack() {
  const inc = sim.incident; if (!inc || inc.closed) return;
  const c = inc.cands[inc.cur]; c.state = "acknowledged"; inc.closed = true; stopTimer();
  logEvent("simulated acknowledgement from " + c.id, "after " + inc.waited.toFixed(1) + " simulated s; modelled time to point " + c.t.toFixed(1) + " min (assumed, not a response time)");
  renderIncident();
}
function noResponse() {
  const inc = sim.incident; if (!inc || inc.closed) return;
  const c = inc.cands[inc.cur]; c.state = "marked no response";
  logEvent(c.id + " marked no response", "marked by the demo operator; reassigning");
  alertNext();
}
function renderIncident() {
  const inc = sim.incident, box = $("incident");
  if (!inc) { box.innerHTML = ""; return; }
  let h = "<div class='stat'><span class='simtag'>SIMULATION</span> <b>" + esc(inc.id) + "</b> at " + esc(inc.d) + " km " + esc(inc.p.km) +
    "<div class='muted'>Official emergency number contacted in parallel: display only, nothing is called.</div>" +
    "<div class='muted'>Three nearest main sites by " + esc(inc.scen) + ". Times are assumptions.</div>";
  inc.cands.forEach((c, k) => {
    const s = SET().sites.find(x => x.id === c.id), act = k === inc.cur && !inc.closed;
    h += "<div class='cand" + (act ? " active" : "") + (c.state === "acknowledged" ? " ack" : "") + ((c.state === "timed out" || c.state === "marked no response") ? " done" : "") + "'><b>" + (k + 1) + ". " + esc(c.id) + "</b> · " +
      esc(c.t.toFixed(1)) + " min (assumed) · <i>" + esc(c.state) + "</i><div class='muted'>" + esc(s.name) + " · " + esc(s.status) + "</div>";
    if (act) h += "<div class='bar'><i></i></div><div class='muted left'></div><div class='row'><button id='b-ack'>Acknowledge (simulated)</button><button id='b-no'>Mark no response</button></div>";
    h += "</div>";
  });
  if (inc.closed) h += "<div class='muted' style='margin-top:6px'><span class='simtag'>SIMULATION</span> Incident closed. Click another sample point to start a new one.</div>";
  box.innerHTML = h + "</div>";
  if ($("b-ack")) { $("b-ack").onclick = ack; $("b-no").onclick = noResponse; }
}
function csvCell(v) { v = String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
$("dl").onclick = () => {
  const rows = [["record_type", "n", "clock_time_iso", "simulated_seconds", "incident", "event", "detail"]]
    .concat(sim.log.map(e => ["SIMULATION", e.n, e.clock, e.sim_s, e.incident, e.event, e.detail]));
  const blob = new Blob([rows.map(r => r.map(csvCell).join(",")).join("\n") + "\n"], { type: "text/csv" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "SIMULATION_dispatch_log.csv"; document.body.appendChild(a); a.click(); a.remove();
};
$("clr").onclick = () => { sim.log = []; $("log").innerHTML = ""; };

function onPointClick(d, i) {
  const p = D.dirs[d].points[i];
  if (state.mode === "dispatch") { startIncident(d, i); return; }
  const m = minTime(d, i, activeSites());
  ptMarkers[d][i].bindPopup("<b>" + esc(d) + " km " + esc(p.km) + "</b><br>" + esc(p.status) + "<br>Nearest site in use: " + esc(m.site || "none") +
    (m.site ? " · " + esc(m.t.toFixed(1)) + " min (assumed)" : "") + "<br>" + (m.t <= state.T ? "within " : "not within ") + esc(state.T) + " min").openPopup();
}
function setMode(mode) {
  state.mode = mode; document.body.classList.toggle("dispatch", mode === "dispatch");
  $("tab-coverage").classList.toggle("on", mode === "coverage"); $("tab-dispatch").classList.toggle("on", mode === "dispatch");
  if (mode === "coverage") { stopTimer(); if (sim.incident && !sim.incident.closed) { sim.incident.closed = true; logEvent("simulation stopped", "left dispatch mode"); } simGroup.clearLayers(); sim.incident = null; renderIncident(); }
  else { state.posts = "all"; $("posts").value = "all"; }
  map.closePopup(); render(); setTimeout(() => map.invalidateSize(), 50);
}
$("tab-coverage").onclick = () => setMode("coverage"); $("tab-dispatch").onclick = () => setMode("dispatch");
$("siteset").onchange = e => {
  state.set = +e.target.value;
  stopTimer(); if (sim.incident && !sim.incident.closed) { sim.incident.closed = true; logEvent("simulation stopped", "site set changed"); }
  simGroup.clearLayers(); sim.incident = null; renderIncident(); map.closePopup();
  refreshSetUI(); render();
};
$("scen").onchange = e => { state.scen = e.target.value; render(); };
$("thr").onchange = e => { state.T = +e.target.value; render(); };
$("posts").onchange = e => { state.posts = e.target.value === "all" ? "all" : +e.target.value; render(); };

// Self-check: recompute every exact-optimal coverage in the page and compare with the table values embedded from Python.
window.selfCheck = () => {
  const keep = Object.assign({}, state), bad = []; let n = 0;
  D.sets.forEach((x, k) => D.scenarios.forEach(s => D.thresholds.forEach(T => Object.keys(x.best[s.key][String(T)]).forEach(p => {
    state.set = k; state.scen = s.key; state.T = T; state.posts = +p; const c = coverage(activeSites()); n++;
    const js = Math.round(10000 * c.cov / c.n) / 100, py = x.best[s.key][String(T)][p].pct;
    if (Math.abs(js - py) > 0.005) bad.push([x.label, s.key, T, p, js, py]);
  }))));
  Object.assign(state, keep); return { checked: n, mismatches: bad };
};
render();
</script>
</body>
</html>
"""


def leaflet_assets() -> tuple[str, str]:
    """Leaflet JS and CSS from vendor/, with the CSS images inlined as data URIs so the page needs no CDN."""
    if not (VENDOR_LEAFLET / "leaflet.js").exists():
        raise FileNotFoundError(f"Leaflet is missing from {VENDOR_LEAFLET}. See vendor/leaflet-1.9.4/SOURCE.txt for where it came from.")
    js = (VENDOR_LEAFLET / "leaflet.js").read_text(encoding="utf-8")
    js = re.sub(r"\n?//# sourceMappingURL=\S+\s*$", "\n", js).replace("</script", "<\\/script")
    css = (VENDOR_LEAFLET / "leaflet.css").read_text(encoding="utf-8")

    def inline(m: re.Match) -> str:
        data = base64.b64encode((VENDOR_LEAFLET / "images" / m.group(1)).read_bytes()).decode("ascii")
        return f"url(data:image/png;base64,{data})"
    return js, re.sub(r"url\(images/([A-Za-z0-9_.-]+\.png)\)", inline, css)


SET_KEYS = ("label", "site_note", "sites_file", "matrix_file", "matrix_sites", "sites", "times", "best")


def write_map(data_dir: Path, rdir: Path, sites_path: Path, matrix_path: Path, out_path: Path, label: str,
              extra_sets: list[tuple[str, Path, Path]] | None = None, access_points_path: Path | None = None,
              evidence_dir: Path | None = None) -> Path:
    """extra_sets: further (label, sites file, matrix file) site sets the page can switch to. The corridor, sample
    points and crash pins are shared; each set has its own sites, travel times and exact-optimal post sets."""
    data = build_data(data_dir, rdir, sites_path, matrix_path, label)
    sets = [{k: data.pop(k) for k in SET_KEYS}]
    for lab, sp, mp in extra_sets or []:
        other = build_data(data_dir, rdir, sp, mp, lab)
        if [x["key"] for x in other["scenarios"]] != [x["key"] for x in data["scenarios"]]:
            raise ValueError(f"Site set {lab!r} has different scenario columns from the first set; rebuild its matrix.")
        sets.append({k: other[k] for k in SET_KEYS})
    data["sets"] = sets
    # Optional layer: points where OSRM routes joined the northbound carriageway near the southern gap (southern_gap.py).
    data["access_points"] = []
    if access_points_path and Path(access_points_path).exists():
        for r in pd.read_csv(access_points_path, keep_default_na=False).itertuples():
            data["access_points"].append({"id": r.access_id, "lat": float(r.latitude), "lon": float(r.longitude), "km": float(r.km_along_modelled_stretch),
                                          "where": r.where, "n": int(r.routes_using_it), "used_by": r.used_by, "manoeuvre": r.osrm_manoeuvre,
                                          "road": r.road_joined_from_or_onto})
    # Optional layer: observations from the satellite-imagery inspection (evidence/). Desk evidence, not a field visit.
    data["observations"] = []
    ev = Path(evidence_dir) if evidence_dir else data_dir / "evidence"
    if (ev / "visual_observations.csv").exists():
        for r in pd.read_csv(ev / "visual_observations.csv", keep_default_na=False).itertuples():
            if r.latitude != "" and r.longitude != "":
                data["observations"].append({"type": r.feature_type, "lat": float(r.latitude), "lon": float(r.longitude), "desc": r.description,
                                             "conf": r.confidence, "imagery": r.imagery_date, "lim": r.limitations})
    if (ev / "unverified_leads.csv").exists():
        for r in pd.read_csv(ev / "unverified_leads.csv", keep_default_na=False).itertuples():
            data["observations"].append({"type": "unverified_lead", "lat": float(r.latitude), "lon": float(r.longitude),
                                         "desc": f"{r.lead_name}: {r.description}. {r.status}", "conf": r.confidence, "imagery": r.imagery_date, "lim": r.limitations})
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    js, css = leaflet_assets()
    # Fill the template in one pass so text inside the library or the data can never be mistaken for a placeholder.
    parts = {"__LEAFLET_CSS__": css, "__LEAFLET_JS__": js, "__DATA__": payload}
    html = re.sub("|".join(parts), lambda m: parts[m.group(0)], HTML)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=str(here))
    ap.add_argument("--routing-dir", default=str(here / "routing_output"))
    ap.add_argument("--sites", default=None, help="Site list CSV (default candidate_sites.csv). Sites marked field_checked = yes are styled as field-checked.")
    ap.add_argument("--matrix", default=None, help="Saved corridor matrix for that site list")
    ap.add_argument("--label", default="desk baseline, 13 Dec 2026, unverified candidate sites")
    ap.add_argument("--out", default=str(here / "outputs" / "map.html"))
    ap.add_argument("--compare-sites", nargs="+", default=None, help="Further site lists the page can switch to (for example candidate_sites_merged.csv)")
    ap.add_argument("--compare-matrix", nargs="+", default=None, help="Saved corridor matrix for each further site list, in the same order")
    ap.add_argument("--compare-label", nargs="+", default=None, help="Label for each further site list, in the same order (default: the file name)")
    ap.add_argument("--access-points", default=str(here / "outputs" / "southern_gap" / "access_points.csv"),
                    help="Southern-gap access points from southern_gap.py; shown as a separate layer if the file exists")
    args = ap.parse_args()
    if len(args.compare_sites or []) != len(args.compare_matrix or []):
        ap.error("--compare-sites and --compare-matrix need the same number of files")
    labels = args.compare_label or [Path(x).stem.replace("_", " ") + ", unverified desk candidates" for x in args.compare_sites or []]
    if len(labels) != len(args.compare_sites or []):
        ap.error("--compare-label needs one label per --compare-sites file")
    data_dir, rdir = Path(args.data_dir), Path(args.routing_dir)
    out = write_map(data_dir, rdir, Path(args.sites) if args.sites else data_dir / "candidate_sites.csv",
                    Path(args.matrix) if args.matrix else rdir / "corridor_travel_time_matrix_osrm.csv", Path(args.out), args.label,
                    [(lab, Path(sp), Path(mp)) for lab, sp, mp in zip(labels, args.compare_sites or [], args.compare_matrix or [])] or None,
                    Path(args.access_points))
    print(f"Wrote {out} ({out.stat().st_size / 1024:.0f} kB). Open it in a browser (only the background tiles need a connection); the dispatch mode is a SIMULATION and sends nothing.")


if __name__ == "__main__":
    main()
