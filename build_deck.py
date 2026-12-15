#!/usr/bin/env python3
"""First-Five Grid: build pitch_deck_draft.pptx, the earlier draft of the deck. Local files only; no network calls.

The final deck, pitch_deck.pdf, was finished by hand and is not touched by this script.

  python build_deck.py

Ten 16:9 slides: one title and at most four short bullets each, plain light background, one accent colour, slide
numbers. Slides 3, 5 and 6 carry screenshots of our own outputs/map.html from deck_assets/ (the map's OpenStreetMap
attribution is visible in each). If a picture file is missing, a marked empty picture area with a caption is left
instead; no image is generated. Square-bracket placeholders are left exactly as written, to be filled by hand.
The source for each factual claim is in that slide's speaker notes.

After building, the script reopens the file and checks: ten slides, no text box taller than its box (measured with
the real font files where they are installed), title and bullet sizes, and that the pictures are placed.
"""
from __future__ import annotations
import sys
from pathlib import Path

from PIL import Image, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "deck_assets"

TITLE_FONT, BODY_FONT = "Georgia", "Tahoma"      # plain system fonts present on macOS and Windows
TITLE_PT, BULLET_PT, PICTURE_SLIDE_BULLET_PT, COVER_PT = 34, 22, 20, 40   # bullets beside a picture have a narrower column
INK, MUTED, ACCENT, PAPER, RULE = (RGBColor(*c) for c in ((0x1B, 0x1B, 0x1B), (0x6B, 0x6B, 0x6B), (0xA6, 0x3D, 0x1A), (0xFA, 0xF9, 0xF6), (0xD8, 0xD5, 0xCE)))
W, H = 13.333, 7.5
LEFT, RIGHT = 0.9, 0.9
LINE = 1.2            # line height as a multiple of font size, as PowerPoint lays out single spacing
BULLET_GAP_PT = 14
BULLET_INDENT_IN = 0.32

