# First-Five Grid

A desk-built model of how much of National Highway 16 between Chilakaluripet and Vijayawada (Andhra Pradesh) could be reached within 5, 10 or 15 minutes from mapped roadside sites, with a map and a dispatch **simulation** on top.

Read every number here with four limits in mind:

- **Sites are unverified mapped candidates.** They are fuel stations and one toll plaza taken from brand locator pages. None has been visited. Nothing here shows a site is open, staffed, trained, willing or permitted to respond. A site counts as field-checked only when a census row says so.
- **Scenario times are assumptions,** not measurements.
- **The corridor is a modelled stretch** taken from an OSRM route. It is not official chainage.
- **Coverage means modelled reachability of points on a line.** It is not crash coverage, not a response time, and not an estimate of lives saved.

## 1. Theme and problem

- Theme 03, Emergency Care that Saves Crash Victims.
- Road users protected: crash victims on a rural national highway, chiefly two-wheeler riders and car occupants.
- Stretch studied: NH-16 from the Chilakaluripet bypass to Tadepalli, on the approach to Vijayawada.
- Question the kit answers: if people at existing roadside sites were asked to go to a crash, which parts of the highway could they reach within 5, 10 or 15 minutes, how many posts would be needed, and where are the gaps?
- What is not established: whether anyone at these sites can or will respond. `field_verification_only.csv` lists what only field work can settle (night staffing, first-aid kit, training, willingness, legal access, measured travel time, real alert response). Every item is still "Not completed".

## 2. Solution overview

- **Routing layer** (network): candidate sites and a 1 km sampling of both carriageways are sent to the public OSRM server, giving a road-network travel time from every main site to every sample point.
- **Coverage layer** (offline): for three assumed scenarios and three thresholds it reports the share of sample points within reach, the best set of 1 to 8 posts by exact enumeration (with greedy and evenly spaced placement for comparison), and every uncovered stretch longer than 2 km.
- **Map** (`outputs/map.html`): both carriageways with each sample point coloured covered or uncovered, switchable by scenario, threshold and number of posts; candidate sites; uncovered stretches; the Old NH16 Road section; crash reference pins drawn as approximate.
- **Dispatch demo** (same page): a **SIMULATION**. Clicking a sample point lists the three nearest main sites, shows a simulated alert with a 60-second acknowledgement window, reassigns on "no response", and keeps a downloadable event log. Nothing is sent to any person or service.
- **Field census import**: a template and an importer so a field pass can replace desk pins with checked ones.

## 3. How it works

1. `candidate_sites.csv` holds 16 mapped candidate sites; 14 are `main` and 2 (`S17`, `S02`) are `sensitivity_only` because their pins snapped to other roads.
2. `corridor_osrm.py build` geocodes the route ends with Nominatim, requests one OSRM route in each direction, checks the step refs and names, clips each route to the stretch between the points nearest S17 and S30, and samples a point every 1 km (76 per direction).
3. `corridor_osrm.py matrix` fetches OSRM table times from every main site to every sample point (under 100 coordinates per request, one second between requests).
4. Three scenario columns are derived, **all assumptions**:
   - car: OSRM car-profile road time plus an assumed 1-minute departure delay;
   - two-wheeler: OSRM road distance at an assumed 45 km/h average plus an assumed 3-minute delay;
   - two-wheeler sensitivity: OSRM road distance at an assumed 60 km/h plus an assumed 2-minute delay.
5. `segment_coverage.py` counts a sample point as covered when some site in the set has a scenario time at or below the threshold. "Exact" tries every combination of p sites; "greedy" adds the best next site one at a time; "evenly spaced" picks sites nearest equal intervals of the provisional `pos_km`. Ties are reported as ties.
6. `build_map.py` embeds the same matrix in one HTML page, so the page recomputes coverage itself and agrees with the tables.

**The modelled stretch.** The northern ~10 km of the modelled stretch lacks an NH16 ref in OpenStreetMap. It runs on the road named "Vijayawada - Mangalagiri Road - Old NH16 Road" and was accepted on the basis of the road name, site positions and the tender's chainage range, pending field confirmation. Sample points on it are flagged "named Old NH16 Road, no NH16 ref tag; alignment to be confirmed in the field on 14 Dec", and coverage is reported both for all points and for NH16-ref points only. The Service Road steps and U-turn produced by routing through the S30 pin are dropped, so the stretch ends where the Old NH16 Road step ends; S29 and S30 sit about 1.5 km beyond that end.

**Crash pins.** Six news-derived incidents are in `crash_demand_main.csv`. Only D01 and D06 are routed, both to approximate proxy pins (a settlement pin and a town-centre pin). D02, D03 and D04 have no pin, D06 has only the town-centre proxy, and none of the four was resolved. D05 is excluded from the main sample (its pin snapped to Guntur - Parchuru Road). Crash data is not part of the coverage result. Crash pins are entered only by the team after checking; no script chooses one.

## 4. Setup and run steps

**Python 3.12 or newer is required** (the versions pinned in `requirements.txt` need it; last run on Python 3.12.16). The macOS system Python 3.9 will not work: it cannot complete the TLS handshake with the public OSRM server.

