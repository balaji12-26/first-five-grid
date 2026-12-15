#!/usr/bin/env python3
"""First-Five Grid: record the demo clips of outputs/map.html with Playwright (1920x1080, no sound).

  python record_demo.py                 # all seven clips, then deck_assets/demo_silent.mp4
  python record_demo.py --clips 3 5     # only these clips; the joined file is rebuilt if all seven exist
  python record_demo.py --frames DIR    # also save one frame from the middle of each finished clip

NETWORK: the page is served from this machine, but its background tiles come from OpenStreetMap. If the tiles are
refused or fail to load, the script stops and says so. No clip is recorded over a blank map.

The page is recorded as it is, with three changes made only in the recording browser: a drawn pointer, larger text in
the side panel, pop-ups, attribution and caveat line so they are readable on video, and the demo speed of the dispatch
simulation set to real time. No data, number or label is changed. The dispatch mode is a SIMULATION.

Playwright writes WebM. Converting to MP4 uses ffmpeg if it is on the PATH. On a Mac without ffmpeg it uses
Playwright's own bundled decoder and mp4_tool.swift (macOS AVFoundation; needs the Xcode command line tools).
"""
from __future__ import annotations
import argparse
import functools
import http.server
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE / "deck_assets"
W, H, FPS = 1920, 1080, 25
DURATIONS = {1: 18, 2: 18, 3: 20, 4: 14, 5: 18, 6: 16, 7: 12}
LEAD_S, TAIL_S = 1.0, 1.2          # still margins around each clip, cut off afterwards

CSS = """
#app { grid-template-columns: 520px 1fr !important; }
#side { zoom: 1.42; }
#caveat { font-size: 22px !important; padding: 10px 18px !important; }
#simbar { font-size: 20px !important; }
.leaflet-control-attribution { font-size: 16px !important; padding: 3px 8px !important; }
.leaflet-control-layers { font-size: 17px !important; }
.leaflet-control-layers label { margin: 5px 0 !important; }
.leaflet-popup-content { font-size: 17px !important; line-height: 1.4 !important; }
.leaflet-tooltip { font-size: 15px !important; }
#demo-pointer { position: fixed; left: 0; top: 0; width: 34px; height: 34px; margin: -17px 0 0 -17px; border-radius: 50%; z-index: 99999;
  background: rgba(255, 196, 0, .55); border: 3px solid #1b1b1b; box-shadow: 0 0 0 2px #fff; pointer-events: none; }
.demo-ripple { position: fixed; width: 34px; height: 34px; margin: -17px 0 0 -17px; border-radius: 50%; border: 5px solid #d9480f; z-index: 99998;
  pointer-events: none; animation: demo-ripple .6s ease-out forwards; }
@keyframes demo-ripple { to { transform: scale(2.6); opacity: 0; } }
"""
POINTER_JS = """
() => {
  const p = document.createElement('div'); p.id = 'demo-pointer'; document.body.appendChild(p);
  window.addEventListener('mousemove', e => { p.style.transform = `translate(${e.clientX}px, ${e.clientY}px)`; }, true);
  window.demoRipple = (x, y) => { const r = document.createElement('div'); r.className = 'demo-ripple'; r.style.left = x + 'px'; r.style.top = y + 'px';
    document.body.appendChild(r); setTimeout(() => r.remove(), 700); };
}
"""
TILES_READY = """() => { const t = [...document.querySelectorAll('img.leaflet-tile')];
  return t.length > 0 && t.every(x => x.classList.contains('leaflet-tile-loaded')) && !document.querySelector('.tile-note'); }"""

SOUTH = ([16.0660, 80.1420], 14)              # southern end of the bypass
BYPASS = ([16.1120, 80.1830], 13)             # whole bypass, northbound km 0 to 15, clear of the layer box
NORTHWARD = [[16.0900, 80.1460], [16.1140, 80.1520], [16.1400, 80.1650], [16.1530, 80.1980]]
POPUP_SITES = ["S08", "S33", "S14"]         # north to south: each pop-up opens upwards, so it never covers the next pin
DISPATCH_POINT = ("northbound", 33)


class Stop(RuntimeError):
    pass