SLIDES = [
    {"title": "First-Five Grid: where should roadside first responders be?",
     "cover": ["Theme 03, Emergency Care that Saves Crash Victims", "[Team name, members, college]"],
     "notes": "Theme and track as given in the Road Safety Hackathon 2027 brief. Team details to be filled in by hand."},
    {"title": "The problem",
     "bullets": ["After a highway crash, the first trained help can be many minutes away",
                 "Nobody plans where responders are based; programmes count trainees, not reach",
                 "In 2024 there were 36.3 deaths for every 100 crashes, against 21.6 in 2005"],
     "notes": "Figures from the Road Safety Hackathon 2027 brief, CoERS, IIT Madras. These figures are not produced by this project; they are quoted from the brief."},
    {"title": "One stretch shows why distance misleads",
     "bullets": ["Chilakaluripet bypass, NH-16: a point 1.95 km away is 21.4 km by road",
                 "One interchange in about 14 km; 14 roads cross with no ramps"],
     "picture": ("slide3_southern_bypass_access_and_imagery_layers.png",
                 "outputs/map.html, southern bypass, with the access-point and imagery-observation layers on"),
     "notes": "OSRM routing on OpenStreetMap data, 13-14 Dec 2026; satellite imagery of unknown date, AI-assisted inspection spot-checked by a team member.\n\n"
              "Sources. 1.95 km and 21.4 km: outputs/southern_gap/routes_summary.csv, route from candidate S28 to northbound sample point 10 (straight line 1.95 km, OSRM road distance 21.39 km, "
              "16.3 minutes of OSRM road time). One interchange: outputs/southern_gap/crossings_used.csv and findings.txt (the only crossing any route used inside km 0-14 is at about km 0.8; "
              "routes from km 12 and km 15 drove past the whole length to reach it) and evidence/visual_observations.csv (one interchange at about 16.0734, 80.1396). "
              "14 roads: evidence/visual_inspection_2026-12-14.md itemises 14 grade-separated crossings with no visible ramps; the report's own summary says 13, and the count is not reconciled.\n\n"
              "Limits. S28 is an unverified desk candidate; no station structure was visible at its pin in imagery of unknown date. OSRM is a car-routing model on mapped roads. "
              "The imagery inspection covered about 16.5 km with two gaps and no saved screenshots. Neither check is a field visit.\n\n"
              "Picture: screenshot of our own outputs/map.html. Map data (c) OpenStreetMap contributors (ODbL)."},
    {"title": "Our solution",
     "bullets": ["Take every roadside facility as a possible responder post",
                 "Compute road travel time to each kilometre of each carriageway",
                 "Choose the posts that reach the most highway for a given budget",
                 "Show the stretches no post can reach"],
     "notes": "Method, from the repository. Candidate posts: candidate_sites_merged.csv (locator listings, a desk register and OpenStreetMap pins; all unverified). "
              "Travel times: OSRM tables from every site to a sample point every 1 km on both carriageways (corridor_osrm.py). "
              "Post choice: exact optimum for 1 to 8 posts, with greedy and evenly spaced placement for comparison (segment_coverage.py). "
              "Uncovered stretches: consecutive uncovered sample points longer than 2 km. Reach is modelled under assumed speeds; it is not a measured response time."},
    {"title": "The working tool",
     "bullets": ["Interactive map: scenario, time and post-count switches",
                 "Dispatch simulation: nearest three, reassign on no response, logged",
                 "Rebuilds from the repository with one command; automated tests pass"],
     "picture": ("slide5_full_map_with_controls.png", "outputs/map.html, full map with its controls"),
     "notes": "Sources. Map and dispatch simulation: outputs/map.html, built by build_map.py. The dispatch mode is a simulation only: nothing is sent to any person or service. "
              "One command: python reproduce.py rebuilds every table and the map from the saved routing data with network access blocked, and checks the result against the saved baseline tables. "
              "Tests: python -m pytest -q, 11 passed on 14 Dec 2026.\n\nPicture: screenshot of our own outputs/map.html. Map data (c) OpenStreetMap contributors (ODbL)."},
    {"title": "Results on 75 km of NH-16 (desk candidates, unverified)",
     "bullets": ["10 minutes by two-wheeler reaches 61% to 80% of the highway",
                 "Eight well-placed posts: 51% in 10 minutes, 82% in 15",
                 "Four optimised posts reach 29.6%; evenly spaced reach 19.7%",
                 "Northbound bypass, km 0-14: unreachable in every scenario"],
     "picture": ("slide6_coverage_two_wheeler45_10min_merged_visual.png",
                 "outputs/map.html, coverage view: two-wheeler 45 km/h, 10 minutes, site set \"desk merged visual\""),
     "notes": "40 main candidate sites; speeds of 45 and 60 km/h are assumptions; all sites unverified.\n\n"
              "Sources, all from outputs/desk_merged_visual/ (site list candidate_sites_merged_visual.csv, 152 sample points at 1 km on both carriageways). "
              "75 km: modelled stretch of 75.41 km northbound and 75.47 km southbound (routing_output/corridor_*.geojson). "
              "61% to 80%: segment_coverage_all_sites.csv at T = 10, all 40 main sites: 60.53% at an assumed 45 km/h plus 3 minutes, 79.61% at an assumed 60 km/h plus 2 minutes. "
              "Eight posts: segment_coverage_by_posts.csv, 45 km/h scenario, exact optimum for 8 posts: 50.66% at T = 10 and 81.58% at T = 15 (greedy placement gives the same two figures). "
              "Four posts: same file, T = 10: exact optimum 29.61%, greedy also 29.61%, evenly spaced 19.74%. "
              "Northbound km 0-14: segment_uncovered_stretches.csv lists an uncovered northbound stretch starting at km 0 and reaching at least km 14 in all nine scenario and threshold cells (5, 10 and 15 minutes).\n\n"
              "Limits. Percentages are the share of 1 km sample points on a modelled stretch reachable within the threshold. They are modelled reach under assumed speeds, not crash coverage, "
              "response times or lives saved. The stretch is an OSRM route, not official chainage; its northern 10 km has no NH16 reference tag in OpenStreetMap.\n\n"
              "Picture: screenshot of our own outputs/map.html. Map data (c) OpenStreetMap contributors (ODbL)."},
    {"title": "What is new",
     "bullets": ["Planning by reachability, not by headcount or equal quotas",
                 "Direction-aware: the side of the median a post is on changes the answer",
                 "Two independent checks agree on the gap: routing data and satellite imagery"],
     "notes": "Sources. Direction-aware: every result is computed per carriageway; on the southern bypass a site on the southbound side needs 21.4 km of road to reach a northbound point 1.95 km away "
              "(outputs/southern_gap/routes_summary.csv). Two checks: outputs/southern_gap/imagery_vs_routing.txt. The interchange seen in the imagery is 93 m and 156 m from the two points where OSRM routes "
              "joined the northbound carriageway, and no observed feature contradicts the routing result. Both are desk checks; the imagery is of unknown date and was inspected with AI assistance and spot-checked by a team member."},
    {"title": "Impact, and what we do not claim",
     "bullets": ["A meta-analysis links prehospital trauma systems in developing countries to a 25% lower risk of trauma death",
                 "We measure reach, not lives saved",
                 "Limits: sites unverified, speeds assumed, imagery undated, car routing only, [no field visit]"],
     "notes": "Systematic review and meta-analysis, PubMed ID 22743393. This figure comes from that published study, not from this project.\n\n"
              "Limits, from the repository README: candidate sites are unverified desk candidates; two-wheeler speeds and departure delays are assumptions; the satellite imagery has no capture date; "
              "travel times come from OSRM's car profile on OpenStreetMap roads."},
    {"title": "Adoption, cost and scale",
     "bullets": ["This corridor: NHAI and the toll operator, who already run the 1033 patrol",
                 "Other states: first-responder programmes such as Odisha's Rakshak",
                 "Free data and open-source software; works on any mapped highway",
                 "Per post: [kit, training, refresher: Rs ...]"],
     "notes": "Sources. Data and software: OpenStreetMap (ODbL), OSRM, Nominatim, Leaflet, Python; see CREDITS in the README. "
              "The statements about NHAI, the 1033 patrol and Odisha's Rakshak programme are the team's own and are not drawn from the project files; confirm them before presenting. "
              "No one from these organisations has been contacted by this project. Cost per post is to be filled in by hand."},
    {"title": "Stage and roadmap",
     "bullets": ["Today: working proof of concept",
                 "Next: field census of sites, timed runs, official black-spot locations",
                 "Then: a pilot with one operator, logging time to first aid",
                 "[Team roles]"],
     "notes": "Sources. Today: the repository rebuilds with python reproduce.py and its tests pass. Next: the field census template and importer (census_template.csv, import_census.py, photos_to_census.py) are ready; "
              "no field visit, timed run or official black-spot data exists in the project yet. The pilot is a plan, not something agreed with any operator."},
]


