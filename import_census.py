#!/usr/bin/env python3
"""First-Five Grid: import a filled field-census CSV. Reads and writes local files only; no network calls.

  python import_census.py census_14dec.csv

The census file must be named on the command line: there is no default, and a file whose name contains "EXAMPLE"
is refused unless --allow-example and an explicit --out-dir are given (the example rows are not real observations).

Every row is validated. A row with an error is NOT imported, and it is NOT dropped silently: it is printed, listed
in census_import_report.csv with the reason, and makes the script exit with status 1. Valid rows are still written.

Writes (into --out-dir, default the folder of this script):
  candidate_sites_field.csv   every existing candidate site plus the census facility rows. A census facility has
                              field_checked = yes. If matches_site_id is set, that site's row is updated in place
                              (new coordinates and note, desk coordinates kept in desk_latitude/desk_longitude)
                              instead of adding a duplicate. Sites the census did not touch keep field_checked = no
                              and remain unverified mapped candidates.
  median_openings.csv         rows of type median_opening
  km_stones.csv               rows of type km_stone
  census_import_report.csv    one line per census row: imported or rejected, with errors and warnings

A site that is new or has moved needs a new OSRM table before coverage can be computed for it (network step):
  python corridor_osrm.py matrix --sites candidate_sites_field.csv --matrix-out routing_output/corridor_travel_time_matrix_osrm_field.csv
"""
from __future__ import annotations
import argparse
import math
import re
import sys
from pathlib import Path

import pandas as pd

COLUMNS = ["census_id", "time", "latitude", "longitude", "type", "name_on_signboard", "side",
           "on_main_road_or_service_road", "open_when_passed", "nearest_km_stone", "matches_site_id", "notes"]
FACILITY_TYPES = {"fuel", "dhaba", "restaurant", "police", "toll", "hospital"}
TYPES = FACILITY_TYPES | {"median_opening", "km_stone"}
SIDES = {"towards_vijayawada", "towards_chilakaluripet"}
ROAD_VALUES = {"main_road", "service_road"}
OPEN_VALUES = {"yes", "no", "unknown"}
# Working corridor bounding box (same as run_osm_routing.DEFAULT_BBOX). A point outside it is treated as a typing error.
BBOX = {"south": 16.03, "west": 80.12, "north": 16.52, "east": 80.64}
PHONE_RE = re.compile(r"(?<!\d)\+?(?:\d[\s-]?){9,12}\d(?!\d)")


def scrub_phone(text: str) -> tuple[str, bool]:
    """Phone numbers are never written to output files."""
    new = PHONE_RE.sub("[number removed]", text)
    return new, new != text