class Clip:
    def __init__(self, page, number: int, problems: list[str]):
        self.page, self.n, self.problems = page, number, problems
        self.x, self.y = W * 0.62, H * 0.55
        self.t0 = 0.0

    # --- timing
    def until(self, t: float) -> None:
        left = self.t0 + t - time.monotonic()
        if left > 0:
            self.page.wait_for_timeout(left * 1000)
        elif left < -0.35:
            self.problems.append(f"clip {self.n}: running {-left:.1f} s late at {t:.1f} s")

    # --- pointer
    def move(self, x: float, y: float, seconds: float = 0.9) -> None:
        x0, y0, start = self.x, self.y, time.monotonic()
        while True:
            k = min(1.0, (time.monotonic() - start) / seconds)
            e = 0.5 - 0.5 * math.cos(math.pi * k)
            self.page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e)
            if k >= 1:
                break
            self.page.wait_for_timeout(12)
        self.x, self.y = x, y

    def center(self, selector: str) -> tuple[float, float]:
        box = self.page.locator(selector).first.bounding_box() if self.page.locator(selector).count() else None
        if not box or box["y"] < 0 or box["y"] + box["height"] > H:
            raise Stop(f"clip {self.n}: control {selector!r} was not found on screen")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def ripple(self) -> None:
        self.page.evaluate("([x, y]) => demoRipple(x, y)", [self.x, self.y])

    def click(self, selector: str, seconds: float = 0.9) -> None:
        self.move(*self.center(selector), seconds)
        self.page.wait_for_timeout(180)
        self.ripple()
        self.page.mouse.click(self.x, self.y)

    def choose(self, selector: str, value: str, ripple: bool = True) -> None:
        """Change a drop-down under the pointer. (The browser's native list is not drawn in recordings.)"""
        if ripple:
            self.ripple()
        self.page.select_option(selector, value)

    # --- map
    def js(self, code: str, arg=None):
        return self.page.evaluate(code, arg)

    def view(self, center, zoom) -> None:
        self.js("([c, z]) => { map.setView(c, z, { animate: false }); }", [center, zoom])
        self.tiles()

    def overview(self, animate: float = 0) -> None:
        self.js("""d => { const b = L.latLngBounds(allLatLng), o = { paddingTopLeft: [60, 60], paddingBottomRight: [450, 60] };   // clear of the layer box
            d ? map.flyToBounds(b, Object.assign({ duration: d, easeLinearity: .3 }, o)) : map.fitBounds(b, Object.assign({ animate: false }, o)); }""", animate)
        if not animate:
            self.tiles()

    def fly(self, center, zoom, seconds: float) -> None:
        self.js("([c, z, d]) => { map.flyTo(c, z, { duration: d, easeLinearity: .3 }); }", [center, zoom, seconds])

    def pan(self, center, seconds: float) -> None:
        self.js("([c, d]) => { map.panTo(c, { animate: true, duration: d, easeLinearity: 1 }); }", [center, seconds])

    def tiles(self) -> None:
        try:
            self.page.wait_for_function(TILES_READY, timeout=30000)
        except PlaywrightError as exc:
            raise Stop(f"clip {self.n}: the background map tiles did not load within 30 s") from exc

    def point_xy(self, lat: float, lon: float) -> tuple[float, float]:
        return tuple(self.js("""([a, b]) => { const p = map.latLngToContainerPoint([a, b]), r = map.getContainer().getBoundingClientRect();
            return [r.left + p.x, r.top + p.y]; }""", [lat, lon]))

    def observations(self, on: bool) -> None:
        self.js("on => { on ? obsGroup.addTo(map) : obsGroup.remove(); }", on)

    def expect(self, what: str, ok: bool) -> None:
        if not ok:
            self.problems.append(f"clip {self.n}: {what}")