def font_file(name: str) -> str | None:
    for folder in ("/System/Library/Fonts/Supplemental", "/Library/Fonts", "C:/Windows/Fonts", "/usr/share/fonts/truetype/msttcorefonts"):
        for candidate in (f"{name}.ttf", f"{name.lower()}.ttf"):
            if (Path(folder) / candidate).exists():
                return str(Path(folder) / candidate)
    return None


def lines_needed(text: str, font_name: str, size_pt: float, width_pt: float) -> int:
    """How many lines the text needs at this width, measured with the real font (1 px = 1 pt)."""
    path = font_file(font_name)
    if path is None:
        return max(1, int(len(text) * size_pt * 0.56 / width_pt) + 1)  # cautious estimate when the font file is not installed
    font = ImageFont.truetype(path, int(round(size_pt * 10)))
    lines, cur = 1, ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if font.getlength(trial) / 10 <= width_pt:
            cur = trial
        else:
            lines += 1
            cur = word
    return lines


def text_height_pt(paragraphs: list[tuple[str, str, float, float]], width_in: float) -> float:
    """paragraphs: (text, font, size, space_after). Height of the laid-out text in points."""
    return sum(lines_needed(t, f, s, width_in * 72) * s * LINE + gap for t, f, s, gap in paragraphs)


