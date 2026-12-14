#!/usr/bin/env python3
"""First-Five Grid local OSM/OSRM data runner.

This script calls public OpenStreetMap/Nominatim/OSRM services from the user's machine.
It was not run against live services during package preparation. Outputs are generated only
when the user executes the relevant command with network access.
"""
from __future__ import annotations
import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

DEFAULT_BBOX = {"south": 16.03, "west": 80.12, "north": 16.52, "east": 80.64}
DEFAULT_OSRM = "https://router.project-osrm.org"
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
USER_AGENT = "FirstFiveGridStudentResearch/1.0 (road-safety-hackathon; contact: 23jr1a4250@gmail.com)"
NH16_CENTRELINE_BUFFER_M = 500.0
NH16_REF_RE = re.compile(r"^NH[\s-]?16$", re.IGNORECASE)
NH_TOKEN_RE = re.compile(r"^NH[\s-]?(\d+[A-Z]*)$", re.IGNORECASE)
CENTRELINE_GAP_M = 1000.0          # report and fill centreline gaps longer than this
GAP_FILL_LATERAL_M = 5000.0        # gap-fill ways must lie within this distance of the candidate-pin axis
SERVICE_ROAD_NEAR_CENTRELINE_M = 80.0
SITE_ON_CORRIDOR_M = 100.0
TWO_WHEELER_SPEED_KMH = 45.0       # ASSUMPTION, not measured
TWO_WHEELER_DEPARTURE_DELAY_MIN = 3.0  # ASSUMPTION, not measured
CAR_DEPARTURE_DELAY_MIN = 1.0      # ASSUMPTION, not measured
COL_CAR = "assumed_scenario_osrm_car_time_plus_1min_delay_min"
COL_TWO_WHEELER = "assumed_scenario_two_wheeler_45kmh_plus_3min_delay_min"
TWO_WHEELER_FAST_SPEED_KMH = 60.0  # ASSUMPTION (sensitivity), not measured
TWO_WHEELER_FAST_DELAY_MIN = 2.0   # ASSUMPTION (sensitivity), not measured
COL_TWO_WHEELER_FAST = "assumed_sensitivity_two_wheeler_60kmh_plus_2min_delay_min"
SCENARIO_NOTE = ("ALL scenario columns are ASSUMPTIONS, not measurements: (1) OSRM car-profile road time + assumed 1 min departure delay; "
                 "(2) OSRM road distance at an assumed 45 km/h two-wheeler average + assumed 3 min departure delay; "
                 "(3) sensitivity: OSRM road distance at an assumed 60 km/h two-wheeler average + assumed 2 min departure delay")
PHONE_KEY_RE = re.compile(r"phone|mobile|whatsapp|fax|telephone", re.IGNORECASE)
REJECT_STATUSES = {403, 429, 509}


class PublicServerRejected(RuntimeError):
    """A public server refused or rate-limited a request. Stop and report; never retry or fall back."""


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def save_raw_response(output: Path, service: str, label: str, resp: requests.Response, request_body: str = "") -> Path:
    """Save one API response, unmodified, inside a small provenance envelope in <output>/raw/."""
    raw_dir = output / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(now)) + f"{int((now % 1) * 1000):03d}"
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label)).strip("_")
    path = raw_dir / f"{service}_{safe}_{stamp}.json"
    try:
        body, is_json = resp.json(), True
    except ValueError:
        body, is_json = resp.text, False
    n_redacted = strip_phone_keys(body) if is_json else 0
    envelope = {"service": service, "label": str(label), "request_url": resp.url, "request_body": request_body,
                "http_status": resp.status_code, "saved_at_local": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                "response_is_json": is_json,
                "phone_fields_removed_before_saving": n_redacted,
                "redaction_note": "phone/mobile/whatsapp/fax tag values are never written to disk; response otherwise unmodified",
                "response": body}
    path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    return path


def strip_phone_keys(obj: Any) -> int:
    """Delete any phone-like key (phone, contact:mobile, whatsapp, fax, ...) in place; return how many were removed."""
    n = 0
    if isinstance(obj, dict):
        for k in [k for k in obj if PHONE_KEY_RE.search(str(k))]:
            del obj[k]; n += 1
        for v in obj.values():
            n += strip_phone_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            n += strip_phone_keys(v)
    return n