# ---------- the seven clips: prepare_N runs before the clip, act_N is what is seen ----------
def prepare_1(c: Clip) -> None:
    # Leaflet draws lines only a little beyond the visible edge and redraws them when a pan ends, so a long pan could
    # outrun the red line. Draw further out, and watch the drawn area during the clip.
    c.js("""() => { map._renderer.options.padding = 0.8; map.fire('moveend'); window.lineCut = 0;
        map.on('move', () => { if (map._animatingZoom || map._flyToFrame) return;
          const b = map._renderer._bounds, s = map.containerPointToLayerPoint([0, 0]), z = map.getSize();
          if (b && (s.x < b.min.x || s.y < b.min.y || s.x + z.x > b.max.x || s.y + z.y > b.max.y)) window.lineCut++; }); }""")
    for p in NORTHWARD:
        c.view(p, 14)
    c.view(BYPASS[0], 12)
    c.view(SOUTH[0], 13)
    c.view(*SOUTH)
    c.overview()


def act_1(c: Clip) -> None:
    c.expect("the access-point and imagery layers are not both on", c.js("() => map.hasLayer(accessGroup) && map.hasLayer(obsGroup)"))
    labels = c.page.locator(".leaflet-control-layers-overlays label")
    for k, text in enumerate(("Southern-gap access points", "Imagery observations")):
        b = labels.filter(has_text=text).first.bounding_box()
        c.move(b["x"] + 14, b["y"] + b["height"] / 2, 0.8 if k == 0 else 0.4)
        c.page.wait_for_timeout(250)
    c.until(2.4)
    c.fly(*SOUTH, 2.8)
    c.move(W * 0.80, H * 0.62, 1.2)
    c.until(6.2)
    c.js("() => { window.lineCut = 0; }")
    for k, p in enumerate(NORTHWARD):
        c.pan(p, 2.6)
        c.until(6.2 + 2.65 * (k + 1))
    cut = c.js("() => window.lineCut")
    c.expect(f"the red line was cut off during the pan ({cut} times)", cut == 0)
    c.expect("the map did not end at the northern end of the bypass", abs(c.js("() => map.getCenter().lat") - NORTHWARD[-1][0]) < 0.01)


def prepare_2(c: Clip) -> None:
    c.observations(False)
    c.overview()
    c.view(BYPASS[0], 12)
    c.view(*BYPASS)


def act_2(c: Clip) -> None:
    c.until(0.8)
    c.overview(animate=2.8)
    c.until(4.6)
    for k, sid in enumerate(POPUP_SITES):
        s = c.js("id => { const s = SET().sites.find(x => x.id === id); return s ? [s.lat, s.lon] : null; }", sid)
        if not s:
            raise Stop(f"clip 2: site {sid} is not in this site set")
        c.move(*c.point_xy(*s), 1.0)
        c.page.wait_for_timeout(150)
        c.ripple()
        c.page.mouse.click(c.x, c.y)
        c.page.wait_for_timeout(700)
        text = c.js("() => [...document.querySelectorAll('.leaflet-popup-content')].map(x => x.textContent).join(' | ')")
        c.expect(f"the pop-up for {sid} did not open (saw {text[:60]!r})", text.startswith(sid + " "))
        c.until(4.6 + 4.4 * (k + 1))


def prepare_3(c: Clip) -> None:
    c.observations(False)
    c.overview()


def act_3(c: Clip) -> None:
    c.until(1.8)
    c.move(*c.center("#thr"), 1.1)
    seen = [c.js("() => document.getElementById('cov-pct').textContent")]
    for t, value in ((3.4, "5"), (8.4, "15"), (13.4, "10")):
        c.until(t)
        c.choose("#thr", value)
        c.move(*c.center("#cov-pct"), 0.9)
        seen.append(c.js("() => document.getElementById('cov-pct').textContent"))
        c.until(t + 3.9)
        if value != "10":
            c.move(*c.center("#thr"), 0.8)
    c.expect(f"unexpected coverage sequence {seen}", len(set(seen[:3])) == 3 and seen[0] == seen[3])


def prepare_4(c: Clip) -> None:
    c.observations(False)
    c.overview()
    c.move(*c.center("#thr"), 0.2)


POST_STEPS = [(1, 1.0), (2, 2.0), (3, 3.0), (4, 4.0), (5, 12.5), (6, 12.85), (7, 13.2), (8, 13.55)]     # four posts held for the voiceover