def add_text(slide, x, y, w, h, paragraphs, anchor=MSO_ANCHOR.TOP):
    """paragraphs: list of dicts(text, font, size, color, bullet, space_after, align)."""
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for i, p in enumerate(paragraphs):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = p.get("align", PP_ALIGN.LEFT)
        para.space_after = Pt(p.get("space_after", 0))
        para.line_spacing = 1.0
        run = para.add_run()
        run.text = p["text"]
        run.font.name, run.font.size, run.font.color.rgb = p["font"], Pt(p["size"]), p.get("color", INK)
        if p.get("bullet"):
            ppr = para._p.get_or_add_pPr()
            ppr.set("marL", str(Inches(BULLET_INDENT_IN)))
            ppr.set("indent", str(-Inches(BULLET_INDENT_IN)))
            for tag, attrs in (("a:buClr", None), ("a:buFont", {"typeface": BODY_FONT}), ("a:buChar", {"char": "–"})):
                el = ppr.makeelement(qn(tag), attrs or {})
                if tag == "a:buClr":
                    clr = el.makeelement(qn("a:srgbClr"), {"val": str(ACCENT)})
                    el.append(clr)
                ppr.append(el)
    return box


def rect(slide, x, y, w, h, fill=None, line=None):
    shp = slide.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))  # 1 = rectangle
    shp.shadow.inherit = False
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid(); shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line; shp.line.width = Pt(0.75)
    return shp


def build(out_path: Path) -> list[str]:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    blank = prs.slide_layouts[6]
    report = []
    for n, spec in enumerate(SLIDES, start=1):
        slide = prs.slides.add_slide(blank)
        bg = slide.background.fill
        bg.solid(); bg.fore_color.rgb = PAPER
        full_w = W - LEFT - RIGHT
        if "cover" in spec:
            rect(slide, LEFT, 2.05, 0.7, 0.07, fill=ACCENT)
            add_text(slide, LEFT, 2.35, full_w, 1.75, [{"text": spec["title"], "font": TITLE_FONT, "size": COVER_PT}])
            add_text(slide, LEFT, 4.35, full_w, 0.5, [{"text": spec["cover"][0], "font": BODY_FONT, "size": 22, "color": ACCENT}])
            add_text(slide, LEFT, 5.15, full_w, 0.5, [{"text": spec["cover"][1], "font": BODY_FONT, "size": 20, "color": MUTED}])
        else:
            rect(slide, LEFT, 0.72, 0.7, 0.07, fill=ACCENT)
            add_text(slide, LEFT, 0.95, full_w, 1.2, [{"text": spec["title"], "font": TITLE_FONT, "size": TITLE_PT}])
            pic = spec.get("picture")
            text_w = 4.75 if pic else full_w
            add_text(slide, LEFT, 2.45, text_w, 4.2,
                     [{"text": b, "font": BODY_FONT, "size": PICTURE_SLIDE_BULLET_PT if pic else BULLET_PT, "bullet": True, "space_after": BULLET_GAP_PT}
                      for b in spec["bullets"]])
            if pic:
                px, py, pw, ph = 6.15, 2.45, 6.28, 3.94
                path = ASSETS / pic[0]
                if path.exists():
                    iw, ih = Image.open(path).size
                    scale = min(pw / iw, ph / ih)
                    w_in, h_in = iw * scale, ih * scale
                    slide.shapes.add_picture(str(path), Inches(px + (pw - w_in) / 2), Inches(py), Inches(w_in), Inches(h_in))
                    rect(slide, px + (pw - w_in) / 2, py, w_in, h_in, line=RULE)
                    caption = f"Screenshot of our own {pic[1]}. Map data © OpenStreetMap contributors."
                    add_text(slide, px, py + h_in + 0.08, pw, 0.5, [{"text": caption, "font": BODY_FONT, "size": 11, "color": MUTED}])
                    report.append(f"slide {n}: picture placed ({pic[0]})")
                else:
                    rect(slide, px, py, pw, ph, line=ACCENT)
                    add_text(slide, px + 0.3, py + 0.3, pw - 0.6, ph - 0.6,
                             [{"text": "PICTURE TO ADD", "font": BODY_FONT, "size": 14, "color": ACCENT, "space_after": 8},
                              {"text": f"Screenshot of {pic[1]}", "font": BODY_FONT, "size": 14, "color": MUTED}], anchor=MSO_ANCHOR.MIDDLE)
                    report.append(f"slide {n}: PLACEHOLDER left, picture file missing ({pic[0]})")
        add_text(slide, LEFT, H - 0.62, 4, 0.3, [{"text": "First-Five Grid", "font": BODY_FONT, "size": 11, "color": MUTED}])
        add_text(slide, W - RIGHT - 1.5, H - 0.62, 1.5, 0.3, [{"text": str(n), "font": BODY_FONT, "size": 11, "color": MUTED, "align": PP_ALIGN.RIGHT}])
        slide.notes_slide.notes_text_frame.text = spec["notes"]
    prs.save(out_path)
    return report


