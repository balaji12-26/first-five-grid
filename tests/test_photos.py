"""Tests for photos_to_census.py using SYNTHETIC images made here with known metadata. No real photos."""
from __future__ import annotations
import csv
import subprocess
import sys
from pathlib import Path

from PIL import ExifTags, Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import photos_to_census as P  # noqa: E402


def make_photo(path: Path, gps=None, when=None):
    """A plain grey 8x8 image. gps = ((deg, min, sec), 'N'/'S', (deg, min, sec), 'E'/'W')."""
    exif = Image.Exif()
    if when:
        exif.get_ifd(P.EXIF_IFD)[P.TAG_DATETIME_ORIGINAL] = when
    if gps:
        lat, lat_ref, lon, lon_ref = gps
        g = exif.get_ifd(P.GPS_IFD)
        g[ExifTags.GPS.GPSLatitudeRef], g[ExifTags.GPS.GPSLatitude] = lat_ref, lat
        g[ExifTags.GPS.GPSLongitudeRef], g[ExifTags.GPS.GPSLongitude] = lon_ref, lon
    Image.new("RGB", (8, 8), (128, 128, 128)).save(path, exif=exif)


def test_known_metadata_round_trip(tmp_path):
    photos = tmp_path / "photos"; photos.mkdir()
    # 12 deg 30' 36" N = 12.51; 45 deg 15' 18" E = 45.255 (arbitrary test values, not a survey position)
    make_photo(photos / "b_later.jpg", ((12.0, 30.0, 36.0), "N", (45.0, 15.0, 18.0), "E"), "2026:12:14 09:30:00")
    make_photo(photos / "a_earlier.jpg", ((10.0, 0.0, 0.0), "S", (20.0, 30.0, 0.0), "W"), "2026:12:14 09:00:05")
    make_photo(photos / "c_no_gps.jpg", None, "2026:12:14 09:45:00")
    make_photo(photos / "d_gps_no_time.jpg", ((1.0, 0.0, 0.0), "N", (2.0, 0.0, 0.0), "E"), None)
    Image.new("RGB", (8, 8)).save(photos / "e_no_metadata.png")
    (photos / "f_broken.jpg").write_bytes(b"this is not an image")
    (photos / "notes.txt").write_text("not a photo")
    out = tmp_path / "draft.csv"
    assert P.convert(photos, out, tmp_path / "report.csv") == (6, 3, 3)

    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert list(rows[0].keys()) == (ROOT / "census_template.csv").read_text().strip().split(",")
    assert [r["notes"] for r in rows] == ["photo: a_earlier.jpg", "photo: b_later.jpg", "photo: d_gps_no_time.jpg"]   # time order, untimed last
    assert [r["census_id"] for r in rows] == ["P001", "P002", "P003"]
    assert (rows[0]["time"], float(rows[0]["latitude"]), float(rows[0]["longitude"])) == ("2026-12-14 09:00:05", -10.0, -20.5)
    assert (rows[1]["time"], float(rows[1]["latitude"]), float(rows[1]["longitude"])) == ("2026-12-14 09:30:00", 12.51, 45.255)
    assert rows[2]["time"] == ""
    blank = [c for c in P.COLUMNS if c not in ("census_id", "time", "latitude", "longitude", "notes")]
    assert all(r[c] == "" for r in rows for c in blank)          # nothing is guessed

    report = {r["photo"]: r for r in csv.DictReader((tmp_path / "report.csv").open(encoding="utf-8"))}
    assert report["c_no_gps.jpg"]["status"] == "NOT IMPORTED" and "no GPS" in report["c_no_gps.jpg"]["reason"]
    assert report["c_no_gps.jpg"]["capture_time"] == "2026-12-14 09:45:00"
    assert report["e_no_metadata.png"]["status"] == "NOT IMPORTED" and report["f_broken.jpg"]["status"] == "NOT IMPORTED"
    assert report["d_gps_no_time.jpg"]["status"] == "imported with warning"
    assert "notes.txt" not in report


def test_existing_draft_is_not_overwritten(tmp_path):
    photos = tmp_path / "photos"; photos.mkdir()
    make_photo(photos / "a.jpg", ((1.0, 0.0, 0.0), "N", (2.0, 0.0, 0.0), "E"), "2026:12:14 10:00:00")
    out = tmp_path / "draft.csv"
    out.write_text("my edits")
    r = subprocess.run([sys.executable, str(ROOT / "photos_to_census.py"), str(photos), "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 2 and "REFUSED" in r.stderr and out.read_text() == "my edits"
    r = subprocess.run([sys.executable, str(ROOT / "photos_to_census.py"), str(photos), "--out", str(out), "--overwrite"], capture_output=True, text=True)
    assert r.returncode == 0 and out.read_text().startswith("census_id,")