def act_4(c: Clip) -> None:
    c.move(*c.center("#posts"), 0.7)
    seen = []
    for p, t in POST_STEPS:
        c.until(t)
        c.choose("#posts", str(p))
        seen.append(float(c.js("() => document.getElementById('cov-pct').textContent").rstrip("%")))
        if p == 4:
            # Same words and number as the page, shown as large as the main figure while the step is held.
            before = c.js("() => document.getElementById('set-box').textContent")
            even = c.js("""() => { const d = [...document.querySelectorAll('#set-box .muted')].find(x => x.textContent.includes('evenly spaced'));
                const m = d && d.innerHTML.match(/evenly spaced [0-9.]+%/); if (!m) return null;
                d.innerHTML = d.innerHTML.replace(m[0], "<span id='demo-even' class='big' style='display:block;color:var(--ink);margin:4px 0'>" + m[0] + "</span>"); return m[0]; }""")
            c.expect("the evenly spaced figure was not found", bool(even))
            c.expect("enlarging the evenly spaced figure changed the text", before == c.js("() => document.getElementById('set-box').textContent"))
            for selector, start in (("#cov-pct", 5.2), ("#demo-even", 9.0)):
                c.until(start)
                r = c.js("""q => { const n = document.createRange(); n.selectNodeContents(document.querySelector(q)); const b = n.getBoundingClientRect(); return [b.right, b.top + b.height / 2]; }""", selector)
                c.move(r[0] + 40, r[1], 0.9)           # beside the figure, never over it
            c.until(11.5)
            c.move(*c.center("#posts"), 0.8)
    c.expect(f"coverage did not rise with each post {seen}", seen == sorted(seen) and len(set(seen)) == 8)


def prepare_5(c: Clip) -> None:
    c.observations(False)
    c.js("() => { document.getElementById('speed').value = '1'; }")     # real time, so the second alert does not time out on camera
    p = c.js("([d, i]) => { const p = D.dirs[d].points[i]; return [p.lat, p.lon]; }", list(DISPATCH_POINT))
    c.view([p[0] + 0.012, p[1] + 0.015], 12)


def act_5(c: Clip) -> None:
    c.until(0.6)
    c.click("#tab-dispatch", 1.0)
    c.page.wait_for_timeout(700)
    p = c.js("([d, i]) => { const p = D.dirs[d].points[i]; return [p.lat, p.lon]; }", list(DISPATCH_POINT))
    c.move(*c.point_xy(*p), 1.2)
    c.page.wait_for_timeout(250)
    c.ripple()
    c.page.mouse.click(c.x, c.y)
    c.page.wait_for_timeout(300)
    first = c.js("() => sim.incident ? sim.incident.cands.map(x => x.id + ':' + x.state) : null")
    c.expect(f"the simulated incident did not list three posts ({first})", bool(first) and len(first) == 3)
    c.until(7.6)
    c.click("#b-no", 1.1)
    c.page.wait_for_timeout(300)
    after = c.js("() => sim.incident.cands.map(x => x.state)")
    c.expect(f"the alert was not reassigned ({after})", after[:2] == ["marked no response", "alerted"])
    c.until(12.2)
    c.move(300, 760, 0.8)
    for _ in range(40):
        c.page.mouse.wheel(0, 18)
        c.page.wait_for_timeout(60)
    c.expect("the event log is not on screen at the end", c.js("() => { const r = document.getElementById('log').getBoundingClientRect(); return r.top < innerHeight - 200; }"))


def prepare_6(c: Clip) -> None:
    c.observations(False)
    c.view(*BYPASS)
    c.view(BYPASS[0], 12)
    c.overview()
    c.js("() => setMode('dispatch')")
    c.page.wait_for_timeout(200)
    c.tiles()


def act_6(c: Clip) -> None:
    c.until(0.4)
    c.click("#tab-coverage", 0.9)
    c.page.wait_for_timeout(350)
    c.fly(*BYPASS, 2.2)
    c.until(4.2)
    gaps = "() => [...document.querySelectorAll('#gaps li')].map(x => x.textContent).filter(x => x.startsWith('northbound km 0')).length"
    c.expect("no uncovered northbound stretch from km 0 (two-wheeler)", c.js(gaps) == 1)
    c.until(8.2)
    c.move(*c.center("#scen"), 0.9)
    c.until(9.3)
    c.choose("#scen", "car")
    c.expect("no uncovered northbound stretch from km 0 (car)", c.js(gaps) == 1)
    c.until(12.5)
    c.choose("#scen", "tw45")