def read_text_csv(path: Path) -> pd.DataFrame:
    """Read a CSV with every cell as text and blanks as '' (no NaN, so no fillna needed)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def stop_if_rejected(resp: requests.Response, service: str) -> None:
    if resp.status_code in REJECT_STATUSES:
        raise PublicServerRejected(
            f"{service} rejected or rate-limited the request (HTTP {resp.status_code}). Stopping; no retry, no fallback.")


def valid_coord(lat: Any, lon: Any) -> bool:
    try:
        a, b = float(lat), float(lon)
        return math.isfinite(a) and math.isfinite(b) and -90 <= a <= 90 and -180 <= b <= 180
    except (TypeError, ValueError):
        return False


def ensure_data_files(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    site_path = data_dir / "candidate_sites.csv"
    demand_path = data_dir / "crash_demand_main.csv"
    if not site_path.exists() or not demand_path.exists():
        raise FileNotFoundError(
            "Missing candidate_sites.csv or crash_demand_main.csv. Place both beside this script, "
            f"or pass --data-dir. Looked in: {data_dir}"
        )
    sites = pd.read_csv(site_path)
    demand = pd.read_csv(demand_path)
    required_sites = {"site_id", "name", "latitude", "longitude", "model_use"}
    required_demand = {"incident_id", "latitude", "longitude", "location_as_reported", "source_url"}
    if not required_sites.issubset(sites.columns):
        raise ValueError(f"candidate_sites.csv needs columns: {sorted(required_sites)}")
    if not required_demand.issubset(demand.columns):
        raise ValueError(f"crash_demand_main.csv needs columns: {sorted(required_demand)}")
    return sites, demand


def prepare_overrides(data_dir: Path, output: Path) -> None:
    """Copy a reviewed template into the output dir without overwriting user edits."""
    src = data_dir / "routing_point_overrides.csv"
    dst = output / "routing_point_overrides.csv"
    output.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        print(f"Keeping existing overrides (not overwritten): {dst}")
        return
    if src.exists():
        dst.write_bytes(src.read_bytes())
    else:
        _, demand = ensure_data_files(data_dir)
        base = []
        for row in demand.itertuples():
            base.append({"incident_id": row.incident_id, "routing_latitude": row.latitude,
                         "routing_longitude": row.longitude, "coordinate_basis": "copied from source CSV; review before routing",
                         "coordinate_source_url": row.source_url,
                         "uncertainty_km": getattr(row, "uncertainty_radius_km", ""),
                         "route_use": "exploratory_proxy", "status": "needs_review", "review_notes": "Review source coordinate before use"})
        pd.DataFrame(base).to_csv(dst, index=False)
    print(f"Created route-point review file: {dst}")
    print("Edit this file after independently locating D02, D03, D04 and D06. Do not use a candidate-site pin as a crash pin.")


def geocode_suggestions(data_dir: Path, output: Path) -> None:
    """Query Nominatim for suggested named-place results; never auto-approves a result."""
    qpath = data_dir / "geocode_queries.csv"
    if not qpath.exists():
        raise FileNotFoundError(f"Missing {qpath}")
    queries = read_text_csv(qpath)
    s = session()
    records: list[dict[str, Any]] = []
    cache: dict[str, Any] = {}
    for idx, row in queries.iterrows():
        query = str(row["query"]).strip()
        if query in cache:
            results = cache[query]
        else:
            params = {
                "q": query,
                "format": "jsonv2",
                "limit": 5,
                "addressdetails": 1,
                "countrycodes": "in",
                "viewbox": f'{DEFAULT_BBOX["west"]},{DEFAULT_BBOX["north"]},{DEFAULT_BBOX["east"]},{DEFAULT_BBOX["south"]}',
                "bounded": 1,
            }
            try:
                r = s.get("https://nominatim.openstreetmap.org/search", params=params, timeout=30)
                save_raw_response(output, "nominatim", str(row["query_id"]), r)
                stop_if_rejected(r, "Nominatim")
                r.raise_for_status()
                results = r.json()
                if not isinstance(results, list): results = []
            except PublicServerRejected:
                raise
            except Exception as exc:
                print(f"WARN geocode query failed for {query!r}: {exc}", file=sys.stderr)
                results = []
            cache[query] = results
            time.sleep(1.1)  # Be respectful of Nominatim usage policy.
        for rank, item in enumerate(results, start=1):
            records.append({
                "incident_id": row["incident_id"], "query_id": row["query_id"], "query": query,
                "rank": rank, "display_name": item.get("display_name", ""),
                "latitude_suggestion": item.get("lat", ""), "longitude_suggestion": item.get("lon", ""),
                "osm_type": item.get("osm_type", ""), "osm_id": item.get("osm_id", ""),
                "category": item.get("category", ""), "type": item.get("type", ""),
                "importance": item.get("importance", ""),
                "boundingbox": json.dumps(item.get("boundingbox", []), ensure_ascii=False),
                "manual_review_required": "YES — suggestion only; inspect exact road/bypass location",
                "why": row.get("why", ""),
            })
        if not results:
            records.append({"incident_id": row["incident_id"], "query_id": row["query_id"], "query": query,
                            "rank": "", "display_name": "NO RESULT", "latitude_suggestion": "",
                            "longitude_suggestion": "", "manual_review_required": "YES — find a pin manually",
                            "why": row.get("why", "")})
    output.mkdir(parents=True, exist_ok=True)
    out = output / "geocode_suggestions.csv"
    pd.DataFrame(records).to_csv(out, index=False)
    print(f"Wrote {out} ({len(records)} rows). These are suggestions, not approved crash coordinates.")


def latlon_to_xy(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    r = 6371000.0
    phi0 = math.radians(lat0)
    x = r * math.radians(lon - lon0) * math.cos(phi0)
    y = r * math.radians(lat - lat0)
    return x, y


def point_segment_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def approx_distance_to_pin_axis_m(lat: float, lon: float, site_line: list[tuple[float, float]]) -> float:
    """Distance to polyline made from existing candidate pins sorted by pos_km.

    This is only a broad filter proxy; it is NOT distance to an official NH-16 centreline.
    """
    if not site_line:
        return float("nan")
    lat0 = sum(p[0] for p in site_line) / len(site_line)
    lon0 = sum(p[1] for p in site_line) / len(site_line)
    px, py = latlon_to_xy(lat, lon, lat0, lon0)
    xy = [latlon_to_xy(a, b, lat0, lon0) for a, b in site_line]
    if len(xy) == 1:
        return math.hypot(px-xy[0][0], py-xy[0][1])
    return min(point_segment_dist(px, py, *xy[i], *xy[i+1]) for i in range(len(xy)-1))


def ref_tokens(ref: Any) -> list[str]:
    """Split an OSM ref such as 'NH16;AH45' into its tokens."""
    return [p.strip() for p in re.split(r"[;,/]", str(ref or "")) if p.strip()]


def is_nh16_ref(ref: Any) -> bool:
    """True if any token of the ref is NH16 / NH 16 / NH-16 (so 'NH16;AH45' matches; NH516, NH544D, NH216 do not)."""
    return any(NH16_REF_RE.match(t) for t in ref_tokens(ref))


def has_other_nh_ref(ref: Any) -> bool:
    """True if the ref names a different national highway (NH5 is the old number of NH16 and is not 'other')."""
    for t in ref_tokens(ref):
        m = NH_TOKEN_RE.match(t)
        if m and m.group(1).upper() not in ("16", "5"):
            return True
    return False


def xy_to_latlon(x: float, y: float, lat0: float, lon0: float) -> tuple[float, float]:
    r = 6371000.0
    return lat0 + math.degrees(y / r), lon0 + math.degrees(x / (r * math.cos(math.radians(lat0))))


def way_xy(e: dict[str, Any], lat0: float, lon0: float) -> np.ndarray:
    pts = [latlon_to_xy(p["lat"], p["lon"], lat0, lon0) for p in (e.get("geometry") or []) if "lat" in p and "lon" in p]
    return np.asarray(pts, dtype=float).reshape(-1, 2)


def merge_intervals(iv: list[tuple[float, float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def uncovered_intervals(iv: list[tuple[float, float]], lo: float, hi: float) -> list[tuple[float, float]]:
    gaps, cur = [], lo
    for a, b in merge_intervals(iv):
        if b <= lo or a >= hi:
            continue
        if a > cur:
            gaps.append((cur, a))
        cur = max(cur, b)
    if cur < hi:
        gaps.append((cur, hi))
    return gaps


def nearest_segment(px: float, py: float, segs: np.ndarray) -> tuple[float, int]:
    """Distance in metres to the nearest segment (ax, ay, bx, by) and that segment's index."""
    if segs.shape[0] == 0:
        return float("nan"), -1
    ax, ay, bx, by = segs[:, 0], segs[:, 1], segs[:, 2], segs[:, 3]
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / np.where(denom == 0, 1.0, denom), 0.0, 1.0)
    d = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
    i = int(np.argmin(d))
    return float(d[i]), i