```bash
git clone https://github.com/balaji12-26/first-five-grid.git
cd first-five-grid
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Rebuild every table and the map from the saved matrices (no network access):**

```bash
python reproduce.py
```

Then serve the map on this computer and open <http://localhost:8765/map.html> (stop the server with Ctrl+C):

```bash
python -m http.server 8765 --bind 127.0.0.1 --directory outputs
```

Do not open `outputs/map.html` by double-clicking it: OpenStreetMap's tile server refuses pages opened straight from disk, and "Access blocked" images appear behind the map. The data and the Leaflet library are inside the file; only the background tiles need a connection. Without one, the corridor, sites and coverage are drawn on a plain background.

**Run the tests:**

```bash
python -m pytest -q
```

**Coverage for another site list.** `segment_coverage.py --sites <file> --label <text>` writes its tables to `outputs/<label>/`. **A new site list needs a new OSRM table first, which is a network step:** new or moved sites have no travel times in the saved matrix, and the script refuses to run rather than reuse stale ones.

```bash
python import_census.py census_14dec.csv
python corridor_osrm.py matrix --sites candidate_sites_field.csv --matrix-out routing_output/corridor_travel_time_matrix_osrm_field.csv
python segment_coverage.py --sites candidate_sites_field.csv --matrix routing_output/corridor_travel_time_matrix_osrm_field.csv --label field_14dec
python build_map.py --sites candidate_sites_field.csv --matrix routing_output/corridor_travel_time_matrix_osrm_field.csv --label "field census 14 Dec"
```

**Field census.** Copy `census_template.csv`, fill one row per thing seen, and run `import_census.py` on it. To start from phone photos instead, run `python photos_to_census.py <photo folder> --out census_draft_14dec.csv`: it reads only the GPS position and capture time from each photo's metadata, fills in census_id, time, latitude, longitude and the photo filename (in `notes`), and leaves every other column blank for you. It never guesses type, name or side from the picture. Photos with no GPS data are listed in `<out>_photos_not_imported.csv`, not dropped silently, and an existing draft is not overwritten without `--overwrite`. HEIC photos must be exported as JPEG first. Allowed `type` values: fuel, dhaba, restaurant, police, toll, hospital, median_opening, km_stone. Allowed `side` values: towards_vijayawada, towards_chilakaluripet. `on_main_road_or_service_road` takes main_road or service_road; `open_when_passed` takes yes, no or unknown. Rows with errors are reported and listed in `census_import_report.csv`; they are never dropped silently. `census_EXAMPLE_not_real.csv` shows the format with made-up rows at 0.0, 0.0; no script reads it by default and the importer refuses it unless `--allow-example` and an explicit `--out-dir` are given.

**Network steps (only when new data is wanted).** These call public servers; if one rejects or rate-limits a request, stop and try later. Do not loop retries.

```bash
python run_osm_routing.py prepare
python run_osm_routing.py geocode-suggestions
python run_osm_routing.py fetch-sites
python run_osm_routing.py route-matrix
python corridor_osrm.py build
python corridor_osrm.py matrix
```

Do not use NHAI 1033, 108 or 112 for testing, and do not contact any site or emergency service from this kit.

## 5. Data and components list

Inputs:

| File | What it is |
|---|---|
| `candidate_sites.csv` | 16 mapped candidate sites with source link, confidence and notes; `model_use` is main or sensitivity_only |
| `crash_demand_main.csv` | 6 news-derived incidents; coordinates are approximate proxies or blank |
| `crash_demand_sensitivity.csv` | 6 further incidents kept for sensitivity only (undated or pre-2023) |
| `routing_point_overrides.csv` | the reviewed crash-pin file: pending, excluded or proxy status per incident |
| `geocode_queries.csv` | place-name queries used for suggestions only |
| `field_verification_only.csv` | what cannot be known from desk research; all "Not completed" |
| `round5_candidate_register.csv` | the Round-5 desk register as supplied: 54 rows (47 fuel, 5 restaurant, 1 dhaba, 1 toll), 27 with coordinates |
| `candidate_sites_merged.csv` | 60 unverified desk candidates built by `merge_desk_sites.py`; 42 main, 18 sensitivity_only |
| `candidate_sites_merged_visual.csv` | the merged list with S28 and S26 sensitivity_only (no station structure visible at the pin in imagery of unknown date): 40 main, 20 sensitivity_only; no record deleted |
| `evidence/` | the satellite-imagery inspection report (unchanged), `visual_observations.csv`, `site_visual_assessments.csv`, `spot_checks.csv` and `unverified_leads.csv` |
| `census_template.csv`, `census_EXAMPLE_not_real.csv` | field census template and a made-up example |

Scripts:

| Script | Network | Purpose |
|---|---|---|
| `run_osm_routing.py` | yes | geocode suggestions, OSM facility fetch, site-to-crash-pin OSRM matrix |
| `corridor_osrm.py` | yes | corridor geometry, 1 km sample points, site-to-sample-point OSRM matrix |
| `segment_coverage.py` | no | coverage tables for any site list and label |
| `compare_routed_placements.py` | no | placement comparison on the crash-pin matrix (pipeline check only) |
| `import_census.py` | no | validate and import a field census |
| `photos_to_census.py` | no | draft census CSV from the GPS position and capture time in phone photos |
| `merge_desk_sites.py` | no | merge `candidate_sites.csv`, the Round-5 register rows that have coordinates, and the OSM fuel and restaurant pins into `candidate_sites_merged.csv`, with provenance and a merge log |
| `southern_gap.py` | only with `--fetch` | OSRM routes from S28, S26, F001 and S17 to northbound sample points 0, 5, 10 and 14; where each joins the northbound carriageway; crossings used |
| `compare_imagery_routing.py` | no | sets the satellite-imagery observations in `evidence/` against the saved OSRM routing and lists open discrepancies |
| `record_demo.py` | map tiles only | records the seven demo clips of `outputs/map.html` at 1920x1080 and joins them into `deck_assets/demo_silent.mp4`; stops if the background tiles fail. Uses the installed Google Chrome, and ffmpeg if present, otherwise `mp4_tool.swift` on macOS |
| `build_deck.py` | no | builds an earlier draft of the deck, `pitch_deck_draft.pptx`, with the map screenshots in `deck_assets/`; the final `pitch_deck.pdf` was finished by hand |
| `build_idea_doc.py` | no | builds `idea_description.docx` |
| `review_osm_facilities.py` | no | OSM-mapped facilities near the modelled stretch and inside its uncovered gaps (leads for a field check) |
| `build_map.py` | no | `outputs/map.html` |
| `reproduce.py` | no (blocked) | rebuild all tables and the map, and compare with the saved run-5 tables |
| `tests/test_coverage.py`, `tests/test_photos.py` | no | arithmetic tests on a hand-made fixture, a reproduce check, and the photo reader on synthetic images |

Saved outputs (`routing_output/`): the corridor GeoJSON for each direction, `corridor_sample_points.csv`, `corridor_step_audit.csv`, `corridor_route_check.txt`, `corridor_site_offsets.csv`, `corridor_travel_time_matrix_osrm.csv`, `corridor_sample_snap_audit.csv`, the saved run-5 tables `segment_*.csv`, the crash-pin matrix `travel_time_matrix_osrm.csv` with its snap audit, pending and excluded lists, and `raw/` with every API response, timestamped. The `*_REJECTED_route` files record a route that was rejected before the Old NH16 Road steps were accepted.

**Phone tags are stripped from saved raw responses.** Any key containing phone, mobile, whatsapp, fax or telephone is deleted before a response is written to `routing_output/raw/`, no phone number is written to any CSV, and the census importer removes phone-like numbers from notes.

Rebuilt outputs (`outputs/`): `desk_baseline/` coverage tables, `crash_pin_pipeline_check/` (partial proxy-pin sample; a pipeline check, not a result), `osm_facility_review/` (OSM pins as leads for a field check), and `map.html`.

`vendor/leaflet-1.9.4/` holds the bundled map library with its licence and checksums.

## 6. Results (tests, conditions, numbers, failure cases)

### Desk baseline, 13 Dec 2026, unverified candidate sites

Conditions: public OSRM server, driving profile, OpenStreetMap road graph; 14 main sites (unverified mapped candidates); 152 sample points at 1 km spacing on a modelled stretch of 75.41 km northbound and 75.47 km southbound; 130 points on NH16-ref steps, 21 on the accepted Old NH16 Road section, 1 on an unnamed link. No sample point snapped more than 20 m. These are the run-5 figures, and `reproduce.py` rebuilds them byte for byte.

Coverage with all 14 main sites active (share of sample points within T):

| Scenario (assumption) | T (min) | All 152 points | NH16-ref points (130) | Northbound | Southbound |
|---|---|---|---|---|---|
| Car: OSRM car time + 1 min | 5 | 34.21% | 31.54% | 26.32% | 42.11% |
| Car: OSRM car time + 1 min | 10 | 82.89% | 80.00% | 75.00% | 90.79% |
| Car: OSRM car time + 1 min | 15 | 91.45% | 90.00% | 82.89% | 100.00% |
| Two-wheeler: 45 km/h + 3 min | 5 | 5.26% | 6.15% | 5.26% | 5.26% |
| Two-wheeler: 45 km/h + 3 min | 10 | 49.34% | 43.08% | 48.68% | 50.00% |
| Two-wheeler: 45 km/h + 3 min | 15 | 75.00% | 70.77% | 71.05% | 78.95% |
| Two-wheeler sensitivity: 60 km/h + 2 min | 5 | 24.34% | 20.00% | 21.05% | 27.63% |
| Two-wheeler sensitivity: 60 km/h + 2 min | 10 | 69.74% | 64.62% | 65.79% | 73.68% |
| Two-wheeler sensitivity: 60 km/h + 2 min | 15 | 87.50% | 85.38% | 80.26% | 94.74% |

Coverage by number of posts:

Car: OSRM car time + 1 min (exact / greedy / evenly spaced, % of all sample points):

| Posts | T = 5 | T = 10 | T = 15 |
|---|---|---|---|
| 1 | 6.6 / 6.6 / 4.0 | 22.4 / 22.4 / 20.4 | 38.2 / 38.2 / 35.5 |
| 2 | 13.2 / 13.2 / 9.9 | 40.8 / 40.8 / 33.5 | 72.4 / 72.4 / 71.0 |
| 3 | 18.4 / 18.4 / 7.9 | 56.6 / 56.6 / 46.7 | 88.2 / 86.2 / 74.3 |
| 4 | 22.4 / 22.4 / 7.9 | 71.7 / 71.7 / 54.0 | 91.5 / 89.5 / 84.9 |
| 5 | 25.7 / 25.7 / 19.1 | 78.3 / 78.3 / 70.4 | 91.5 / 91.5 / 88.2 |
| 6 | 28.9 / 28.9 / 24.3 | 81.6 / 81.6 / 75.0 | 91.5 / 91.5 / 88.2 |
| 7 | 30.9 / 30.9 / 19.7 | 82.9 / 82.9 / 75.0 | 91.5 / 91.5 / 88.2 |
| 8 | 32.9 / 32.9 / 21.7 | 82.9 / 82.9 / 72.4 | 91.5 / 91.5 / 88.2 |

Two-wheeler: 45 km/h + 3 min (exact / greedy / evenly spaced, % of all sample points):

| Posts | T = 5 | T = 10 | T = 15 |
|---|---|---|---|
| 1 | 2.0 / 2.0 / 0.0 | 7.9 / 7.9 / 5.9 | 16.4 / 16.4 / 15.8 |
| 2 | 3.3 / 3.3 / 2.6 | 15.8 / 15.8 / 13.2 | 32.2 / 32.2 / 28.3 |
| 3 | 4.6 / 4.6 / 0.0 | 23.0 / 23.0 / 15.8 | 48.0 / 48.0 / 43.4 |
| 4 | 5.3 / 5.3 / 0.7 | 28.9 / 28.9 / 21.1 | 62.5 / 58.5 / 57.2 |
| 5 | 5.3 / 5.3 / 2.6 | 34.2 / 34.2 / 30.3 | 69.7 / 65.8 / 63.8 |
| 6 | 5.3 / 5.3 / 4.0 | 39.5 / 39.5 / 36.8 | 73.7 / 70.4 / 69.1 |
| 7 | 5.3 / 5.3 / 2.6 | 44.7 / 44.7 / 34.9 | 74.3 / 74.3 / 69.7 |
| 8 | 5.3 / 5.3 / 2.0 | 47.4 / 47.4 / 34.2 | 75.0 / 75.0 / 67.8 |

Two-wheeler sensitivity: 60 km/h + 2 min (exact / greedy / evenly spaced, % of all sample points):

| Posts | T = 5 | T = 10 | T = 15 |
|---|---|---|---|
| 1 | 4.6 / 4.6 / 2.0 | 14.5 / 14.5 / 13.2 | 27.0 / 27.0 / 26.3 |
| 2 | 7.9 / 7.9 / 5.3 | 28.3 / 28.3 / 24.3 | 54.0 / 54.0 / 49.3 |
| 3 | 11.2 / 11.2 / 5.3 | 42.1 / 42.1 / 36.2 | 74.3 / 69.1 / 67.8 |
| 4 | 14.5 / 14.5 / 6.6 | 55.3 / 55.3 / 48.0 | 83.5 / 83.5 / 77.0 |
| 5 | 17.1 / 17.1 / 11.8 | 61.8 / 61.2 / 55.9 | 86.8 / 86.8 / 81.6 |
| 6 | 19.1 / 19.1 / 15.1 | 66.5 / 65.8 / 61.8 | 87.5 / 87.5 / 83.5 |
| 7 | 21.1 / 21.1 / 12.5 | 68.4 / 67.8 / 62.5 | 87.5 / 87.5 / 83.5 |
| 8 | 23.0 / 23.0 / 15.1 | 69.7 / 69.1 / 59.9 | 87.5 / 87.5 / 82.9 |

Exact and greedy placement tie in 62 of the 72 scenario, threshold and post-count cells; exact is higher in the other 10. The selected sets, and the same table for NH16-ref points only, are in `outputs/desk_baseline/segment_coverage_by_posts.csv`.

Uncovered stretches longer than 2 km with all main sites active, car scenario, T = 10 (all 55 rows for every scenario and threshold are in `outputs/desk_baseline/segment_uncovered_stretches.csv`):

| Direction | km along modelled stretch | Approx. length | Start | End |
|---|---|---|---|---|
| northbound | 0–14 | 15 km | 16.06539, 80.14010 | 16.15536, 80.20932 |
| northbound | 38–40 | 3 km | 16.27885, 80.38818 | 16.28075, 80.40599 |
| southbound | 41–43 | 3 km | 16.26818, 80.35741 | 16.25886, 80.34145 |
| southbound | 72–75 | 4 km | 16.09532, 80.14673 | 16.06952, 80.13990 |

The southern 12 to 15 km northbound, at the Chilakaluripet end, is uncovered in every scenario and threshold.

### Desk merged, 14 Dec 2026, unverified desk candidates

A second site list, `candidate_sites_merged.csv`, combines three desk sources: `candidate_sites.csv`, the Round-5 register rows that have coordinates, and the OSM fuel and restaurant pins within 500 m of the modelled stretch. **Every site in it is an unverified desk candidate**: a locator listing, a register row or an OSM pin. None has been visited. Records of the same type from different sources within 150 m are treated as one place; every merge is listed in `outputs/desk_merged/merge_log.csv`. A site more than 300 m from the modelled stretch is sensitivity_only, except S29 and S30, which are exempt (about 1.5 km beyond the northern end but on the same road). OSRM tables for all 60 sites were fetched on 14 Dec 2026 (`routing_output/corridor_travel_time_matrix_osrm_merged.csv`); no site snapped more than 150 m.

- 60 sites: 42 main, 18 sensitivity_only (S29 and S30 are exempt from the 300 m rule: beyond the northern end of the modelled stretch but on the same road). The 27 register rows without coordinates are in `outputs/desk_merged/round5_rows_without_coordinates.csv`; nothing was geocoded or guessed.
- Coverage tables are in `outputs/desk_merged/`, and the map has a site-set switch (desk baseline / desk merged). Every main site of the baseline is also a main site of the merged list.
- With 42 main sites the exact optimum is found by branch and bound instead of listing every combination (checked against full enumeration in the tests); the number of tied combinations is then not counted. In the merged file `pos_km` is each site's projected position along the northbound modelled stretch (not chainage), and the evenly spaced baseline uses it.
- **Southern end.** No merged site within 300 m of the stretch lies on the first 11 km northbound. F001 is a Jio-bp locator listing, not a verified or operating site; its listed coordinates are about 1.6 km from the modelled stretch, and S17's are about 1.2 km away, so both are sensitivity_only here. This is a gap in the coordinate-bearing desk inventory, not evidence that no facility exists there.

### The southern gap: northbound km 0 to 14 (unverified desk candidates)

Sixteen OSRM routes (S28, S26, F001, S17 to northbound sample points 0, 5, 10 and 14, fetched 14 Dec 2026) show why this stretch stays uncovered in every scenario. Files are in `outputs/southern_gap/`; the map shows the access points as a separate layer.

- The two main sites nearest the southern end, S28 (km 12.0) and S26 (km 15.4), are reached from the southbound carriageway. To get to a northbound point they drive 11 to 14 km south, cross at the junction near (16.0729, 80.1398), about km 0.8, and come back north. S28 to northbound point 10 is 21.4 km by road for 1.95 km in a straight line (16.3 minutes of OSRM road time).
- No route used any crossing between that junction and the two sites. Because OSRM returns the fastest route, this means its graph offers a car no quicker crossing between about km 0.8 and km 15.
- F001 (a Jio-bp locator listing, not a verified or operating site) and S17 join the northbound carriageway at about km 1.05, near (16.0748, 80.1395), and reach northbound points 5, 10 and 14 in about 6, 9 and 12 minutes of OSRM road time. Both are sensitivity_only because their listed coordinates are more than 1 km from the modelled stretch, so they do not count towards coverage.
- **What this cannot tell:** these are the joins and crossings 16 fastest car routes used. It is not a list of every crossing mapped in OpenStreetMap, and it says nothing about median openings, underpasses or service-road links that exist on the ground but are not mapped, or that a two-wheeler could use.

### Southern bypass: two independent desk checks

Two desk checks of the Chilakaluripet southern bypass were made on 14 Dec 2026. Neither is a field visit. Sites are unverified desk candidates.

**What the routing shows** (OSRM, `outputs/southern_gap/`)

- Southbound-side traffic reaches the northbound carriageway only through the junction at about km 0.8 of the modelled stretch; routes from S28 (km 12.0) and S26 (km 15.4) drive 11 to 14 km south to it and come back.
- No route used a crossing between about km 0.8 and km 15, so OSRM's graph offers a car no quicker one there.
- F001 and S17 join the northbound carriageway at about km 1.05.

**What the imagery shows** (`evidence/`; AI-assisted inspection of satellite imagery, spot-checked by a team member)

- A continuous central median along the inspected mainline, with no median opening observed.
- One interchange with loop and directional ramps, at about 16.0734, 80.1396 (NH-16 / NH-167A), which appears to serve both carriageways.
- Fourteen itemised grade-separated crossings with no visible ramps joining the mainline (the report's own summary says 13; the count is not reconciled), and four stream or canal bridges.
- An apparent Old NH-16 rejoin on the east side at about 16.1548, 80.2066, and an unpaved frontage strip near S28 whose tie-ins are unresolved.
- At the S28 and S26 pins, no station structure was visible in imagery of unknown date: each is a walled, cleared plot with a map label only. At the S17 pin, farmland with a map label. At F001, a constructed fuel station on Old NH-16, not on the bypass; F001 remains a locator listing, not a verified or operating site.
- A team member spot-checked four items on 14 Dec 2026 and all four agree with the report: S28, S26, the interchange (loop ramps present) and the crossing at 16.0908, 80.1445 (no ramps).
- One new unverified lead, Shiva Filling Station at about 16.1646, 80.2190, is recorded in `evidence/unverified_leads.csv` and is in no candidate list.

**Where they agree**

- The interchange seen in the imagery is the junction OSRM used: it is 93 m from access point A2, 156 m from A3 and 63 m from the point where routes left the southbound carriageway.
- No observed feature contradicts the routing result that no crossing was used between km 0.8 and km 15.
- S28 and S26 are on the east (southbound) side in both checks; F001 and S17 are on the old road, not the bypass, in both.

**Open discrepancies** (full list with distances in `outputs/southern_gap/imagery_vs_routing.txt`)

- The 13 versus 14 crossing count.
- Three itemised crossings and two bridges lie 150 to 800 m from the modelled stretch, so the report's approximate coordinates or the OSRM line is off there.
- OSRM snapped the S28 pin onto the mainline itself and starts its routes there; the imagery shows a walled plot behind a shoulder or barrier.
- OSRM merges S26's access road onto the southbound carriageway 0.46 km from the pin, at km 14.9; the imagery saw no opening at the pin and names the rejoin at km 13.7, about 1.2 km away, as the visible access.
- The Shiva Filling Station lead is 96 m from the S26 pin; whether they are the same business is unknown.

**Effect on coverage.** `candidate_sites_merged_visual.csv` moves S28 and S26 out of the main set (40 main sites). Tables are in `outputs/desk_merged_visual/`, and the map's site-set switch includes it. With them out, the southbound carriageway also loses coverage at the southern end: at T = 10 the car scenario leaves southbound km 70 to 75 uncovered as well as northbound km 0 to 14.

**Limits of the imagery evidence** (the report's sections 1 and 6)

- It covers the bypass from about 16.0726, 80.1394 to about 16.1638, 80.2186, roughly 16.5 km, in 13 zoomed sections plus close views of S28, S26, F001 and S17.
- The imagery capture date is not shown. The copyright year in the map footer is not a capture date. The inspection time (14 Dec 2026, about 7:26 PM IST) is not the imagery date either.
- No screenshots could be saved by the browser agent; the report is the only observation log.
- Two inspection gaps: about 190 m between the sections ending near 16.0940 and starting near 16.0958, and a partially obscured area around longitude 80.1710 to 80.1790. Small or obscured median breaks cannot be ruled out there.
- Still needing road-level or field verification: the exact imagery capture date; the two gaps; whether the unpaved frontage strip near S28 has legal, drivable entry and exit tie-ins; the exact ramps, U-turn bays, signage and one-way restrictions on the paved east-side service road near S26 and Edlapadu; the current physical status of S28, S26 and S17; current operation, hours, staffing and willingness at F001 and Shiva Filling Station; and whether any facility can actually reach either carriageway within the modelled time budget.
- It is not a field visit, not confirmation of current operation, and not validation of legal access. Proximity in imagery is not road access. Anything built since the imagery was captured would not appear.

### Tests

`python -m pytest -q`: 11 passed (14 Dec 2026).

- coverage percentages, exact, greedy and evenly spaced placement, inclusive threshold and uncovered-stretch rules on a tiny hand-made fixture (not real data);
- a case where exact placement beats greedy, and branch and bound against full enumeration;
- `reproduce.py`, run with the network blocked, matches the saved run-5 tables exactly and writes the map;
- the census importer refuses the example file;
- the photo reader returns the known position and time from synthetic images, reports photos without GPS, guesses nothing, and does not overwrite a draft.

The map page also recomputes all 72 exact-optimal coverage figures in the browser; all 72 matched the tables when checked on 14 Dec 2026, with the network blocked.

### OSM facility leads (14 Dec 2026)

From one Overpass facility response (OSM data as of 2026-12-14), compared with the saved modelled stretch. These are OpenStreetMap pins, not visited, and **leads for a field check only**; none has been added to `candidate_sites.csv`. An area with nothing mapped is not proof that nothing is there.

- 878 facilities in the bounding box: 440 hospital, 144 restaurant, 143 fuel, 74 fast_food, 36 cafe, 23 police, 10 services, 4 toll_booth, 4 rest_area.
- 66 within 500 m of the modelled stretch: 23 fuel, 22 restaurant, 9 hospital, 5 fast_food, 4 cafe, 2 toll_booth, 1 services. No police station is mapped within 500 m.
- 13 of the 66 are likely places already in `candidate_sites.csv`; 53 are not.
- Nothing is mapped within 500 m along the southern 15 km (the Chilakaluripet end) in either direction.
- In the stretches labelled here as the Guntur bypass gap, 7 distinct places are mapped that are not candidate sites: 4 fuel stations and 2 restaurants between northbound km 35 and 43, and 1 fuel station near km 47.

Per-gap lists with names, types and coordinates are in `outputs/osm_facility_review/facilities_in_gaps.csv`.

### Failure cases and open problems

- **No OSM centreline check.** The Overpass facility query succeeded once on 14 Dec 2026, but the road-ways query has failed on every attempt (13 and 14 Dec: one endpoint at capacity, the other with a server error). `fetch-sites` therefore never completed, its NH16 centreline and gap-fill code has never run on live data, and sites have not been checked against an OSM centreline. The facility review uses the saved facility response and the modelled stretch instead.
- **Northern alignment unconfirmed.** About 10 km has no NH16 ref in OpenStreetMap and is accepted pending the field check. An earlier route to Vijayawada city centre left the highway through Mangalagiri town and was rejected.
- **No crash-coverage result.** Three of six incidents have no pin, one is excluded, and the two routed pins are proxies. The crash-pin tables are a pipeline check only.
- **Site pins.** S17 and S02 snapped to other roads and are sensitivity_only. S26, S05 and S25 snapped to unnamed roads. S25 is about 280 m from the modelled stretch; S29 and S30 are about 1.5 km beyond its northern end.
- **Geocoding.** Nominatim returned nothing for six of the seven crash-location queries and nothing for "Kanaka Durga Varadhi, Vijayawada".
- **Environment.** The macOS system Python 3.9 cannot reach the OSRM server (TLS).
- **Map.** Background tiles need a connection; offline, the page shows the corridor, sites and coverage on a plain background with a small note.

### Field work: none carried out

No field visit, timed journey or site interview was carried out. These are limitations of the result, not pending results:

- **Sites:** none was visited. Whether any site exists as listed, is open, staffed, trained or willing to respond is not known. This includes S28, S26 and S17 (no station structure visible in imagery of unknown date), F001, the Shiva Filling Station lead, and the OSM facility leads in `outputs/osm_facility_review/`.
- **Travel times:** no journey was timed. All scenario times are assumptions applied to OSRM routes.
- **Road alignment:** the Old NH16 Road section was not confirmed on the ground, and sites were not checked against the OSM NH16 centreline because the Overpass road-ways query never succeeded.
- **Access:** the questions listed under "Southern bypass: two independent desk checks" were not answered.
- **Crash pins:** D02, D03, D04 and D06 were not resolved. Crash data is not part of the coverage result.

Next steps, none of them started: a field census of the sites with `census_template.csv`, timed runs to set beside the assumed times, a ground check of the alignment and the median on the southern bypass, and official crash or black-spot locations.

### Cost per post

About ₹12,000 per post in the first year: one shared first-aid kit, two trained responders and a year of upkeep. This is an indicative estimate from listed prices, not quotations; nothing has been bought and no one has been trained. The items, sources and exclusions are in [`evidence/cost_estimate_2026-12-15.md`](evidence/cost_estimate_2026-12-15.md).

## 7. Demo and pitch links

- Local demo: run `python reproduce.py`, then serve and open the map as shown in section 4.
- Demo video, no sound: `deck_assets/demo_silent.mp4` (116 s), made of `demo_clip_1.mp4` to `demo_clip_7.mp4`. Rebuild with `python record_demo.py`. The dispatch part is a SIMULATION.
- The recording enlarges on-screen text for readability; no numbers or labels differ from the map.
- Demo video with narration: <https://drive.google.com/file/d/1ERBEkcC_WEV-rV2FobfLzrPmsyopCBex/view?usp=sharing>
- Pitch deck: [`pitch_deck.pdf`](pitch_deck.pdf), finished by hand. `build_deck.py` produces the earlier draft, `pitch_deck_draft.pptx`.
- Idea description: [`idea_description.docx`](idea_description.docx).
- Narration: [`deck_assets/voiceover_script.md`](deck_assets/voiceover_script.md).
- Code repository: <https://github.com/balaji12-26/first-five-grid>.

## 8. Team roles

Team CityCoders, SRM-AP:

- Lakshmi Balaji Reddy Kamjula: Routing, Data Engineering & Optimisation
- Rishitha Kamjula: Research, Road safety and validation
- Venkata Chetan Reddy Kamjula: Application, Integration & Demonstration

## CREDITS

- Road data: © OpenStreetMap contributors, Open Database Licence (ODbL), <https://www.openstreetmap.org/copyright>.
- Routing: OSRM (Open Source Routing Machine), public demo server, <https://project-osrm.org/>.
- Geocoding: Nominatim, <https://nominatim.org/>.
- Map library: Leaflet 1.9.4, BSD 2-Clause License, © 2010-2023 Volodymyr Agafonkin and © 2010-2011 CloudMade, <https://leafletjs.com/>. Bundled in `vendor/leaflet-1.9.4/` (downloaded once from unpkg on 14 Dec 2026; licence text and checksums are in that folder) and embedded in `outputs/map.html`.
- Python libraries: pandas, NumPy, Requests, Pillow, Playwright, python-docx, python-pptx, pytest.

Candidate site pins come from the fuel companies' locator pages and one NHAI toll page:

- S17 HPCL Sri Joolaganty Oil Corporation (Boppudi): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-sri-joolaganty-oil-corporation-petrol-pump-boppudi-guntur-398955/Map>
- S26 HPCL Sri Sai Karthik Highway Energy (Jaggapuram): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-sri-sai-karthik-highway-energy-petrol-pump-jaggapuram-guntur-616844/Home>
- S14 HPCL V Seetharamaiah & Sons (Nadimpalem): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-mshsd-v-seetharamaiah-sons-petrol-pump-nadimpalem-guntur-406762/Map>
- S24 HPCL Yalamanchili Fuels (Chinakondrupadu): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-yalamanchili-fuels-petrol-pump-chinakondrupadu-guntur-425925/Home>
- S23 HPCL Highway Fuel Filling Station (Yanamadala): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-highway-fuel-filling-station-petrol-pump-yanamadala-guntur-410557/Home>
- S33 IndianOil Sree Sai Madhava Fuels (Ankireddypalem Y Junction): <https://locator.iocl.com/indianoil-sree-sai-madhava-fuels-petrol-pump-choutra-guntur-229886/Map>
- S12 HPCL Hima Petrol & Diesel Station (Budampadu): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-hima-petrol-diesel-station-petrol-pump-budampadu-guntur-410080/Map>
- S09 IndianOil M.R.S. Filling Station (Agathavarappadu): <https://locator.iocl.com/indianoil-m-r-s-filling-station-petrol-pump-pedakakani-guntur-229879/Home>
- S08 HPCL Sarma Service Station (Pedakakani): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-sarma-service-station-petrol-pump-pedakakani-guntur-404470/Map>
- S05 Kaza Toll Plaza: <https://tis.nhai.gov.in/TollInformation?TollPlazaID=228>
- S01 IndianOil Kdlow Acco (Chinakakani): <https://locator.iocl.com/indianoil-kdlow-acco-petrol-pump-chinakakani-guntur-229872/Home>
- S02 HPCL Kalyani Filling Station (Chinakakani): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-m-s-kalyani-filling-station-petrol-pump-chinakakani-guntur-404934/Contact-Us>
- S25 HPCL Venkatakanakadurgavinay Filling Station (Mangalagiri): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-venkatakanakadurgavinay-filling-station-petrol-pump-mangalagiri-guntur-406324/Map>
- S03 IndianOil Reliance Petroleums (Mangalagiri): <https://locator.iocl.com/indianoil-reliance-petroleums-petrol-pump-mangalagiri-guntur-230055/Contact-Us>
- S29 HPCL Gopu Filling Station (Tadepalli): <https://petrolpump.hpretail.in/hindustan-petroleum-corporation-limited-gopu-filling-station-petrol-pump-tadepalli-guntur-390519/Home>
- S30 IndianOil Lucky Enterprises (Tadepalli): <https://locator.iocl.com/indianoil-lucky-enterprises-petrol-pump-tadepalli-guntur-277241/Map>

Crash reports (news sources):

- D01, IANS via Mangalorean: <https://www.mangalorean.com/three-killed-in-road-accident-in-andhra-pradesh-2/>
- D02, Hans India / UNI / PTI: <https://www.thehansindia.com/andhra-pradesh/tragic-accident-claims-lives-of-five-students-in-palnadu-district-1028662>
- D03, NewsOnAir and other outlets: <https://newsonair.gov.in/seven-killed-five-injured-in-two-separate-road-accidents-in-andhra-pradesh>
- D03, link recorded in `routing_point_overrides.csv`: <https://newsonair.gov.in/seven-killed-five-injured-in-road-accidents-in-andhra-pradesh>
- D04, NewsMeter / Andhra Jyothy: <https://newsmeter.in/regional/andhra-pradesh/guntur-four-dead-after-two-lorries-catch-fire-after-collision-on-nh-near-boyapalem-770870>
- D04, link recorded in `routing_point_overrides.csv`: <https://www.andhrajyothy.com/2026/andhra-pradesh/guntur/palnadu-lorry-accident-boyapalem-yadlapadu-two-trucks-catch-fire-drivers-trapped-vvnp-1537801.html>
- D05, Sakshi Post / ETV Bharat / others: <https://m.sakshipost.com/news/andhrapradesh/traffic-dcp-s-daughter-dies-road-accident-481635>
- D06, NewsOnAir / India TV / NTV / others: <https://newsonair.gov.in/andhra-pradesh-6-killed-10-injured-in-road-accident-on-chilakaluripet-national-highway-in-palnadu/>
- D07 (sensitivity file), Sakshi Post / Telangana Today: <https://english.sakshi.com/news/crime/guntur-four-friends-killed-tragic-road-accident-near-prathipadu-159553>
- D08 (sensitivity file), Sakshi Telugu: <https://www.sakshi.com/telugu-news/guntur/2954250>
- D09 (sensitivity file), Sakshi Telugu: <https://www.sakshi.com/telugu-news/palnadu/2939134>
- D10 (sensitivity file), Hans India: <https://www.thehansindia.com/andhra-pradesh/four-killed-after-a-container-lorry-rammed-into-a-car-in-guntur-631302>
- D11 (sensitivity file), ANI via Business Standard: <https://www.business-standard.com/article/news-ani/andhra-pradesh-3-dead-4-injured-in-road-accident-119060700507_1.html>
- D12 (sensitivity file), Hans India / Sakshi: <https://www.thehansindia.com/andhra-pradesh/a-woman-died-actor-sudhakar-injured-in-road-accident-in-mangalagiri-524659>