def prepare_7(c: Clip) -> None:
    c.observations(False)
    c.overview()


def act_7(c: Clip) -> None:
    b = c.page.locator("#caveat").bounding_box()
    y = b["y"] + b["height"] + 24 if b["y"] < H / 2 else b["y"] - 24          # beside the line, never over it
    c.expect("the caveat line is not fully on screen", b["y"] >= 0 and b["y"] + b["height"] <= H and b["x"] + b["width"] <= W + 1)
    c.move(b["x"] + 30, y, 1.4)
    c.until(2.0)
    c.move(b["x"] + min(b["width"] - 60, 1540), y, 8.0)


CLIPS = {n: (globals()[f"prepare_{n}"], globals()[f"act_{n}"]) for n in DURATIONS}


# ---------- recording ----------
def serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE / "outputs")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://localhost:{srv.server_address[1]}/map.html"


def record(browser, url: str, n: int, tmp: Path, problems: list[str]) -> tuple[Path, float]:
    """Record one clip. Returns the WebM file and the second at which the clip proper starts."""
    ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir=str(tmp / f"webm{n}"), record_video_size={"width": W, "height": H})
    page = ctx.new_page()
    opened = time.monotonic()
    bad_tiles: list[str] = []

    def on_response(r):
        if "tile.openstreetmap.org" in r.url and (r.status >= 400 or r.headers.get("x-blocked")):
            bad_tiles.append(f"HTTP {r.status} {r.headers.get('x-blocked', '')}".strip())

    def on_failed(r):
        if "tile.openstreetmap.org" in r.url and "ERR_ABORTED" not in (r.failure or ""):     # aborted = scrolled out of view
            bad_tiles.append(r.failure or "request failed")
    page.on("response", on_response)
    page.on("requestfailed", on_failed)
    page.on("pageerror", lambda e: problems.append(f"clip {n}: page error {e}"))
    c = Clip(page, n, problems)
    try:
        page.goto(url)
        page.add_style_tag(content=CSS)
        page.evaluate(POINTER_JS)
        merged = page.evaluate("() => [...document.getElementById('siteset').options].find(o => o.text.startsWith('desk merged visual'))?.value ?? null")
        if merged is None:
            raise Stop(f"clip {n}: site set 'desk merged visual' is not in the map")
        page.select_option("#siteset", merged)
        page.select_option("#scen", "tw45")
        page.select_option("#thr", "10")
        page.evaluate("() => map.invalidateSize({ animate: false })")
        prepare, act = CLIPS[n]
        prepare(c)
        c.tiles()
        if bad_tiles:
            raise Stop(f"clip {n}: background tiles were refused: {bad_tiles[0]}")
        c.move(c.x, c.y, 0.05)
        page.wait_for_timeout(LEAD_S * 1000)
        c.t0 = time.monotonic()
        act(c)
        c.until(DURATIONS[n])
        c.expect("the attribution line is not visible", page.evaluate("""() => { const r = document.querySelector('.leaflet-control-attribution').getBoundingClientRect();
            const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return r.width > 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight && !!e && !!e.closest('.leaflet-control-attribution'); }"""))
        page.wait_for_timeout(TAIL_S * 1000)
        if bad_tiles:
            raise Stop(f"clip {n}: background tiles failed while recording: {bad_tiles[0]}")
    finally:
        ctx.close()
    return Path(page.video.path()), c.t0 - opened