def build_nh16_centreline(road_payload: dict[str, Any], all_sites: pd.DataFrame, pin_line: list[tuple[float, float]],
                          lat0: float, lon0: float) -> dict[str, Any]:
    """Centreline = ways whose ref has the token NH16, plus trunk/motorway ways inside any gap longer than 1 km.

    Gaps are measured along a straight corridor axis (principal axis of the NH16-ref nodes and candidate pins),
    across the extent spanned by those nodes and pins, so an unreferenced stretch at either end (for example a
    bypass with no ref tag) is detected as a gap as well. Gap-fill ways are trunk/motorway ways that carry no
    NH16 token and no other-NH token, within GAP_FILL_LATERAL_M of the candidate-pin axis. They are flagged so
    they can be reviewed: a gap-fill way is NOT confirmed to be NH-16.
    """
    ways = [e for e in road_payload.get("elements", []) if e.get("type") == "way" and len(e.get("geometry") or []) >= 2]
    ref_ways = [w for w in ways if is_nh16_ref(w.get("tags", {}).get("ref", ""))]
    site_xy = np.asarray([latlon_to_xy(float(r.latitude), float(r.longitude), lat0, lon0) for r in all_sites.itertuples()], dtype=float).reshape(-1, 2)
    ref_xy = [way_xy(w, lat0, lon0) for w in ref_ways]
    allpts = np.vstack([site_xy] + ref_xy)
    centre = allpts.mean(axis=0)
    axis = np.linalg.svd(allpts - centre, full_matrices=False)[2][0]
    if axis[1] < 0:
        axis = -axis  # chainage increases northwards

    def chain(xy: Any) -> np.ndarray:
        return (np.asarray(xy, dtype=float).reshape(-1, 2) - centre) @ axis

    def to_segs(xy: np.ndarray) -> np.ndarray:
        return np.hstack([xy[:-1], xy[1:]]) if len(xy) >= 2 else np.empty((0, 4))

    ref_segs = np.vstack([to_segs(x) for x in ref_xy]) if ref_xy else np.empty((0, 4))
    site_chain = chain(site_xy)
    lo = float(min(site_chain.min(), chain(ref_segs[:, :2]).min() if len(ref_segs) else site_chain.min()))
    hi = float(max(site_chain.max(), chain(ref_segs[:, :2]).max() if len(ref_segs) else site_chain.max()))
    sa, sb = chain(ref_segs[:, :2]), chain(ref_segs[:, 2:])
    ref_iv = list(zip(np.minimum(sa, sb).tolist(), np.maximum(sa, sb).tolist()))
    gaps = [(a, b) for a, b in uncovered_intervals(ref_iv, lo, hi) if b - a > CENTRELINE_GAP_M]

    way_role = {w.get("id"): "ref_NH16" for w in ref_ways}
    fill_segs_all, gap_rows = [], []
    cands = [w for w in ways if w.get("tags", {}).get("highway") in ("trunk", "motorway")
             and not is_nh16_ref(w.get("tags", {}).get("ref", "")) and not has_other_nh_ref(w.get("tags", {}).get("ref", ""))]
    cand_segs = [(w, to_segs(way_xy(w, lat0, lon0))) for w in cands]
    site_ids = [str(r.site_id) for r in all_sites.itertuples()]
    for gi, (g0, g1) in enumerate(gaps, start=1):
        fills, fill_iv, fill_len = [], [], 0.0
        for w, segs in cand_segs:
            if not len(segs):
                continue
            mid = (segs[:, :2] + segs[:, 2:]) / 2
            ms = chain(mid)
            keep = (ms >= g0) & (ms <= g1)
            for i in np.where(keep)[0]:
                mlat, mlon = xy_to_latlon(mid[i, 0], mid[i, 1], lat0, lon0)
                if approx_distance_to_pin_axis_m(mlat, mlon, pin_line) > GAP_FILL_LATERAL_M:
                    keep[i] = False
            if keep.any():
                ks = segs[keep]
                length = float(np.hypot(ks[:, 2] - ks[:, 0], ks[:, 3] - ks[:, 1]).sum())
                fill_len += length
                fill_segs_all.append(ks)
                ca, cb = chain(ks[:, :2]), chain(ks[:, 2:])
                fill_iv += list(zip(np.minimum(ca, cb).tolist(), np.maximum(ca, cb).tolist()))
                t = w.get("tags", {})
                way_role[w.get("id")] = "gap_fill_trunk_or_motorway_no_NH16_ref (segments inside the gap only)"
                fills.append(f"way/{w.get('id')} [{t.get('highway')}] name={t.get('name', '') or '-'} ref={t.get('ref', '') or '-'} {length / 1000:.2f} km")
        remaining = uncovered_intervals(fill_iv, g0, g1)
        (lat_a, lon_a), (lat_b, lon_b) = (xy_to_latlon(*(centre + s * axis), lat0, lon0) for s in (g0, g1))
        inside = [sid for sid, s in zip(site_ids, site_chain) if g0 <= s <= g1]
        below = [sid for sid, s in sorted(zip(site_ids, site_chain), key=lambda z: z[1]) if s < g0]
        above = [sid for sid, s in sorted(zip(site_ids, site_chain), key=lambda z: z[1]) if s > g1]
        gap_rows.append({
            "gap_id": f"G{gi}", "where": "southern end of corridor extent" if g0 <= lo + 1 else ("northern end of corridor extent" if g1 >= hi - 1 else "interior"),
            "start_chainage_km": round((g0 - lo) / 1000, 2), "end_chainage_km": round((g1 - lo) / 1000, 2),
            "gap_length_km_along_axis": round((g1 - g0) / 1000, 2),
            "axis_start_lat": round(lat_a, 5), "axis_start_lon": round(lon_a, 5), "axis_end_lat": round(lat_b, 5), "axis_end_lon": round(lon_b, 5),
            "nearest_candidate_site_south": below[-1] if below else "", "candidate_sites_inside_gap": "|".join(inside),
            "nearest_candidate_site_north": above[0] if above else "",
            "gap_fill_ways": len(fills), "gap_fill_length_km": round(fill_len / 1000, 2),
            "still_uncovered_km_after_fill": round(sum(b - a for a, b in remaining) / 1000, 2),
            "largest_remaining_gap_km": round(max([b - a for a, b in remaining], default=0.0) / 1000, 2),
            "gap_fill_way_list": "; ".join(fills),
            "note": "gap located on a straight corridor axis (approximate); gap-fill ways lack an NH16 ref and are NOT confirmed as NH-16 - review each",
        })
    fill_segs = np.vstack(fill_segs_all) if fill_segs_all else np.empty((0, 4))
    segs = np.vstack([ref_segs, fill_segs])
    source = np.array(["ref_NH16"] * len(ref_segs) + ["gap_fill_trunk_or_motorway_no_NH16_ref"] * len(fill_segs), dtype=object)
    # Service roads of the centreline: ways named "...Service Road..." whose segment midpoints lie beside it.
    svc = []
    for w in ways:
        if not re.search(r"service\s*road", str(w.get("tags", {}).get("name", "")), re.IGNORECASE):
            continue
        s4 = to_segs(way_xy(w, lat0, lon0))
        near = [i for i in range(len(s4)) if nearest_segment((s4[i, 0] + s4[i, 2]) / 2, (s4[i, 1] + s4[i, 3]) / 2, segs)[0] <= SERVICE_ROAD_NEAR_CENTRELINE_M]
        if near:
            svc.append(s4[near])
            way_role.setdefault(w.get("id"), "service_road_beside_centreline")
    return {"segs": segs, "source": source, "service_segs": np.vstack(svc) if svc else np.empty((0, 4)),
            "gaps": gap_rows, "way_role": way_role, "n_ref_ways": len(ref_ways), "n_ref_segs": len(ref_segs),
            "n_fill_segs": len(fill_segs), "chain": chain, "lo": lo, "hi": hi}