def check(out_path: Path) -> list[str]:
    """Reopen the saved file and check slide count, sizes, overflow and placeholders."""
    prs = Presentation(out_path)
    problems, n_pics = [], 0
    if len(prs.slides) != 10:
        problems.append(f"expected 10 slides, found {len(prs.slides)}")
    if abs(prs.slide_width / prs.slide_height - 16 / 9) > 0.001:
        problems.append("slide is not 16:9")
    for n, (slide, spec) in enumerate(zip(prs.slides, SLIDES), start=1):
        for shp in slide.shapes:
            if shp.shape_type == 13:
                n_pics += 1
            if not shp.has_text_frame or not shp.text_frame.text.strip():
                continue
            paras = []
            for p in shp.text_frame.paragraphs:
                if not p.runs:
                    continue
                r = p.runs[0]
                paras.append((p.text, r.font.name, r.font.size.pt, p.space_after.pt if p.space_after is not None else 0, bool(p._p.pPr is not None and p._p.pPr.get("marL"))))
            width_in = Emu(shp.width).inches
            need = sum(lines_needed(t, f, s, (width_in - (BULLET_INDENT_IN if bul else 0)) * 72) * s * LINE + gap for t, f, s, gap, bul in paras)
            have = Emu(shp.height).pt
            if need > have + 0.5:
                problems.append(f"slide {n}: text needs {need:.0f} pt but its box is {have:.0f} pt: {paras[0][0][:50]!r}")
            if Emu(shp.left + shp.width).inches > W + 0.001 or Emu(shp.top + shp.height).inches > H + 0.001:
                problems.append(f"slide {n}: a box runs off the slide: {paras[0][0][:40]!r}")
            for t, f, s, _, bul in paras:
                if bul and s < 20:
                    problems.append(f"slide {n}: bullet below 20 pt")
                if t == spec["title"] and s < 32:
                    problems.append(f"slide {n}: title below 32 pt")
        text = "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
        if spec["title"] not in text:
            problems.append(f"slide {n}: title text missing")
        for b in spec.get("bullets", []) + spec.get("cover", []):
            if b not in text:
                problems.append(f"slide {n}: text missing: {b[:40]!r}")
        if len(spec.get("bullets", [])) > 4:
            problems.append(f"slide {n}: more than four bullets")
        if not slide.has_notes_slide or not slide.notes_slide.notes_text_frame.text.strip():
            problems.append(f"slide {n}: no speaker notes")
    print(f"Reopened {out_path.name}: {len(prs.slides)} slides, {n_pics} pictures, "
          f"fonts measured with {'installed font files' if font_file(TITLE_FONT) and font_file(BODY_FONT) else 'an estimate (font files not installed)'}")
    return problems


def main() -> int:
    out = HERE / "pitch_deck_draft.pptx"      # the final deck, pitch_deck.pdf, was finished by hand
    for line in build(out):
        print(line)
    problems = check(out)
    for p in problems:
        print("PROBLEM:", p)
    print("No text overflows its box; all checks passed." if not problems else f"{len(problems)} problem(s) found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