# ---------- conversion ----------
class Converter:
    def __init__(self, tmp: Path):
        self.tmp, self.ffmpeg, self.ffprobe = tmp, shutil.which("ffmpeg"), shutil.which("ffprobe")
        if self.ffmpeg and self.ffprobe:
            self.how = "ffmpeg"
            return
        found = sorted(Path.home().glob("Library/Caches/ms-playwright/ffmpeg-*/ffmpeg-mac"))
        if sys.platform != "darwin" or not found or not shutil.which("swiftc"):
            raise Stop("ffmpeg is not installed, and the macOS fallback (Playwright's decoder plus swiftc) is not available. Install ffmpeg, then rerun.")
        self.how, self.decoder, self.tool = "macOS AVFoundation (ffmpeg is not installed)", str(found[-1]), tmp / "mp4_tool"
        subprocess.run(["swiftc", "-O", str(HERE / "mp4_tool.swift"), "-o", str(self.tool)], check=True, capture_output=True)

    def convert(self, webm: Path, start: float, seconds: float, out: Path) -> None:
        if self.how == "ffmpeg":
            subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-i", str(webm), "-ss", f"{start:.3f}", "-t", str(seconds), "-r", str(FPS), "-an",
                            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], check=True)
            return
        frames = self.tmp / f"frames_{out.stem}"
        frames.mkdir()
        subprocess.run([self.decoder, "-loglevel", "error", "-i", str(webm), "-vf", f"trim=start={start:.3f}:duration={seconds}", "-frames:v", str(int(seconds * FPS)),
                        str(frames / "%05d.png")], check=True)
        made = self.tmp / out.name       # encoded in the temporary folder: AVFoundation leaves scratch files beside its output
        subprocess.run([str(self.tool), "encode", str(frames), str(FPS), str(made)], check=True)
        shutil.copyfile(made, out)
        shutil.rmtree(frames)

    def join(self, clips: list[Path], out: Path) -> None:
        if self.how == "ffmpeg":
            lst = self.tmp / "clips.txt"
            lst.write_text("".join(f"file '{p}'\n" for p in clips), encoding="utf-8")
            subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(out)], check=True)
        else:
            made = self.tmp / out.name
            subprocess.run([str(self.tool), "join", str(made), *map(str, clips)], check=True)
            shutil.copyfile(made, out)

    def info(self, p: Path) -> str:
        if self.how == "ffmpeg":
            r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate:format=duration", "-of", "csv=p=0", str(p)],
                               check=True, capture_output=True, text=True).stdout.split()
            (w, h, fps), d = r[0].split(","), r[1]
            return f"{float(d):.3f} {w} {h} {fps}"
        return subprocess.run([str(self.tool), "info", str(p)], check=True, capture_output=True, text=True).stdout.strip()

    def frame(self, p: Path, at: float, out: Path) -> None:
        if self.how == "ffmpeg":
            subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", str(p), "-frames:v", "1", str(out)], check=True)
        else:
            subprocess.run([str(self.tool), "frame", str(p), f"{at:.3f}", str(out)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", type=int, nargs="+", choices=sorted(DURATIONS), default=sorted(DURATIONS))
    ap.add_argument("--frames", default=None, help="Folder for one frame from the middle of each finished clip")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    problems: list[str] = []
    srv, url = serve()
    try:
        with tempfile.TemporaryDirectory(prefix="first_five_demo_") as t:
            tmp = Path(t)
            conv = Converter(tmp)
            print(f"Converting with {conv.how}.")
            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch(channel="chrome")      # the installed Google Chrome
                except PlaywrightError:
                    browser = pw.chromium.launch()                      # or: python -m playwright install chromium
                for n in args.clips:
                    webm, start = record(browser, url, n, tmp, problems)
                    out = OUT / f"demo_clip_{n}.mp4"
                    conv.convert(webm, start, DURATIONS[n], out)
                    print(f"clip {n}: asked {DURATIONS[n]} s, got {conv.info(out)} (seconds width height fps), {out.stat().st_size / 1e6:.1f} MB")
                browser.close()
            finished = [OUT / f"demo_clip_{n}.mp4" for n in sorted(DURATIONS)]
            if all(p.exists() for p in finished):
                conv.join(finished, OUT / "demo_silent.mp4")
                print(f"demo_silent.mp4: asked {sum(DURATIONS.values())} s, got {conv.info(OUT / 'demo_silent.mp4')}, {(OUT / 'demo_silent.mp4').stat().st_size / 1e6:.1f} MB")
            if args.frames:
                Path(args.frames).mkdir(parents=True, exist_ok=True)
                for n in args.clips:
                    conv.frame(OUT / f"demo_clip_{n}.mp4", DURATIONS[n] / 2, Path(args.frames) / f"clip_{n}_middle.png")
    except Stop as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 2
    finally:
        srv.shutdown()
    for p in problems:
        print("PROBLEM:", p)
    print("No control was missing and every check passed." if not problems else f"{len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
