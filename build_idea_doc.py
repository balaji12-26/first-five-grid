#!/usr/bin/env python3
"""First-Five Grid: build idea_description.docx from the text below. Local files only; no network calls.

  python build_idea_doc.py

The title becomes the document title, each numbered line a subheading, lines starting with "- " a bullet list, and
every other block a paragraph. The wording is not changed; line breaks inside a paragraph are joined.
"""
from __future__ import annotations
import datetime
import re
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HERE = Path(__file__).resolve().parent
TEAM = "CityCoders"
MEMBERS = ["Lakshmi Balaji Reddy Kamjula", "Rishitha Kamjula", "Venkata Chetan Reddy Kamjula"]
COLLEGE = ""            # added to the team line when filled in
TEAM_LINE = f"{TEAM}: {', '.join(MEMBERS)}" + (f". {COLLEGE}" if COLLEGE else "")

TEXT = """First-Five Grid: planning where roadside first responders should be

Theme 03: Emergency Care that Saves Crash Victims
Team: TEAM_LINE

1. Theme
Theme 03, Emergency Care that Saves Crash Victims. Road users
protected: crash victims on a rural national highway, chiefly
two-wheeler riders and car occupants.

2. Problem definition
After a highway crash, the first trained help can be many minutes
away, and nobody plans where roadside first responders should be
based. Training programmes place people where volunteers happen to be,
not where the road leaves victims hardest to reach. The hackathon
brief records 36.3 deaths per 100 crashes in 2024, against 21.6 in
2005.

3. Road users and place
NH-16 between Chilakaluripet and Vijayawada, Andhra Pradesh, a
six-lane divided highway. A listing of NHAI tender
NHAI/RO-VJA/PIU-AMRTY/CV/2026 reports remedial work at 17
ministry-identified black spots and 42 accident locations between
km 355 and km 434.150. We modelled 75.4 km of this section, in both
directions.

4. Proposed solution
First-Five Grid is a planning tool. It takes mapped roadside
facilities (fuel stations, restaurants, a toll plaza) as possible
responder posts, computes road-network travel time from each to every
kilometre of each carriageway, and selects the posts that reach the
most highway within 5, 10 and 15 minutes for a given budget. It maps
the stretches that no post can reach. It also includes a simulated
dispatch flow: the three nearest posts are listed, the closest is
alerted, the alert is reassigned if there is no response, and every
step is logged.

5. Novelty compared with current practice
Current practice counts trainees; one state programme was reported to
plan an equal quota of 1,000 first responders per district. Our tool
plans by reachability on the real road network, direction by
direction. This catches what distance hides: on the Chilakaluripet
bypass, a point 1.95 km from a candidate site in a straight line is
21.4 km away by road, because our routing found one place to change
sides in about 14 km.

6. Road safety impact
Target outcome: a larger share of highway within 10 minutes of a
trained responder. It is measured as the percentage of
carriageway-kilometres reachable, and in a pilot as logged time to
first aid. The link to deaths rests on published research: a
systematic review and meta-analysis (PubMed ID 22743393) reported a
25% lower risk of dying from trauma where prehospital trauma systems
existed in developing countries. We do not claim lives saved.

7. Evidence
Road network and facilities come from OpenStreetMap; routing from
OSRM; candidate sites from fuel-company locator pages and map data
(60 records, 40 used). Satellite imagery of the southern bypass was
inspected with AI assistance and spot-checked by a team member.
Results, for unverified desk candidates:
- In 10 minutes, two-wheeler responders from all 40 posts reach 61% to
  80% of the highway, depending on assumed speed. In 5 minutes they
  reach 9% at the lower speed.
- Eight best-placed posts reach 51% in 10 minutes and 82% in 15.
- Four optimised posts reach 29.6% in 10 minutes; four evenly spaced
  posts reach 19.7%.
- The northbound bypass, km 0 to 14, is out of reach within 15 minutes
  in every scenario tested. Routing and imagery agree on the reason:
  one interchange, a continuous median, and 14 roads crossing without
  visible ramps.
Limits: no field visit, timed journey or site interview was carried
out. Sites are unverified listings, speeds are assumptions, the
imagery has no capture date, routing uses a car profile, and crash
locations are not part of the coverage result.

8. Feasibility
Possible deployer on this corridor: NHAI and the toll operator.
Elsewhere: state first-responder programmes. No operator has been
approached. Cost per post is about ₹12,000 in the first year, for one
shared first-aid kit, two trained responders and a year of upkeep. This
is an indicative estimate from listed prices, not quotations.
The tool itself runs on free data and open-source software and
rebuilds from the repository with one command."""


def blocks(text: str) -> list[tuple[str, str]]:
    """(kind, text) blocks: title, line, heading, bullet or paragraph."""
    out: list[tuple[str, str]] = []
    new = True
    for i, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line:
            new = True
        elif i == 0:
            out.append(("title", line))
        elif re.match(r"\d+\. ", line):
            out.append(("heading", line)); new = True
        elif line.startswith(("Theme 03: ", "Team: ")):
            out.append(("line", line))
        elif line.startswith("- "):
            out.append(("bullet", line[2:])); new = False
        elif new or line.startswith("Limits: "):
            out.append(("paragraph", line)); new = False
        else:
            out[-1] = (out[-1][0], out[-1][1] + " " + line)
    return out


def main() -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.3)
    sec.top_margin = sec.bottom_margin = Cm(2.0)
    for name, font, size, before, after in (("Normal", "Tahoma", 10.5, 0, 6), ("Title", "Georgia", 20, 0, 8), ("Heading 2", "Georgia", 13, 10, 3), ("List Bullet", "Tahoma", 10.5, 0, 3)):
        st = doc.styles[name]
        st.font.name, st.font.size = font, Pt(size)
        fonts = st.element.get_or_add_rPr().get_or_add_rFonts()
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            fonts.attrib.pop(qn(a), None)
        for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fonts.set(qn(a), font)
        st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(before), Pt(after)
        st.font.color.rgb = RGBColor(0xA6, 0x3D, 0x1A) if name == "Heading 2" else RGBColor(0x1B, 0x1B, 0x1B)
    style = {"title": "Title", "heading": "Heading 2", "bullet": "List Bullet", "line": "Normal", "paragraph": "Normal"}
    for kind, text in blocks(TEXT.replace("TEAM_LINE", TEAM_LINE)):
        doc.add_paragraph(text, style=style[kind])
    p = doc.core_properties
    p.title, p.author, p.last_modified_by, p.comments = TEXT.splitlines()[0], TEAM, TEAM, ""
    p.created = p.modified = datetime.datetime(2026, 12, 15)
    out = HERE / "idea_description.docx"
    doc.save(out)
    got = " ".join(" ".join(x.text for x in Document(out).paragraphs).split())
    want = " ".join(re.sub(r"(?m)^- ", "", TEXT.replace("TEAM_LINE", TEAM_LINE)).split())
    if got != want:
        raise SystemExit("The document's wording differs from the source text.")
    print(f"Wrote {out.name}: {len(got.split())} words, wording identical to the source text.")


if __name__ == "__main__":
    main()
