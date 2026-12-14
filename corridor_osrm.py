#!/usr/bin/env python3
"""First-Five Grid: corridor geometry and corridor travel-time matrix from the public OSRM server.

Used because Overpass was unavailable. Two commands:

  build   Geocode the southern and northern route ends (Nominatim), request one OSRM route in each
          direction with full geometry and steps, audit the step refs/names, clip each route between the
          points nearest candidate pins S17 and S30, and sample a point every 1 km.
  matrix  OSRM table from every main candidate site to every sample point (under 100 coordinates per
          request, 1 s pause between requests).

The clipped line is a MODELLED STRETCH taken from OSRM's OpenStreetMap-based route. It is not official
NHAI chainage. No request is retried: any failure or server rejection stops the run.
Candidate sites are unverified mapped candidates, not verified responder posts.
"""
from __future__ import annotations
import argparse
import json
import math
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import run_osm_routing as R

LABEL = ("MODELLED STRETCH: OSRM route geometry clipped between the points nearest candidate pins S17 and S30. "
         "NOT official NHAI chainage.")
SOUTH_END_QUERY = "Ongole, Andhra Pradesh"
# Northern end: use the primary query only if Nominatim returns a bridge or road feature for it. Otherwise use the
# fallback place with the S30 candidate pin as an intermediate waypoint. No coordinate is typed in by hand.
NORTH_END_PRIMARY_QUERY = "Kanaka Durga Varadhi, Vijayawada"
NORTH_END_FALLBACK_QUERY = "Benz Circle, Vijayawada"
CLIP_SOUTH_SITE, CLIP_NORTH_SITE = "S17", "S30"
# Steps with no NH16 ref whose name matches this are ACCEPTED as part of the modelled stretch (team decision,
# 13 Dec 2026): the northern ~10 km lacks an NH16 ref in OpenStreetMap and was accepted on the basis of the road
# name, site positions and the tender's chainage range, pending field confirmation.
ACCEPTED_UNREF_NAME_RE = re.compile(r"Old NH16 Road", re.IGNORECASE)
ACCEPTED_FLAG = "named Old NH16 Road, no NH16 ref tag; alignment to be confirmed in the field on 14 Dec"
ACCEPTANCE_STATEMENT = ("The northern ~10 km of the modelled stretch lacks an NH16 ref in OpenStreetMap. It was accepted on the basis of "
                        "the road name, site positions and the tender's chainage range, pending field confirmation.")
NH16_CHECK_FROM_SITE = "S01"  # the Chinakakani candidate pin: the route must stay on NH16-ref steps from here to the S30 clip point
SAMPLE_SPACING_KM = 1.0
SAMPLE_SNAP_FLAG_M = 20.0
MAX_COORDS_PER_REQUEST = 99  # keep every table request under 100 coordinates
PAUSE_S = 1.0
SITE_STATUS = "unverified mapped candidate; not a verified responder post"


def get_json(s: Any, url: str, outdir: Path, service: str, label: str, params: dict[str, Any] | None = None) -> Any:
    """One request, no retry. Saves the raw response, stops on a rejection or any HTTP error."""
    resp = s.get(url, params=params, timeout=120)
    R.save_raw_response(outdir, service, label, resp)
    R.stop_if_rejected(resp, service)
    resp.raise_for_status()
    return resp.json()


def haversine_m(lat1: Any, lon1: Any, lat2: Any, lon2: Any) -> Any:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(np.asarray(lon2) - np.asarray(lon1)) / 2) ** 2
    return 2 * 6371000.0 * np.arcsin(np.sqrt(a))