def validate(census: pd.DataFrame, site_ids: set[str], allow_example: bool) -> pd.DataFrame:
    """Return one report row per census row with errors and warnings; nothing is dropped here."""
    seen_ids: set[str] = set()
    matched: dict[str, str] = {}
    out = []
    for n, r in enumerate(census.to_dict("records"), start=2):  # row 1 is the header
        err, warn = [], []
        cid = r["census_id"]
        if not cid:
            err.append("census_id is blank")
        elif cid in seen_ids:
            err.append(f"census_id {cid!r} is used by an earlier row")
        seen_ids.add(cid)
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
            if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
            if not (BBOX["south"] <= lat <= BBOX["north"] and BBOX["west"] <= lon <= BBOX["east"]):
                msg = f"position ({lat}, {lon}) is outside the corridor bounding box (latitude/longitude swapped or mistyped?)"
                (warn if allow_example else err).append(msg)
        except (TypeError, ValueError):
            err.append(f"latitude/longitude not valid numbers: {r['latitude']!r}, {r['longitude']!r}")
        typ = r["type"]
        if typ not in TYPES:
            err.append(f"type {typ!r} is not one of {sorted(TYPES)}")
        facility = typ in FACILITY_TYPES
        if r["side"] and r["side"] not in SIDES:
            err.append(f"side {r['side']!r} is not one of {sorted(SIDES)}")
        elif not r["side"] and facility:
            err.append("side is blank (required for a facility)")
        if r["on_main_road_or_service_road"] and r["on_main_road_or_service_road"] not in ROAD_VALUES:
            err.append(f"on_main_road_or_service_road {r['on_main_road_or_service_road']!r} is not one of {sorted(ROAD_VALUES)}")
        elif not r["on_main_road_or_service_road"] and facility:
            warn.append("on_main_road_or_service_road is blank")
        if r["open_when_passed"] and r["open_when_passed"] not in OPEN_VALUES:
            err.append(f"open_when_passed {r['open_when_passed']!r} is not one of {sorted(OPEN_VALUES)}")
        elif not r["open_when_passed"] and facility:
            warn.append("open_when_passed is blank")
        if not r["time"]:
            warn.append("time is blank")
        elif pd.isna(pd.to_datetime(r["time"], errors="coerce")):
            warn.append(f"time {r['time']!r} could not be read as a date/time")
        if facility and not r["name_on_signboard"]:
            warn.append("name_on_signboard is blank")
        if typ == "km_stone" and not r["nearest_km_stone"]:
            warn.append("km_stone row has no number in nearest_km_stone")
        mid = r["matches_site_id"]
        if mid:
            if not facility:
                err.append("matches_site_id is set on a row that is not a facility")
            elif mid not in site_ids:
                err.append(f"matches_site_id {mid!r} is not a site_id in the site list")
            elif mid in matched:
                err.append(f"matches_site_id {mid!r} is already matched by census row {matched[mid]!r}")
            else:
                matched[mid] = cid
        for col in ("notes", "name_on_signboard"):
            if scrub_phone(r[col])[1]:
                warn.append(f"a phone-like number in {col} will be removed from the output")
        out.append({"csv_row": n, "census_id": cid, "type": typ, "status": "REJECTED" if err else "imported",
                    "errors": " | ".join(err), "warnings": " | ".join(warn)})
    return pd.DataFrame(out, columns=["csv_row", "census_id", "type", "status", "errors", "warnings"])