def overpass_post(query: str, output: Path, label: str) -> dict[str, Any]:
    last = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            s = session()
            r = s.post(endpoint, data={"data": query}, timeout=150)
            save_raw_response(output, "overpass", label, r, request_body=query)
            stop_if_rejected(r, f"Overpass ({endpoint})")
            r.raise_for_status()
            payload = r.json()
            if "elements" not in payload:
                raise ValueError("Overpass response has no 'elements'")
            print(f"Overpass endpoint succeeded: {endpoint}")
            return payload
        except PublicServerRejected:
            raise
        except Exception as exc:
            last = exc
            print(f"WARN Overpass failed at {endpoint}: {exc}", file=sys.stderr)
            time.sleep(2)
    raise RuntimeError(f"All Overpass endpoints failed. Last error: {last}")


def fetch_osm_sites(data_dir: Path, output: Path, bbox: dict[str, float], buffer_m: float) -> None:
    all_sites, _ = ensure_data_files(data_dir)
    # Geometry helpers (pin axis, corridor extent) use every candidate pin, including sensitivity_only ones.
    all_sites = all_sites.dropna(subset=["latitude", "longitude"]).copy()
    if "pos_km" in all_sites.columns:
        all_sites = all_sites.sort_values("pos_km")
    line = [(float(r.latitude), float(r.longitude)) for r in all_sites.itertuples()]
    b = f'{bbox["south"]},{bbox["west"]},{bbox["north"]},{bbox["east"]}'
    q_fac = f"""[out:json][timeout:120];
(
  nwr["amenity"~"^(fuel|restaurant|fast_food|cafe|hospital|police)$"]({b});
  nwr["highway"~"^(services|rest_area)$"]({b});
  nwr["barrier"="toll_booth"]({b});
);
out center tags;"""
    q_road = f"""[out:json][timeout:120];
(
  way["highway"]["ref"~"NH.?16|NH.?5",i]({b});
  way["highway"]["name"~"Chilakaluripet.*Vijayawada|Vijayawada.*Chilakaluripet",i]({b});
  way["highway"~"^(trunk|motorway)$"]({b});
  way["highway"]["name"~"service road",i]({b});
);
out geom tags;"""
    print("Querying OSM roadside facilities (one bbox request)...")
    fac_payload = overpass_post(q_fac, output, "facilities")
    print("Querying NH-16 ref ways, trunk/motorway ways and named service roads (one bbox request)...")
    road_payload = overpass_post(q_road, output, "roads")
    process_osm_payloads(fac_payload, road_payload, all_sites, line, output, bbox, buffer_m)