class Line:
    """Polyline (lat, lon) with cumulative distance and one step index per segment."""

    def __init__(self, lat: np.ndarray, lon: np.ndarray, seg_step: np.ndarray):
        self.lat, self.lon, self.seg_step = np.asarray(lat, float), np.asarray(lon, float), np.asarray(seg_step, int)
        seg = haversine_m(self.lat[:-1], self.lon[:-1], self.lat[1:], self.lon[1:])
        self.cum = np.concatenate([[0.0], np.cumsum(seg)])

    @property
    def length_m(self) -> float:
        return float(self.cum[-1])

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        """Nearest point on the line: (distance along the line in m, offset from the line in m)."""
        lat0, lon0 = float(self.lat.mean()), float(self.lon.mean())
        k = math.cos(math.radians(lat0)) * 6371000.0
        x, y = np.radians(self.lon - lon0) * k, np.radians(self.lat - lat0) * 6371000.0
        px, py = math.radians(lon - lon0) * k, math.radians(lat - lat0) * 6371000.0
        ax, ay, dx, dy = x[:-1], y[:-1], x[1:] - x[:-1], y[1:] - y[:-1]
        den = dx * dx + dy * dy
        t = np.clip(((px - ax) * dx + (py - ay) * dy) / np.where(den == 0, 1.0, den), 0.0, 1.0)
        d = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
        i = int(np.argmin(d))
        return float(self.cum[i] + t[i] * (self.cum[i + 1] - self.cum[i])), float(d[i])

    def point_at(self, s: float) -> tuple[float, float]:
        s = min(max(s, 0.0), self.length_m)
        i = int(min(np.searchsorted(self.cum, s, side="right") - 1, len(self.cum) - 2))
        span = self.cum[i + 1] - self.cum[i]
        t = 0.0 if span == 0 else (s - self.cum[i]) / span
        return float(self.lat[i] + t * (self.lat[i + 1] - self.lat[i])), float(self.lon[i] + t * (self.lon[i + 1] - self.lon[i]))

    def clip(self, s0: float, s1: float) -> "Line":
        i0 = int(min(np.searchsorted(self.cum, s0, side="right") - 1, len(self.cum) - 2))
        i1 = int(min(np.searchsorted(self.cum, s1, side="left"), len(self.cum) - 1))
        a, b = self.point_at(s0), self.point_at(s1)
        lat = np.concatenate([[a[0]], self.lat[i0 + 1:i1], [b[0]]])
        lon = np.concatenate([[a[1]], self.lon[i0 + 1:i1], [b[1]]])
        return Line(lat, lon, self.seg_step[i0:i1])


def route_to_line(route: dict[str, Any]) -> tuple[Line, list[dict[str, Any]]]:
    """Concatenate step geometries so every segment knows which step (ref/name) it belongs to."""
    lat, lon, seg_step, steps = [], [], [], []
    for leg in route.get("legs", []):
        for st in leg.get("steps", []):
            k = len(steps)
            steps.append(st)
            for c in st.get("geometry", {}).get("coordinates", []):
                if lat and lat[-1] == c[1] and lon[-1] == c[0]:
                    continue
                if lat:
                    seg_step.append(k)
                lat.append(c[1]); lon.append(c[0])
    return Line(np.array(lat), np.array(lon), np.array(seg_step)), steps


def tag_samples(samples: pd.DataFrame, steps: pd.DataFrame) -> pd.DataFrame:
    """Attach to every sample point the OSRM step (ref/name) it lies on, so off-NH16 points stay visible."""
    out = samples.copy()
    refs, names, flags, acc = [], [], [], []
    for r in out.itertuples():
        st = steps[steps.direction.eq(r.direction)]
        hit = st[(st.start_along_modelled_stretch_km <= r.distance_along_modelled_stretch_km + 1e-9)
                 & (st.end_along_modelled_stretch_km >= r.distance_along_modelled_stretch_km - 1e-9)]
        h = hit.iloc[-1] if len(hit) else None
        refs.append("" if h is None or pd.isna(h.step_ref) else str(h.step_ref))
        names.append("" if h is None or pd.isna(h.step_name) else str(h.step_name))
        flags.append(bool(h.ref_has_NH16_token) if h is not None else False)
        acc.append(bool(h.accepted_by_name_no_NH16_ref) if h is not None and "accepted_by_name_no_NH16_ref" in steps.columns else False)
    out["osrm_step_ref"], out["osrm_step_name"], out["on_NH16_ref_step"] = refs, names, flags
    out["alignment_status"] = ["NH16 ref" if f else ("accepted by road name; no NH16 ref" if a else "other road") for f, a in zip(flags, acc)]
    out["warning"] = ["" if f else (ACCEPTED_FLAG if a else "NOT on an NH16-ref step: this part of the modelled stretch follows another road")
                      for f, a in zip(flags, acc)]
    return out


class RouteLeavesNH16(RuntimeError):
    pass


def geocode(s: Any, out: Path, label: str, query: str, limit: int) -> list[dict[str, Any]]:
    res = get_json(s, "https://nominatim.openstreetmap.org/search", out, "nominatim", label,
                   params={"q": query, "format": "jsonv2", "limit": limit, "countrycodes": "in"})
    time.sleep(1.1)
    return res if isinstance(res, list) else []