def build_outputs(census: pd.DataFrame, report: pd.DataFrame, sites: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ok = census[report.status.eq("imported").to_numpy()].copy()
    for col in ("notes", "name_on_signboard"):
        ok[col] = [scrub_phone(x)[0] for x in ok[col]]
    field = sites.copy()
    field["site_id"] = field.site_id.astype(str)
    extra = ["field_checked", "census_id", "census_time", "name_on_signboard", "side", "on_main_road_or_service_road",
             "open_when_passed", "nearest_km_stone", "desk_latitude", "desk_longitude"]
    for col in extra:
        field[col] = ""
    field["field_checked"] = "no"
    field = field.astype(object)  # mixed text and numbers are edited cell by cell below
    new_rows = []
    for r in ok[ok.type.isin(FACILITY_TYPES)].to_dict("records"):
        census_cols = {"field_checked": "yes", "census_id": r["census_id"], "census_time": r["time"], "name_on_signboard": r["name_on_signboard"],
                       "side": r["side"], "on_main_road_or_service_road": r["on_main_road_or_service_road"],
                       "open_when_passed": r["open_when_passed"], "nearest_km_stone": r["nearest_km_stone"]}
        verification = f"field-checked {r['time']} (census {r['census_id']})".replace("  ", " ")
        if r["matches_site_id"]:
            i = field.index[field.site_id.eq(r["matches_site_id"])][0]
            field.at[i, "desk_latitude"], field.at[i, "desk_longitude"] = field.at[i, "latitude"], field.at[i, "longitude"]
            field.at[i, "latitude"], field.at[i, "longitude"] = float(r["latitude"]), float(r["longitude"])
            field.at[i, "field_verification"] = verification
            old = "" if pd.isna(field.at[i, "notes"]) else str(field.at[i, "notes"])
            field.at[i, "notes"] = (old + "; " if old else "") + f"census {r['census_id']}: {r['notes'] or 'no note'}"
            for k, v in census_cols.items():
                field.at[i, k] = v
        else:
            row = {c: "" for c in field.columns}
            row.update(census_cols)
            row.update({"site_id": f"F_{r['census_id']}", "name": r["name_on_signboard"] or f"unnamed {r['type']} (census {r['census_id']})",
                        "facility_type": r["type"], "latitude": float(r["latitude"]), "longitude": float(r["longitude"]),
                        "source_type": "field census", "pos_km": float("nan"), "confidence": "field",
                        "field_verification": verification,
                        # A facility seen closed is kept visible but out of the main set.
                        "model_use": "sensitivity_only" if r["open_when_passed"] == "no" else "main",
                        "notes": f"census {r['census_id']}: {r['notes'] or 'no note'}" + ("; closed when passed" if r["open_when_passed"] == "no" else "")})
            new_rows.append(row)
    if new_rows:
        field = pd.concat([field, pd.DataFrame(new_rows, columns=field.columns)], ignore_index=True)
    keep = ["census_id", "time", "latitude", "longitude", "side", "nearest_km_stone", "notes"]
    medians = ok[ok.type.eq("median_opening")][keep].assign(field_checked="yes")
    stones = ok[ok.type.eq("km_stone")][keep + ["name_on_signboard"]].assign(field_checked="yes")
    return field, medians, stones


def main() -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("census", help="Filled census CSV (required; there is no default file)")
    ap.add_argument("--sites", default=str(here / "candidate_sites.csv"))
    ap.add_argument("--out-dir", default=None, help="Output folder (default: this script's folder)")
    ap.add_argument("--allow-example", action="store_true", help="Permit a file named EXAMPLE, for trying the importer; needs --out-dir")
    args = ap.parse_args()
    path = Path(args.census)
    if "EXAMPLE" in path.name.upper():
        if not (args.allow_example and args.out_dir):
            print(f"REFUSED: {path.name} is the example file and its rows are not real observations. "
                  "To try the importer on it, pass --allow-example and an explicit --out-dir.", file=sys.stderr)
            return 2
    elif args.allow_example:
        print("REFUSED: --allow-example is only for a file named EXAMPLE.", file=sys.stderr)
        return 2
    census = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in COLUMNS if c not in census.columns]
    if missing:
        print(f"REFUSED: census file lacks columns {missing}. Start from census_template.csv.", file=sys.stderr)
        return 2
    for c in COLUMNS:
        census[c] = census[c].str.strip()
    for c in ("type", "side", "on_main_road_or_service_road", "open_when_passed"):
        census[c] = census[c].str.lower()
    sites = pd.read_csv(args.sites)
    report = validate(census, set(sites.site_id.astype(str)), args.allow_example)
    field, medians, stones = build_outputs(census, report, sites)
    out = Path(args.out_dir) if args.out_dir else here
    out.mkdir(parents=True, exist_ok=True)
    field.to_csv(out / "candidate_sites_field.csv", index=False)
    medians.to_csv(out / "median_openings.csv", index=False)
    stones.to_csv(out / "km_stones.csv", index=False)
    report.to_csv(out / "census_import_report.csv", index=False)
    bad = report[report.status.eq("REJECTED")]
    warned = report[report.warnings.ne("") & report.status.eq("imported")]
    n_fc = int(field.field_checked.eq("yes").sum())
    print(f"Census rows: {len(census)}; imported: {len(census) - len(bad)}; REJECTED: {len(bad)}; imported with warnings: {len(warned)}")
    print(f"candidate_sites_field.csv: {len(field)} sites, {n_fc} field-checked, {len(field) - n_fc} still unverified mapped candidates")
    print(f"median_openings.csv: {len(medians)} rows; km_stones.csv: {len(stones)} rows; report: {out / 'census_import_report.csv'}")
    for r in warned.itertuples():
        print(f"  warning, row {r.csv_row} ({r.census_id}): {r.warnings}")
    for r in bad.itertuples():
        print(f"  REJECTED row {r.csv_row} ({r.census_id or 'no id'}): {r.errors}", file=sys.stderr)
    if n_fc:
        print("Sites that are new or moved need a new OSRM table before coverage can be computed (network step): "
              "python corridor_osrm.py matrix --sites candidate_sites_field.csv --matrix-out routing_output/corridor_travel_time_matrix_osrm_field.csv")
    return 1 if len(bad) else 0


if __name__ == "__main__":
    sys.exit(main())
