#!/usr/bin/env python3
"""First-Five Grid: turn a folder of phone photos into a DRAFT census CSV. Local files only; no network calls.

  python photos_to_census.py field_photos/ --out census_draft_14dec.csv

For each photo it reads the GPS position and the capture time from the photo's own metadata (EXIF) and writes one
row in the census_template.csv format with only these filled in:
  census_id   P001, P002, ... in capture-time order
  time        capture time as recorded by the phone (phone clock, no time zone)
  latitude, longitude
  notes       "photo: <filename>"
Every other column is left blank for you to complete. The script never looks at the picture itself: it does not
guess type, name or side.

Photos without usable GPS data are NOT dropped silently: they are listed in a separate report
(<out>_photos_not_imported.csv) with the reason. A photo with GPS but no capture time is still imported, with the
time blank, and is listed in the report as a warning.

An existing draft is never overwritten unless --overwrite is given, so edits made to it are not lost.
Reads JPEG, PNG, TIFF and WebP. HEIC/HEIF photos (the iPhone default) cannot be read by this script: export them
as JPEG with location data kept, or they will appear in the report.
"""
from __future__ import annotations
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

from PIL import ExifTags, Image

COLUMNS = ["census_id", "time", "latitude", "longitude", "type", "name_on_signboard", "side",
           "on_main_road_or_service_road", "open_when_passed", "nearest_km_stone", "matches_site_id", "notes"]
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".heic", ".heif"}
GPS_IFD, EXIF_IFD = 0x8825, 0x8769
TAG_DATETIME_ORIGINAL, TAG_DATETIME_DIGITIZED, TAG_DATETIME = 0x9003, 0x9004, 0x0132


def dms_to_decimal(dms, ref) -> float:
    d, m, s = (float(x) for x in dms)
    value = d + m / 60 + s / 3600
    return -value if str(ref).strip().upper() in ("S", "W") else value


def read_photo(path: Path) -> dict:
    """Return {'lat','lon','time'} from metadata, or {'error': reason}. Pixel data is never examined."""
    try:
        with Image.open(path) as im:
            exif = im.getexif()
    except Exception as exc:  # unreadable or unsupported format
        return {"error": f"could not be read as an image ({type(exc).__name__})"}
    if not exif:
        return {"error": "no metadata (EXIF) in the file"}
    gps = exif.get_ifd(GPS_IFD)
    time_text = ""
    sub = exif.get_ifd(EXIF_IFD)
    raw = sub.get(TAG_DATETIME_ORIGINAL) or sub.get(TAG_DATETIME_DIGITIZED) or exif.get(TAG_DATETIME)
    if raw:
        try:
            time_text = datetime.strptime(str(raw).strip().rstrip("\x00"), "%Y:%m:%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            time_text = ""
    lat, lat_ref = gps.get(ExifTags.GPS.GPSLatitude), gps.get(ExifTags.GPS.GPSLatitudeRef)
    lon, lon_ref = gps.get(ExifTags.GPS.GPSLongitude), gps.get(ExifTags.GPS.GPSLongitudeRef)
    if not gps or lat is None or lon is None or not lat_ref or not lon_ref:
        return {"error": "no GPS position in the metadata", "time": time_text}
    try:
        la, lo = dms_to_decimal(lat, lat_ref), dms_to_decimal(lon, lon_ref)
    except (TypeError, ValueError, ZeroDivisionError):
        return {"error": "GPS position in the metadata is not readable", "time": time_text}
    if not (-90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
        return {"error": f"GPS position in the metadata is not valid ({la}, {lo})", "time": time_text}
    return {"lat": round(la, 6), "lon": round(lo, 6), "time": time_text}


def convert(folder: Path, out: Path, report: Path) -> tuple[int, int, int]:
    photos = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_SUFFIXES and not p.name.startswith("."))
    good, problems = [], []
    for p in photos:
        r = read_photo(p)
        if "error" in r:
            problems.append({"photo": p.name, "status": "NOT IMPORTED", "reason": r["error"], "capture_time": r.get("time", "")})
        else:
            good.append((r["time"], p.name, r))
            if not r["time"]:
                problems.append({"photo": p.name, "status": "imported with warning", "reason": "no capture time in the metadata; time left blank", "capture_time": ""})
    good.sort(key=lambda g: (g[0] == "", g[0], g[1]))  # capture-time order; photos without a time go last
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for n, (t, name, r) in enumerate(good, start=1):
            row = {c: "" for c in COLUMNS}
            row.update({"census_id": f"P{n:03d}", "time": t, "latitude": r["lat"], "longitude": r["lon"], "notes": f"photo: {name}"})
            w.writerow(row)
    with report.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["photo", "status", "reason", "capture_time"])
        w.writeheader()
        w.writerows(problems)
    return len(photos), len(good), sum(1 for p in problems if p["status"] == "NOT IMPORTED")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="Folder of phone photos")
    ap.add_argument("--out", default="census_draft.csv", help="Draft census CSV to write (default census_draft.csv)")
    ap.add_argument("--overwrite", action="store_true", help="Replace an existing draft (your edits to it would be lost)")
    args = ap.parse_args()
    folder, out = Path(args.folder), Path(args.out)
    if not folder.is_dir():
        print(f"REFUSED: {folder} is not a folder.", file=sys.stderr)
        return 2
    if "EXAMPLE" in out.name.upper() or out.name == "census_template.csv":
        print("REFUSED: choose another --out name; the template and example files are not overwritten.", file=sys.stderr)
        return 2
    report = out.with_name(out.stem + "_photos_not_imported.csv")
    if out.exists() and not args.overwrite:
        print(f"REFUSED: {out} already exists. Pass --overwrite to replace it, or choose another --out.", file=sys.stderr)
        return 2
    total, imported, skipped = convert(folder, out, report)
    print(f"Photos found: {total}; rows written to {out}: {imported}; NOT imported (see {report}): {skipped}")
    print("This is a DRAFT. type, name_on_signboard, side and the other columns are blank: fill them in, then run import_census.py on the file.")
    print("Positions are the phone's GPS fix where the photo was taken, which may be some metres from the facility itself.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