def is_bridge_or_road(item: dict[str, Any]) -> bool:
    return str(item.get("category", "")) in ("highway", "bridge") or str(item.get("type", "")) == "bridge"


def build(data_dir: Path, out: Path, osrm_base: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    sites = pd.read_csv(data_dir / "candidate_sites.csv")
    sites["site_id"] = sites.site_id.astype(str)
    site = {r.site_id: (float(r.latitude), float(r.longitude)) for r in sites.itertuples()}
    for sid in (CLIP_SOUTH_SITE, CLIP_NORTH_SITE, NH16_CHECK_FROM_SITE):
        if sid not in site:
            raise ValueError(f"candidate_sites.csv has no {sid}; it is needed to clip or check the corridor")
    # Read-only reference pin used only to check bypass versus old town road. Nothing here is modified.
    demand = pd.read_csv(data_dir / "crash_demand_main.csv")
    d06 = demand[demand.incident_id.astype(str).eq("D06")]
    town_pin = (float(d06.latitude.iloc[0]), float(d06.longitude.iloc[0])) if len(d06) and R.valid_coord(d06.latitude.iloc[0], d06.longitude.iloc[0]) else None

    s = R.session()
    end_rows = []

    def record(role: str, query: str, items: list[dict[str, Any]], used: dict[str, Any] | None) -> None:
        for rank, it in enumerate(items, start=1):
            end_rows.append({"role": role, "query": query, "rank": rank, "display_name": it.get("display_name", ""),
                             "latitude": it.get("lat", ""), "longitude": it.get("lon", ""), "category": it.get("category", ""),
                             "type": it.get("type", ""), "osm_type": it.get("osm_type", ""), "osm_id": it.get("osm_id", ""),
                             "bridge_or_road_feature": is_bridge_or_road(it), "used_as_route_end": it is used,
                             "use": "route endpoint only (feature returned by Nominatim); not a crash or site coordinate"})
        if not items:
            end_rows.append({"role": role, "query": query, "rank": "", "display_name": "NO RESULT", "used_as_route_end": False})

    south_res = geocode(s, out, "corridor_endpoint_south", SOUTH_END_QUERY, 1)
    if not south_res:
        raise RuntimeError(f"Nominatim returned no result for {SOUTH_END_QUERY!r}; cannot build the corridor")
    record("south end", SOUTH_END_QUERY, south_res, south_res[0])
    south = (float(south_res[0]["lat"]), float(south_res[0]["lon"]))
    prim = geocode(s, out, "corridor_endpoint_north_primary", NORTH_END_PRIMARY_QUERY, 5)
    pick = next((it for it in prim if is_bridge_or_road(it)), None)
    record("north end (primary)", NORTH_END_PRIMARY_QUERY, prim, pick)
    via = None
    if pick is not None:
        north_label = NORTH_END_PRIMARY_QUERY
    else:
        print(f"Nominatim returned no bridge or road feature for {NORTH_END_PRIMARY_QUERY!r} ({len(prim)} result(s)); using the fallback with {CLIP_NORTH_SITE} as a waypoint.")
        fb = geocode(s, out, "corridor_endpoint_north_fallback", NORTH_END_FALLBACK_QUERY, 1)
        if not fb:
            raise RuntimeError(f"Nominatim returned no result for {NORTH_END_FALLBACK_QUERY!r} either; cannot build the corridor")
        pick, via, north_label = fb[0], site[CLIP_NORTH_SITE], NORTH_END_FALLBACK_QUERY
        record(f"north end (fallback; route passes through the {CLIP_NORTH_SITE} pin)", NORTH_END_FALLBACK_QUERY, fb, pick)
    north = (float(pick["lat"]), float(pick["lon"]))
    print(f"South end: {south_res[0].get('display_name', '')} ({south[0]:.5f}, {south[1]:.5f})")
    print(f"North end: {pick.get('display_name', '')} ({north[0]:.5f}, {north[1]:.5f}) [{pick.get('category', '')}={pick.get('type', '')}]"
          + (f"; via the {CLIP_NORTH_SITE} pin" if via else ""))

    def lonlat(p: tuple[float, float]) -> str:
        return f"{p[1]:.6f},{p[0]:.6f}"

    step_rows, sample_rows, offset_rows, geojsons, failures = [], [], [], {}, []
    report = [f"FIRST-FIVE GRID: CORRIDOR ROUTE CHECK ({time.strftime('%Y-%m-%d %H:%M:%S')})", LABEL,
              f"Route ends: {SOUTH_END_QUERY!r} and {north_label!r}" + (f" via the {CLIP_NORTH_SITE} candidate pin" if via else ""),
              "", "ACCEPTANCE: " + ACCEPTANCE_STATEMENT,
              f"Sample points on those steps are flagged: {ACCEPTED_FLAG!r}.", ""]
    for direction, a, b, an, bn in (("northbound", south, north, SOUTH_END_QUERY, north_label), ("southbound", north, south, north_label, SOUTH_END_QUERY)):
        chain = [a] + ([via] if via else []) + [b]
        url = (f"{osrm_base.rstrip('/')}/route/v1/driving/{';'.join(lonlat(p) for p in chain)}"
               "?overview=full&geometries=geojson&steps=true")
        payload = get_json(s, url, out, "osrm", f"corridor_route_{direction}")
        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise RuntimeError(f"OSRM route {direction}: code {payload.get('code')} {payload.get('message', '')}")
        line, steps = route_to_line(payload["routes"][0])
        s_south, _ = line.project(*site[CLIP_SOUTH_SITE])
        s_north, _ = line.project(*site[CLIP_NORTH_SITE])
        clip = line.clip(min(s_south, s_north), max(s_south, s_north))

        def classify(k: int) -> tuple[str, str, bool, bool]:
            ref, name = str(steps[k].get("ref", "") or ""), str(steps[k].get("name", "") or "")
            on16 = R.is_nh16_ref(ref)
            return ref, name, on16, (not on16) and bool(ACCEPTED_UNREF_NAME_RE.search(name))

        def spans(c: Line) -> list[tuple[int, float, float, float]]:
            seg_len = np.diff(c.cum)
            res = []
            for k in sorted(set(c.seg_step.tolist())):
                idx = np.where(c.seg_step == k)[0]
                res.append((k, float(c.cum[idx[0]]), float(c.cum[idx[-1] + 1]), float(seg_len[idx].sum())))
            return res

        # Drop end steps that are neither NH16-ref nor accepted by name (the Service Road steps and U-turn that come
        # from forcing the route through the S30 pin). The stretch ends where the last on-corridor step ends.
        sp = spans(clip)
        keep = [x for x in sp if classify(x[0])[2] or classify(x[0])[3]]
        trimmed = []
        if keep and (keep[0][1] > 0 or keep[-1][2] < clip.length_m):
            trimmed = [x for x in sp if x[2] <= keep[0][1] or x[1] >= keep[-1][2]]
            clip = clip.clip(keep[0][1], keep[-1][2])
        _, off_south = clip.project(*site[CLIP_SOUTH_SITE])
        _, off_north = clip.project(*site[CLIP_NORTH_SITE])
        # Stretch that must be entirely on NH16-ref or accepted steps: from the Chinakakani pin to the northern end.
        c_a, _ = clip.project(*site[NH16_CHECK_FROM_SITE])
        c_b, _ = clip.project(*site[CLIP_NORTH_SITE])
        chk0, chk1 = min(c_a, c_b), max(c_a, c_b)
        check_col = f"km_inside_{NH16_CHECK_FROM_SITE}_to_{CLIP_NORTH_SITE}_check_stretch"
        nh16_m, accepted_m, other_m, runs, dir_steps = 0.0, 0.0, 0.0, [], []
        for k, st0, st1, length in spans(clip):
            st = steps[k]
            ref, name, on16, accepted = classify(k)
            nh16_m += length if on16 else 0.0
            accepted_m += length if accepted else 0.0
            other_m += 0.0 if (on16 or accepted) else length
            overlap = max(0.0, min(st1, chk1) - max(st0, chk0))
            pa, pb = clip.point_at(st0), clip.point_at(st1)
            row = {"direction": direction, "step_index": k, "step_name": name, "step_ref": ref, "ref_has_NH16_token": on16,
                   "accepted_by_name_no_NH16_ref": accepted,
                   "status": "NH16 ref" if on16 else (ACCEPTED_FLAG if accepted else "other road: no NH16 ref and not accepted"),
                   "length_in_modelled_stretch_km": round(length / 1000, 3),
                   "start_along_modelled_stretch_km": round(st0 / 1000, 3), "end_along_modelled_stretch_km": round(st1 / 1000, 3),
                   "start_latitude": round(pa[0], 6), "start_longitude": round(pa[1], 6),
                   "end_latitude": round(pb[0], 6), "end_longitude": round(pb[1], 6),
                   "maneuver": f"{st.get('maneuver', {}).get('type', '')} {st.get('maneuver', {}).get('modifier', '')}".strip(),
                   check_col: round(overlap / 1000, 3)}
            step_rows.append(row); dir_steps.append(row)
            if not on16:
                lab = f"name={name or '-'} ref={ref or '-'}" + (" [ACCEPTED by name]" if accepted else " [other road]")
                if runs and runs[-1]["end_km"] == row["start_along_modelled_stretch_km"]:
                    runs[-1].update(end_km=row["end_along_modelled_stretch_km"], end=(row["end_latitude"], row["end_longitude"]))
                    runs[-1]["labels"].append(lab)
                else:
                    runs.append({"start_km": row["start_along_modelled_stretch_km"], "end_km": row["end_along_modelled_stretch_km"],
                                 "start": (row["start_latitude"], row["start_longitude"]), "end": (row["end_latitude"], row["end_longitude"]),
                                 "labels": [lab]})
        in_check = [r for r in dir_steps if r[check_col] > 0]
        check_on = sum(r[check_col] for r in in_check if r["ref_has_NH16_token"])
        check_acc = sum(r[check_col] for r in in_check if r["accepted_by_name_no_NH16_ref"])
        check_off = sum(r[check_col] for r in in_check if not (r["ref_has_NH16_token"] or r["accepted_by_name_no_NH16_ref"]))
        if check_off > 0:
            failures.append((direction, in_check))
        for r in sites.itertuples():
            pos, off = clip.project(*site[r.site_id])
            offset_rows.append({"site_id": r.site_id, "name": r.name, "model_use": r.model_use, "direction": direction,
                                "offset_from_modelled_stretch_m": round(off, 1), "nearest_point_along_modelled_stretch_km": round(pos / 1000, 2),
                                "note": "pin-to-OSRM-route-geometry distance; does not prove an entrance, legal access or carriageway side; site not visited"})
        props = {"direction": direction, "label": LABEL, "route": f"{an} to {bn}" + (f" via the {CLIP_NORTH_SITE} pin" if via else ""),
                 "modelled_stretch_length_km": round(clip.length_m / 1000, 3), "full_route_length_km": round(line.length_m / 1000, 3),
                 "clip_from": f"point on route nearest {CLIP_SOUTH_SITE if direction == 'northbound' else CLIP_NORTH_SITE}",
                 "clip_to": f"point on route nearest {CLIP_NORTH_SITE if direction == 'northbound' else CLIP_SOUTH_SITE}",
                 f"{CLIP_SOUTH_SITE}_pin_offset_from_route_m": round(off_south, 1), f"{CLIP_NORTH_SITE}_pin_offset_from_route_m": round(off_north, 1),
                 "km_on_NH16_ref_steps": round(nh16_m / 1000, 3), "km_accepted_by_name_no_NH16_ref": round(accepted_m / 1000, 3),
                 "km_on_other_steps": round(other_m / 1000, 3), "acceptance_statement": ACCEPTANCE_STATEMENT,
                 "end_steps_dropped": "; ".join(f"{classify(x[0])[1] or '-'} {x[3] / 1000:.2f} km" for x in trimmed),
                 "source": f"{osrm_base} OSRM driving profile; OpenStreetMap data (c) OpenStreetMap contributors, ODbL",
                 "generated_local": time.strftime("%Y-%m-%d %H:%M:%S")}
        geojsons[direction] = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": props, "geometry": {
            "type": "LineString", "coordinates": [[round(float(x), 6), round(float(y), 6)] for x, y in zip(clip.lon, clip.lat)]}}]}
        n = int(math.floor(clip.length_m / (SAMPLE_SPACING_KM * 1000)))
        for q in range(n + 1):
            lat, lon = clip.point_at(q * SAMPLE_SPACING_KM * 1000)
            sample_rows.append({"direction": direction, "sequence": q, "distance_along_modelled_stretch_km": round(q * SAMPLE_SPACING_KM, 3),
                                "latitude": round(lat, 6), "longitude": round(lon, 6),
                                "note": "interpolated on the OSRM route geometry; modelled stretch, not official chainage; not a crash location"})
        main_road = sorted({r["step_name"] for r in dir_steps if "main road" in r["step_name"].lower()})
        report += [f"{direction.upper()} ({an} to {bn})",
                   f"  full OSRM route: {line.length_m / 1000:.2f} km; final modelled stretch (clipped at the point nearest {CLIP_SOUTH_SITE}, and at the point nearest {CLIP_NORTH_SITE} less any dropped end steps): {clip.length_m / 1000:.2f} km",
                   f"  pin offsets from the final stretch: {CLIP_SOUTH_SITE} {off_south:.0f} m, {CLIP_NORTH_SITE} {off_north:.0f} m",
                   f"  length on steps whose ref has an NH16 token: {nh16_m / 1000:.2f} km; accepted by road name with no NH16 ref: {accepted_m / 1000:.2f} km; on other steps: {other_m / 1000:.2f} km",
                   "  end steps dropped (not NH16-ref, not accepted): " + ("; ".join(f"step {x[0]} name={classify(x[0])[1] or '-'} {x[3] / 1000:.2f} km" for x in trimmed) if trimmed else "none"),
                   f"  {NH16_CHECK_FROM_SITE} (Chinakakani) to the northern end, {(chk1 - chk0) / 1000:.2f} km: {check_on:.2f} km on NH16-ref steps, {check_acc:.2f} km accepted by name, {check_off:.2f} km on other roads -> {'PASS' if check_off == 0 else 'FAIL'}",
                   f"  steps named '...Main Road...' inside the stretch: {', '.join(main_road) if main_road else 'none'}"]
        if town_pin:
            _, d_town = clip.project(*town_pin)
            report.append(f"  nearest approach to the Chilakaluripet town-centre reference pin (D06 proxy, read only): {d_town:.0f} m")
        if runs:
            report.append("  STRETCHES NOT ON AN NH16-REF STEP (accepted-by-name steps are marked):")
            for r in runs:
                report.append(f"    km {r['start_km']:.2f}-{r['end_km']:.2f} ({r['end_km'] - r['start_km']:.2f} km) from {r['start']} to {r['end']}: {' | '.join(dict.fromkeys(r['labels']))}")
        else:
            report.append("  every step inside the stretch has an NH16 ref token")
        report.append(f"  sample points every {SAMPLE_SPACING_KM:g} km: {n + 1}")
        report.append("")
        time.sleep(PAUSE_S)
    report.append("Step refs/names come from OSRM's OpenStreetMap-based graph. They show what the route is tagged as, not a field check.")
    step_df = pd.DataFrame(step_rows)
    if failures:
        # Do not replace the corridor files with a route that leaves NH16. Keep the evidence and stop.
        pd.DataFrame(end_rows).to_csv(out / "corridor_endpoints_geocoded_REJECTED_route.csv", index=False)
        step_df.to_csv(out / "corridor_step_audit_REJECTED_route.csv", index=False)
        (out / "corridor_route_check_REJECTED_route.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        print("\n".join(report))
        for direction, rows in failures:
            print(f"\nSTEP LIST, {direction}, {NH16_CHECK_FROM_SITE} (Chinakakani) to the {CLIP_NORTH_SITE} clip point:")
            print(pd.DataFrame(rows).drop(columns=["direction"]).to_string(index=False))
        raise RouteLeavesNH16(f"Route leaves NH16-ref steps between {NH16_CHECK_FROM_SITE} and the {CLIP_NORTH_SITE} clip point "
                              f"({', '.join(d for d, _ in failures)}). Corridor files were NOT replaced. No other endpoint was tried.")
    pd.DataFrame(end_rows).to_csv(out / "corridor_endpoints_geocoded.csv", index=False)
    step_df.to_csv(out / "corridor_step_audit.csv", index=False)
    for direction, gj in geojsons.items():
        (out / f"corridor_{direction}.geojson").write_text(json.dumps(gj, ensure_ascii=False), encoding="utf-8")
    tag_samples(pd.DataFrame(sample_rows), step_df).to_csv(out / "corridor_sample_points.csv", index=False)
    pd.DataFrame(offset_rows).to_csv(out / "corridor_site_offsets.csv", index=False)
    (out / "corridor_route_check.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))


def matrix(data_dir: Path, out: Path, osrm_base: str, sites_path: Path | None = None, matrix_out: Path | None = None,
           all_sites: bool = False) -> None:
    """OSRM tables from candidate sites to every sample point. A new site list (--sites) needs this network step
    before segment_coverage.py can be run for it; write it to its own file with --matrix-out.

    By default only model_use = main sites are routed. --all-sites also routes sensitivity_only sites, so their
    snapped road and travel times can be inspected; coverage still uses main sites only.
    Every request stays under 100 coordinates: sites are sent in groups when there are too many for one request.
    """
    sites = pd.read_csv(sites_path or data_dir / "candidate_sites.csv")
    sites = sites.dropna(subset=["latitude", "longitude"]).copy()
    if not all_sites:
        sites = sites[sites.model_use.eq("main")].copy()
    pts = pd.read_csv(out / "corridor_sample_points.csv")
    ns = len(sites)
    per_dir = int(pts.groupby("direction").size().max())
    room = MAX_COORDS_PER_REQUEST - per_dir          # sites that fit beside one whole direction of sample points
    group = ns if ns <= max(room, 1) or room < 10 and ns <= MAX_COORDS_PER_REQUEST - 1 else (room if room >= 10 else 49)
    group = max(1, min(group, MAX_COORDS_PER_REQUEST - 1))
    site_groups = [sites.iloc[i:i + group] for i in range(0, ns, group)]
    s = R.session()
    rows, snaps, site_snaps, n_req = [], [], [], 0
    for gi, sg in enumerate(site_groups):
        site_coords = [f"{float(r.longitude):.6f},{float(r.latitude):.6f}" for r in sg.itertuples()]
        chunk = MAX_COORDS_PER_REQUEST - len(sg)
        first_of_group = True
        for direction, grp in pts.groupby("direction", sort=False):
            for start in range(0, len(grp), chunk):
                part = grp.iloc[start:start + chunk]
                coords = site_coords + [f"{float(r.longitude):.6f},{float(r.latitude):.6f}" for r in part.itertuples()]
                assert len(coords) < 100
                if n_req:
                    time.sleep(PAUSE_S)
                # Query string built by hand so the semicolons are sent as-is.
                url = (f"{osrm_base.rstrip('/')}/table/v1/driving/{';'.join(coords)}"
                       f"?sources={';'.join(str(i) for i in range(len(sg)))}"
                       f"&destinations={';'.join(str(i) for i in range(len(sg), len(coords)))}&annotations=duration,distance")
                label = f"corridor_table_{direction}_{start:03d}" if len(site_groups) == 1 else f"corridor_table_sites{gi + 1}of{len(site_groups)}_{direction}_{start:03d}"
                payload = get_json(s, url, out, "osrm", label)
                n_req += 1
                if payload.get("code") != "Ok":
                    raise RuntimeError(f"OSRM table {direction} {start}: code {payload.get('code')} {payload.get('message', '')}")
                print(f"OSRM table sites {gi + 1}/{len(site_groups)} {direction} points {start}-{start + len(part) - 1}: {len(coords)} coordinates, code Ok")
                dur, dist, dwp = payload["durations"], payload["distances"], payload["destinations"]
                if first_of_group:
                    first_of_group = False
                    for i, sr in enumerate(sg.itertuples()):
                        wp = payload["sources"][i]
                        sd, name = wp.get("distance"), wp.get("name", "")
                        flags = ([f"CHECK: snapped more than 150 m ({float(sd):.0f} m)"] if sd is None or float(sd) > 150 else []) + ([] if name else ["no road name returned"])
                        site_snaps.append({"site_id": str(sr.site_id), "site_name": sr.name, "model_use": sr.model_use,
                                           "input_latitude": float(sr.latitude), "input_longitude": float(sr.longitude),
                                           "snapped_latitude": wp["location"][1], "snapped_longitude": wp["location"][0],
                                           "snap_distance_m": sd, "snapped_road_name": name, "snap_flag": "; ".join(flags)})
                for j, p in enumerate(part.itertuples()):
                    if gi == 0:
                        wp = dwp[j]
                        sd = wp.get("distance")
                        snaps.append({"direction": direction, "sequence": p.sequence, "distance_along_modelled_stretch_km": p.distance_along_modelled_stretch_km,
                                      "on_NH16_ref_step": getattr(p, "on_NH16_ref_step", ""),
                                      "latitude": p.latitude, "longitude": p.longitude, "snapped_latitude": wp["location"][1], "snapped_longitude": wp["location"][0],
                                      "snap_distance_m": sd, "snapped_road_name": wp.get("name", ""),
                                      "alignment_status": getattr(p, "alignment_status", ""),
                                      "snap_flag": f"CHECK: snapped more than {SAMPLE_SNAP_FLAG_M:g} m" if sd is None or float(sd) > SAMPLE_SNAP_FLAG_M else ""})
                    for i, sr in enumerate(sg.itertuples()):
                        sec, m = dur[i][j], dist[i][j]
                        rows.append({"site_id": str(sr.site_id), "site_name": sr.name,
                                     "site_status": "field-checked (census)" if str(getattr(sr, "field_checked", "")).lower() == "yes" else SITE_STATUS,
                                     "site_latitude": float(sr.latitude), "site_longitude": float(sr.longitude), "direction": direction,
                                     "sequence": p.sequence, "distance_along_modelled_stretch_km": p.distance_along_modelled_stretch_km,
                                     "sample_latitude": p.latitude, "sample_longitude": p.longitude,
                                     "on_NH16_ref_step": getattr(p, "on_NH16_ref_step", ""),
                                     "road_distance_km": None if m is None else round(float(m) / 1000, 3),
                                     "road_travel_time_min": None if sec is None else round(float(sec) / 60, 3),
                                     R.COL_CAR: None if sec is None else round(float(sec) / 60 + R.CAR_DEPARTURE_DELAY_MIN, 3),
                                     R.COL_TWO_WHEELER: None if m is None else round(float(m) / 1000 / R.TWO_WHEELER_SPEED_KMH * 60 + R.TWO_WHEELER_DEPARTURE_DELAY_MIN, 3),
                                     R.COL_TWO_WHEELER_FAST: None if m is None else round(float(m) / 1000 / R.TWO_WHEELER_FAST_SPEED_KMH * 60 + R.TWO_WHEELER_FAST_DELAY_MIN, 3),
                                     "pair_routable": sec is not None and m is not None})
    mat = pd.DataFrame(rows)
    mat["scenario_columns_note"] = R.SCENARIO_NOTE
    mat["stretch_note"] = LABEL
    target = matrix_out or out / "corridor_travel_time_matrix_osrm.csv"
    mat.to_csv(target, index=False)
    sn = pd.DataFrame(snaps)
    sn.to_csv(target.with_name(target.stem.replace("travel_time_matrix_osrm", "sample_snap_audit") + ".csv") if matrix_out else out / "corridor_sample_snap_audit.csv", index=False)
    ss = pd.DataFrame(site_snaps)
    ss.to_csv(target.with_name(target.stem.replace("travel_time_matrix_osrm", "site_snap_audit") + ".csv") if matrix_out else out / "corridor_site_snap_audit.csv", index=False)
    print(f"Wrote {target}")
    flagged = sn[sn.snap_flag.ne("")]
    print(f"Requests: {n_req}; sites: {ns} ({SITE_STATUS}); sample points: {len(pts)}; pairs: {len(mat)}; routable: {int(mat.pair_routable.sum())}")
    print(f"Sample points snapped more than {SAMPLE_SNAP_FLAG_M:g} m: {len(flagged)}; largest snap {pd.to_numeric(sn.snap_distance_m).max():.1f} m")
    if len(flagged):
        print(flagged[["direction", "sequence", "latitude", "longitude", "snap_distance_m", "snapped_road_name"]].to_string(index=False))
    print(f"Sites snapped more than 150 m: {int(ss.snap_flag.str.contains('150 m').sum())}; sites with no road name: {int(ss.snap_flag.str.contains('no road name').sum())}")


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "matrix"])
    ap.add_argument("--data-dir", default=str(here))
    ap.add_argument("--out-dir", default=str(here / "routing_output"))
    ap.add_argument("--osrm-base", default=R.DEFAULT_OSRM)
    ap.add_argument("--sites", default=None, help="matrix only: site list CSV (default candidate_sites.csv)")
    ap.add_argument("--matrix-out", default=None, help="matrix only: where to write the matrix for a non-default site list")
    ap.add_argument("--all-sites", action="store_true", help="matrix only: also route sensitivity_only sites (coverage still uses main sites)")
    args = ap.parse_args()
    try:
        if args.command == "build":
            build(Path(args.data_dir).resolve(), Path(args.out_dir).resolve(), args.osrm_base)
        else:
            matrix(Path(args.data_dir).resolve(), Path(args.out_dir).resolve(), args.osrm_base,
                   Path(args.sites).resolve() if args.sites else None, Path(args.matrix_out).resolve() if args.matrix_out else None, args.all_sites)
    except RouteLeavesNH16 as exc:
        raise SystemExit(f"STOPPED: {exc}")


if __name__ == "__main__":
    main()