def process_osm_payloads(fac_payload: dict[str, Any], road_payload: dict[str, Any], all_sites: pd.DataFrame,
                         line: list[tuple[float, float]], output: Path, bbox: dict[str, float], buffer_m: float) -> None:
    lat0, lon0 = (bbox["south"] + bbox["north"]) / 2, (bbox["west"] + bbox["east"]) / 2
    cl = build_nh16_centreline(road_payload, all_sites, line, lat0, lon0)
    segs = cl["segs"]
    output.mkdir(parents=True, exist_ok=True)
    print(f"Road ways returned: {len(road_payload.get('elements', []))}; ways with NH16 ref token: {cl['n_ref_ways']} "
          f"({cl['n_ref_segs']} segments); gap-fill segments added: {cl['n_fill_segs']}")
    gaps = pd.DataFrame(cl["gaps"])
    gaps.to_csv(output / "nh16_centreline_gaps.csv", index=False)
    if len(gaps):
        print(f"CENTRELINE GAPS longer than {CENTRELINE_GAP_M / 1000:g} km (NH16-ref ways only): {len(gaps)}")
        for g in cl["gaps"]:
            print(f"  {g['gap_id']} [{g['where']}] {g['gap_length_km_along_axis']} km along axis, from ~({g['axis_start_lat']}, {g['axis_start_lon']}) "
                  f"to ~({g['axis_end_lat']}, {g['axis_end_lon']}); sites south/inside/north: {g['nearest_candidate_site_south'] or '-'} / "
                  f"{g['candidate_sites_inside_gap'] or '-'} / {g['nearest_candidate_site_north'] or '-'}; gap-fill ways: {g['gap_fill_ways']} "
                  f"({g['gap_fill_length_km']} km); still uncovered: {g['still_uncovered_km_after_fill']} km")
    else:
        print(f"No centreline gap longer than {CENTRELINE_GAP_M / 1000:g} km across the corridor extent.")
    if len(segs) == 0:
        print("WARNING: no centreline segments at all; centreline distances are blank and the near-NH16 file will be empty.", file=sys.stderr)

    rows = []
    for e in fac_payload.get("elements", []):
        tags = e.get("tags", {})
        if e.get("type") == "node":
            lat, lon = e.get("lat"), e.get("lon")
        else:
            center = e.get("center", {})
            lat, lon = center.get("lat"), center.get("lon")
        if not valid_coord(lat, lon):
            continue
        lat, lon = float(lat), float(lon)
        d = approx_distance_to_pin_axis_m(lat, lon, line)
        px, py = latlon_to_xy(lat, lon, lat0, lon0)
        d16, i16 = nearest_segment(px, py, segs)
        osm_type, osm_id = e.get("type", ""), e.get("id", "")
        # Phone numbers are deliberately not written to any output file.
        rows.append({
            "osm_key": f"{osm_type}/{osm_id}", "name": tags.get("name", ""),
            "facility_type": tags.get("amenity", tags.get("highway", tags.get("barrier", "other"))),
            "latitude": lat, "longitude": lon, "brand": tags.get("brand", ""),
            "operator": tags.get("operator", ""), "opening_hours": tags.get("opening_hours", ""),
            "website": tags.get("website", tags.get("contact:website", "")),
            "addr_street": tags.get("addr:street", ""), "addr_place": tags.get("addr:place", ""),
            "addr_village": tags.get("addr:village", ""), "addr_city": tags.get("addr:city", ""),
            "ref": tags.get("ref", ""),
            "osm_url": f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
            "distance_to_nh16_centreline_m": None if math.isnan(d16) else round(d16, 1),
            "nearest_centreline_source": cl["source"][i16] if i16 >= 0 else "",
            "approx_chainage_along_axis_km": round((float(cl["chain"]([px, py])[0]) - cl["lo"]) / 1000, 2),
            "nh16_centreline_note": "distance to OSM ways with an NH16 ref token, plus flagged trunk/motorway gap-fill ways; OSM-mapped geometry, not a surveyed centreline; does not prove highway frontage or access",
            "distance_to_approx_candidate_pin_axis_m": round(d, 1),
            "filter_note": "pin-axis distance is to a polyline through existing candidate pins, NOT a verified NH-16 centreline",
            "field_verification": "NOT VISITED — desk/map record only",
        })
    raw = pd.DataFrame(rows)
    raw.to_csv(output / "osm_facilities_bbox.csv", index=False)
    near = raw[raw.distance_to_approx_candidate_pin_axis_m <= buffer_m].sort_values("distance_to_approx_candidate_pin_axis_m") if len(raw) else raw
    near.to_csv(output / "osm_facilities_near_approx_corridor.csv", index=False)
    if len(raw):
        d16col = pd.to_numeric(raw.distance_to_nh16_centreline_m, errors="coerce")
        near16 = raw[d16col <= NH16_CENTRELINE_BUFFER_M].sort_values("distance_to_nh16_centreline_m")
    else:
        near16 = raw
    near16.to_csv(output / "osm_facilities_near_nh16.csv", index=False)

    # Candidate-site check against the centreline and the service roads beside it.
    site_rows = []
    for r in all_sites.itertuples():
        px, py = latlon_to_xy(float(r.latitude), float(r.longitude), lat0, lon0)
        dc, ic = nearest_segment(px, py, segs)
        ds, _ = nearest_segment(px, py, cl["service_segs"])
        best = min([v for v in (dc, ds) if not math.isnan(v)], default=float("nan"))
        site_rows.append({
            "site_id": r.site_id, "name": r.name, "model_use": r.model_use,
            "distance_to_nh16_centreline_m": None if math.isnan(dc) else round(dc, 1),
            "nearest_centreline_source": cl["source"][ic] if ic >= 0 else "",
            "distance_to_service_road_beside_centreline_m": None if math.isnan(ds) else round(ds, 1),
            f"within_{SITE_ON_CORRIDOR_M:g}m_of_centreline_or_its_service_road": (not math.isnan(best)) and best <= SITE_ON_CORRIDOR_M,
            "note": "pin-to-OSM-geometry distance only; does not prove an entrance, legal access or carriageway side; site NOT VISITED",
        })
    pd.DataFrame(site_rows).to_csv(output / "candidate_site_centreline_check.csv", index=False)

    # Save road ways as GeoJSON for visual inspection: NH16/NH5-tagged ways plus every way used here.
    features = []
    for e in road_payload.get("elements", []):
        tags = e.get("tags", {})
        role = cl["way_role"].get(e.get("id"), "")
        originally_matched = bool(re.search(r"NH.?16|NH.?5", str(tags.get("ref", "")), re.IGNORECASE)
                                  or re.search(r"Chilakaluripet.*Vijayawada|Vijayawada.*Chilakaluripet", str(tags.get("name", "")), re.IGNORECASE))
        if not role and not originally_matched:
            continue
        coords = [[p.get("lon"), p.get("lat")] for p in (e.get("geometry") or []) if "lon" in p and "lat" in p]
        if len(coords) >= 2:
            features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
                             "properties": {"osm_type": e.get("type"), "osm_id": e.get("id"),
                                            "centreline_role": role or "not_used", **tags}})
    (output / "osm_named_nh16_ways.geojson").write_text(json.dumps({"type":"FeatureCollection","features":features}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OSM facilities returned: {len(raw)}; within {buffer_m:g} m of approximate candidate-pin axis: {len(near)}")
    print(f"Within {NH16_CENTRELINE_BUFFER_M:g} m of OSM NH16 centreline: {len(near16)} -> {output / 'osm_facilities_near_nh16.csv'}")
    if len(near16):
        print(near16.facility_type.value_counts().to_string())
    print("Warning: OSM tagging can be incomplete; an empty stretch is not proof that no facility exists there. Review the CSVs and map links.")
    print("Attribution: © OpenStreetMap contributors (ODbL).")


def load_routing_demand(data_dir: Path, output: Path, demand: pd.DataFrame) -> pd.DataFrame:
    override_path = output / "routing_point_overrides.csv"
    if not override_path.exists():
        prepare_overrides(data_dir, output)
    ov = read_text_csv(override_path)
    if "incident_id" not in ov.columns:
        raise ValueError("routing_point_overrides.csv must contain incident_id")
    ov = ov.drop_duplicates("incident_id", keep="last").set_index("incident_id")
    records = []
    for r in demand.itertuples():
        key = str(r.incident_id)
        o = ov.loc[key] if key in ov.index else None
        olat = o.get("routing_latitude", "") if o is not None else ""
        olon = o.get("routing_longitude", "") if o is not None else ""
        use_override = valid_coord(olat, olon)
        raw_lat, raw_lon = getattr(r, "latitude"), getattr(r, "longitude")
        # An override row that is blank or marked pending keeps the point pending.
        # Never fall back to the source-CSV coordinate (e.g. D03's pin copied from candidate site S33).
        marked_pending = o is not None and str(o.get("route_use", "")).strip().lower() == "pending"
        if o is not None and (marked_pending or not use_override):
            lat, lon = None, None
        elif use_override:
            lat, lon = float(olat), float(olon)
        elif valid_coord(raw_lat, raw_lon):
            lat, lon = float(raw_lat), float(raw_lon)
        else:
            lat, lon = None, None
        basis = str(o.get("coordinate_basis", "") if o is not None else "") or "source CSV coordinates"
        source_url = str(o.get("coordinate_source_url", "") if o is not None else "") or str(getattr(r, "source_url", ""))
        route_use = str(o.get("route_use", "unreviewed") if o is not None else "unreviewed")
        status = str(o.get("status", "unreviewed") if o is not None else "unreviewed")
        note = str(o.get("review_notes", "") if o is not None else "")
        records.append({
            "incident_id": key, "location_as_reported": getattr(r, "location_as_reported", ""),
            "latitude": lat, "longitude": lon, "coordinate_basis": basis,
            "coordinate_source_url": source_url,
            "location_confidence": getattr(r, "location_confidence", ""),
            "uncertainty_km": o.get("uncertainty_km", getattr(r, "uncertainty_radius_km", "")) if o is not None else getattr(r, "uncertainty_radius_km", ""),
            "route_use": route_use, "status": status, "review_notes": note,
            "weight_deaths_secondary": getattr(r, "weight_deaths", ""),
            "coordinate_available": valid_coord(lat, lon),
        })
    return pd.DataFrame(records)


def osrm_table(sites: pd.DataFrame, demand: pd.DataFrame, base: str, outdir: Path, timeout: int = 120) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Get OSRM table for site sources -> demand destinations; returns matrix and snap audit."""
    site_points = sites.dropna(subset=["latitude", "longitude"]).copy()
    demand_points = demand[demand.coordinate_available].copy()
    if site_points.empty:
        raise ValueError("No candidate sites with coordinates")
    if demand_points.empty:
        raise ValueError("No demand points with coordinates. Review routing_point_overrides.csv first.")
    site_points["latitude"] = pd.to_numeric(site_points["latitude"])
    site_points["longitude"] = pd.to_numeric(site_points["longitude"])
    demand_points["latitude"] = pd.to_numeric(demand_points["latitude"])
    demand_points["longitude"] = pd.to_numeric(demand_points["longitude"])
    allpts = [(float(r.longitude), float(r.latitude)) for r in site_points.itertuples()] + [(float(r.longitude), float(r.latitude)) for r in demand_points.itertuples()]
    coordstring = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in allpts)
    nsites = len(site_points)
    params = {
        "sources": ";".join(str(i) for i in range(nsites)),
        "destinations": ";".join(str(i) for i in range(nsites, nsites + len(demand_points))),
        "annotations": "duration,distance",
    }
    url = f"{base.rstrip('/')}/table/v1/driving/{coordstring}"
    s = session()
    last_error = None
    for attempt in range(3):
        try:
            resp = s.get(url, params=params, timeout=timeout)
            save_raw_response(outdir, "osrm", "table", resp)
            stop_if_rejected(resp, "OSRM table")
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("code") != "Ok":
                raise RuntimeError(f"OSRM response code: {payload.get('code')}; {payload.get('message','')}")
            break
        except PublicServerRejected:
            raise
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                wait = 2 ** attempt
                print(f"WARN OSRM request failed (attempt {attempt+1}/3): {exc}; retry in {wait}s", file=sys.stderr)
                time.sleep(wait)
            else:
                raise RuntimeError(f"OSRM routing failed after 3 attempts: {exc}") from exc
    else:
        raise RuntimeError(str(last_error))

    durations = payload.get("durations", [])
    distances = payload.get("distances", [])
    src_wp = payload.get("sources", [])
    dst_wp = payload.get("destinations", [])
    matrix_rows = []
    snap_rows = []
    all_entities: list[dict[str, Any]] = []
    for i, r in enumerate(site_points.itertuples()):
        all_entities.append({"entity_type":"site", "entity_id":str(r.site_id), "name":str(getattr(r,"name","")),
                             "input_latitude":float(r.latitude), "input_longitude":float(r.longitude),
                             "source_url":str(getattr(r,"source_url","")), "confidence":str(getattr(r,"confidence","")),
                             "alignment":str(getattr(r,"alignment","")), "coordinate_basis":"candidate-site CSV coordinate",
                             "route_use":"candidate_only_not_a_verified_responder_post", "waypoint":src_wp[i] if i<len(src_wp) else {}})
    for j, r in enumerate(demand_points.itertuples()):
        idx = nsites + j
        all_entities.append({"entity_type":"demand", "entity_id":str(r.incident_id), "name":str(getattr(r,"location_as_reported","")),
                             "input_latitude":float(r.latitude), "input_longitude":float(r.longitude),
                             "source_url":str(getattr(r,"coordinate_source_url","")), "confidence":str(getattr(r,"location_confidence","")),
                             "alignment":"not applicable", "coordinate_basis":str(getattr(r,"coordinate_basis","")),
                             "route_use":str(getattr(r,"route_use","")), "status":str(getattr(r,"status","")),
                             "uncertainty_km":getattr(r,"uncertainty_km",""), "waypoint":dst_wp[j] if j<len(dst_wp) else {}})
    for ent in all_entities:
        wp = ent.pop("waypoint", {}) or {}
        sloc = wp.get("location", [None, None])
        snapped_lon, snapped_lat = (sloc[0], sloc[1]) if len(sloc) >= 2 else (None, None)
        snap_dist = wp.get("distance")
        snap_warning = ""
        if snap_dist is None:
            snap_warning = "No snap distance returned"
        elif float(snap_dist) > 150:
            snap_warning = "CHECK: endpoint snapped more than 150 m from input coordinate"
        if not wp.get("name"):
            snap_warning = (snap_warning + "; " if snap_warning else "") + "No road name returned"
        snap_rows.append({**ent, "snapped_latitude":snapped_lat, "snapped_longitude":snapped_lon,
                          "snap_distance_m":snap_dist, "snapped_road_name":wp.get("name", ""),
                          "snap_warning":snap_warning})

    for i, srow in enumerate(site_points.itertuples()):
        for j, drow in enumerate(demand_points.itertuples()):
            sec = durations[i][j] if i < len(durations) and j < len(durations[i]) else None
            dist = distances[i][j] if i < len(distances) and j < len(distances[i]) else None
            matrix_rows.append({
                "site_id":str(srow.site_id), "site_name":str(getattr(srow,"name","")),
                "incident_id":str(drow.incident_id), "location_as_reported":str(getattr(drow,"location_as_reported","")),
                "road_distance_km":None if dist is None else round(float(dist)/1000, 3),
                "road_travel_time_min":None if sec is None else round(float(sec)/60, 3),
                COL_CAR:None if sec is None else round(float(sec)/60+CAR_DEPARTURE_DELAY_MIN, 3),
                COL_TWO_WHEELER:None if dist is None else round(float(dist)/1000/TWO_WHEELER_SPEED_KMH*60+TWO_WHEELER_DEPARTURE_DELAY_MIN, 3),
                COL_TWO_WHEELER_FAST:None if dist is None else round(float(dist)/1000/TWO_WHEELER_FAST_SPEED_KMH*60+TWO_WHEELER_FAST_DELAY_MIN, 3),
                "scenario_columns_note":SCENARIO_NOTE,
                "assumed_car_departure_delay_min":CAR_DEPARTURE_DELAY_MIN,
                "assumed_two_wheeler_speed_kmh":TWO_WHEELER_SPEED_KMH,
                "assumed_two_wheeler_departure_delay_min":TWO_WHEELER_DEPARTURE_DELAY_MIN,
                "routing_engine":"OSRM public driving profile",
                "routing_data":"OpenStreetMap-based road graph; not live traffic or emergency profile",
                "coordinate_basis":str(getattr(drow,"coordinate_basis","")),
                "route_use":str(getattr(drow,"route_use","")),
                "coordinate_status":str(getattr(drow,"status","")),
                "location_confidence":str(getattr(drow,"location_confidence","")),
                "uncertainty_km":getattr(drow,"uncertainty_km",""),
                "weight_deaths_secondary":getattr(drow,"weight_deaths_secondary", ""),
                "pair_routable":sec is not None and dist is not None,
            })
    return pd.DataFrame(matrix_rows), pd.DataFrame(snap_rows)


def write_route_outputs(data_dir: Path, outdir: Path, osrm_base: str, include_geometry: bool=False, max_routes_per_demand: int=1) -> None:
    sites, demand_src = ensure_data_files(data_dir)
    sites = sites[sites.model_use.eq("main")].copy()
    sites = sites.dropna(subset=["latitude", "longitude"]).copy()
    sites["latitude"] = pd.to_numeric(sites["latitude"])
    sites["longitude"] = pd.to_numeric(sites["longitude"])
    outdir.mkdir(parents=True, exist_ok=True)
    demand_all = load_routing_demand(data_dir, outdir, demand_src)
    # route_use starting with "excluded" keeps the row and its coordinates on file but out of the routed main sample.
    is_excluded = demand_all.route_use.astype(str).str.strip().str.lower().str.startswith("excluded")
    excluded = demand_all[is_excluded].copy()
    excluded.to_csv(outdir / "excluded_demand_points.csv", index=False)
    if len(excluded):
        print("NOTE: excluded from the main sample by route_use (not routed):", ", ".join(excluded.incident_id.astype(str)))
    demand = demand_all[~is_excluded].copy()
    pending = demand[~demand.coordinate_available].copy()
    pending.to_csv(outdir / "pending_demand_points.csv", index=False)
    if pending.shape[0]:
        print("WARNING: these demand records have no routing coordinates and will be excluded from this matrix:", ", ".join(pending.incident_id.astype(str)))
    matrix, snaps = osrm_table(sites, demand, osrm_base, outdir)
    matrix.to_csv(outdir / "travel_time_matrix_osrm.csv", index=False)
    snaps.to_csv(outdir / "routing_snap_audit.csv", index=False)
    # Nearest three route candidates per incident, sorted by road travel time.
    nearest = matrix[matrix.pair_routable].sort_values(["incident_id", "road_travel_time_min", "road_distance_km"])
    nearest = nearest.groupby("incident_id", as_index=False, group_keys=False).head(3)
    nearest.to_csv(outdir / "nearest_three_sites_by_incident.csv", index=False)
    # Include an index that makes the missing information visible in the same output folder.
    demand_all.to_csv(outdir / "demand_routing_points_used.csv", index=False)
    site_summary = pd.DataFrame([{
        "site_id":r.site_id, "name":r.name, "latitude":r.latitude, "longitude":r.longitude,
        "alignment":getattr(r,"alignment",""), "confidence":getattr(r,"confidence",""),
        "field_verification":getattr(r,"field_verification","not verified"), "source_url":getattr(r,"source_url","")
    } for r in sites.itertuples()])
    site_summary.to_csv(outdir / "candidate_sites_routed.csv", index=False)
    # summary
    routable_pairs = int(matrix.pair_routable.sum())
    total_pairs = int(len(matrix))
    low_snap = snaps[pd.to_numeric(snaps.snap_distance_m, errors="coerce") > 150]
    summary = [
        "FIRST-FIVE GRID — OSRM ROUTING RUN SUMMARY",
        f"Run time (local): {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Routing engine: {osrm_base} (OSRM driving profile)",
        f"Candidate sites with coordinates sent to router: {len(sites)}",
        f"Demand points with coordinates sent to router: {int(demand.coordinate_available.sum())} of {len(demand_all)}",
        f"Demand points pending coordinates: {len(pending)} ({', '.join(pending.incident_id.astype(str)) if len(pending) else 'none'})",
        f"Demand points excluded from the main sample by route_use: {len(excluded)} ({', '.join(excluded.incident_id.astype(str)) if len(excluded) else 'none'})",
        f"Routable site-demand pairs: {routable_pairs} of {total_pairs}",
        f"Endpoints snapping >150 m from input coordinate: {len(low_snap)}",
        "",
        "INTERPRETATION LIMITS",
        "1. OSRM provides estimated driving routes on its OpenStreetMap-based graph; it is not a live-traffic or emergency-vehicle model.",
        "2. Route results end at the supplied or reviewed reference pins. For approximate crash references, these are journeys to proxies, not to verified crash sites.",
        "3. Site coordinates are not proof of legal highway access, current operation, night staffing, training, willingness, or actual responder-post readiness.",
        f"4. All scenario columns are ASSUMPTIONS, not measurements. {COL_CAR} = OSRM car-profile road time + assumed 1 min departure delay. "
        f"{COL_TWO_WHEELER} = OSRM road distance at an assumed 45 km/h two-wheeler average + assumed 3 min departure delay. "
        f"{COL_TWO_WHEELER_FAST} = sensitivity: OSRM road distance at an assumed 60 km/h two-wheeler average + assumed 2 min departure delay. Keep road_travel_time_min separate.",
        "5. The returned matrix does not establish actual arrival, delivery of first aid, or lives saved.",
        "6. Review routing_snap_audit.csv and pending_demand_points.csv before any optimisation. Investigate every snap warning.",
        "7. OSM data © OpenStreetMap contributors, ODbL. Respect OSRM demo-server usage limits.",
    ]
    (outdir / "routing_run_summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print(f"Wrote real OSRM routing matrix to {outdir / 'travel_time_matrix_osrm.csv'}")
    print(f"Wrote snap audit to {outdir / 'routing_snap_audit.csv'}")
    print(f"Wrote summary to {outdir / 'routing_run_summary.txt'}")
    print("NO OPTIMISATION CLAIM IS GENERATED BY THIS COMMAND. Review endpoint quality first.")
    if include_geometry:
        fetch_top_route_geometries(matrix, sites, demand, outdir, osrm_base, max_routes_per_demand)


def fetch_top_route_geometries(matrix: pd.DataFrame, sites: pd.DataFrame, demand: pd.DataFrame, outdir: Path, base: str, k: int) -> None:
    """Optional route geometry for top k candidate-site pairs per demand. Throttled sequentially."""
    s = session()
    site_by_id = {str(r.site_id): r for r in sites.itertuples()}
    demand_by_id = {str(r.incident_id): r for r in demand.itertuples() if r.coordinate_available}
    sub = matrix[matrix.pair_routable].sort_values(["incident_id", "road_travel_time_min"]).groupby("incident_id", as_index=False).head(max(1, k))
    features = []
    for r in sub.itertuples():
        sr, dr = site_by_id[str(r.site_id)], demand_by_id[str(r.incident_id)]
        url = f"{base.rstrip('/')}/route/v1/driving/{float(sr.longitude):.6f},{float(sr.latitude):.6f};{float(dr.longitude):.6f},{float(dr.latitude):.6f}"
        try:
            resp = s.get(url, params={"overview":"full", "geometries":"geojson", "steps":"false"}, timeout=60)
            save_raw_response(outdir, "osrm", f"route_{r.site_id}_{r.incident_id}", resp)
            stop_if_rejected(resp, "OSRM route")
            resp.raise_for_status(); payload=resp.json()
            if payload.get("code") == "Ok" and payload.get("routes"):
                route = payload["routes"][0]
                features.append({"type":"Feature", "geometry":route.get("geometry"), "properties":{
                    "site_id":str(r.site_id), "incident_id":str(r.incident_id),
                    "road_distance_km":round(route.get("distance",0)/1000,3),
                    "road_travel_time_min":round(route.get("duration",0)/60,3),
                    "endpoint_basis":str(r.coordinate_basis), "route_use":str(r.route_use),
                    "warning":"OSRM route to current reference pin; not proof of a crash location or legal site access"}})
            else:
                print(f"WARN no route geometry for {r.site_id}->{r.incident_id}: {payload.get('code')}" )
        except PublicServerRejected:
            raise
        except Exception as exc:
            print(f"WARN route geometry failed for {r.site_id}->{r.incident_id}: {exc}", file=sys.stderr)
        time.sleep(0.3)
    path = outdir / "top_route_geometries.geojson"
    path.write_text(json.dumps({"type":"FeatureCollection","features":features}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {path} ({len(features)} route geometries). Inspect routes visually; OSM mapping can be incomplete.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["prepare", "geocode-suggestions", "fetch-sites", "route-matrix"],
                    help="prepare point overrides, query Nominatim suggestions, fetch OSM facilities, or query OSRM routing")
    ap.add_argument("--data-dir", default=str(Path(__file__).resolve().parent), help="Directory containing input CSVs")
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "routing_output"), help="Output directory")
    ap.add_argument("--osrm-base", default=DEFAULT_OSRM, help="OSRM server base URL")
    ap.add_argument("--buffer-m", type=float, default=1500, help="Approximate candidate-pin-axis buffer for facility candidates")
    ap.add_argument("--route-geometries", action="store_true", help="Fetch GeoJSON for top route(s) per incident (extra sequential requests)")
    ap.add_argument("--max-routes-per-demand", type=int, default=1, help="Number of fastest candidate routes to fetch per demand if --route-geometries is set")
    ap.add_argument("--south", type=float, default=DEFAULT_BBOX["south"])
    ap.add_argument("--west", type=float, default=DEFAULT_BBOX["west"])
    ap.add_argument("--north", type=float, default=DEFAULT_BBOX["north"])
    ap.add_argument("--east", type=float, default=DEFAULT_BBOX["east"])
    args = ap.parse_args()
    data_dir, out = Path(args.data_dir).resolve(), Path(args.out_dir).resolve()
    if args.command == "prepare":
        prepare_overrides(data_dir, out)
    elif args.command == "geocode-suggestions":
        geocode_suggestions(data_dir, out)
    elif args.command == "fetch-sites":
        fetch_osm_sites(data_dir, out, {"south":args.south,"west":args.west,"north":args.north,"east":args.east}, args.buffer_m)
    elif args.command == "route-matrix":
        write_route_outputs(data_dir, out, args.osrm_base, args.route_geometries, args.max_routes_per_demand)

if __name__ == "__main__":
    main()
