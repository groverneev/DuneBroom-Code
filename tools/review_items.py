#!/usr/bin/env python3
"""Check a survey's counted items by eye from a phone: tap the ones that aren't trash.

    python3 tools/review_items.py data/surveys/<run>    then open http://neev-rpi5-green.local:8002

Shows every item of <run>/analysis/items.csv as a crop of its best view;
tapping one marks it "not trash" (tap again to undo). Each tap is saved to
<run>/analysis/review.json, and the page and the terminal show the checked
count and density (items kept / ground seen). That measures the detector's
precision on real ground in minutes; it can't find items the detector
missed (tools/label.py, which also skips the boxes rejected here).
"""

from __future__ import annotations

import argparse
import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import cv2


class Review:
    def __init__(self, survey: Path, analysis: str = "analysis"):
        self.survey = survey
        self.dir = survey / analysis
        with open(self.dir / "items.csv", newline="") as f:
            self.items = list(csv.DictReader(f))
        self.summary = json.loads((self.dir / "summary.json").read_text())
        self.path = self.dir / "review.json"
        self.rejected: set[str] = set(json.loads(self.path.read_text())["rejected"]) if self.path.exists() else set()
        self.lock = threading.Lock()

    def toggle(self, item: str) -> None:
        with self.lock:
            self.rejected ^= {item}
            kept = len(self.items) - len(self.rejected)
            area = self.summary["area_m2"]
            self.path.write_text(json.dumps({
                "rejected": sorted(self.rejected, key=int), "found": len(self.items), "kept": kept,
                "precision": round(kept / len(self.items), 3) if self.items else None,
                "area_m2": area, "density_checked": round(kept / area, 2) if area else None}, indent=2))

    def state(self) -> dict:
        kept = len(self.items) - len(self.rejected)
        area = self.summary["area_m2"]
        return {"items": [{"id": r["item"], "score": r["score"], "size": r["size_mm"]} for r in self.items],
                "rejected": sorted(self.rejected), "area": area,
                "density": self.summary["density_per_m2"],
                "checked": round(kept / area, 2) if area else None}

    def crop(self, item: str, side_px: int = 320) -> bytes:
        r = next(r for r in self.items if r["item"] == item)
        img = cv2.imread(str(self.survey / r["frame"]))
        x0, y0, x1, y1 = (float(v) for v in r["box"].split())
        half = max(x1 - x0, y1 - y0) * 0.8 + 30
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        H, W = img.shape[:2]
        a0, b0 = int(max(0, cx - half)), int(max(0, cy - half))
        a1, b1 = int(min(W, cx + half)), int(min(H, cy + half))
        crop = img[b0:b1, a0:a1].copy()
        cv2.rectangle(crop, (int(x0 - a0), int(y0 - b0)), (int(x1 - a0), int(y1 - b0)), (0, 0, 255), 2)
        s = side_px / max(crop.shape[:2])
        crop = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


PAGE = r"""<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>DuneBroom review</title>
<style>body{margin:0;background:#111;color:#eee;font:15px system-ui,sans-serif}
#top{position:sticky;top:0;background:#222;padding:8px;z-index:2}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:4px;padding:4px}
.t{position:relative;cursor:pointer}.t img{width:100%;display:block}
.t span{position:absolute;left:4px;bottom:4px;background:#000a;padding:1px 4px;font-size:12px}
.t.no img{opacity:.35}.t.no::after{content:"\2715";position:absolute;inset:0;display:flex;
align-items:center;justify-content:center;font-size:64px;color:#f44}</style></head><body>
<div id=top></div><div id=grid></div>
<script>
let st;
async function load(){st=await (await fetch('api/state')).json();
 const g=document.getElementById('grid');g.innerHTML='';
 st.items.forEach(it=>{const d=document.createElement('div');d.className='t';d.id='i'+it.id;
  d.innerHTML=`<img loading=lazy src="crop/${it.id}"><span>${it.id} · ${it.score} · ${it.size} mm</span>`;
  d.onclick=async()=>{await fetch('api/toggle/'+it.id,{method:'POST'});refresh();};g.appendChild(d);});
 paint();}
async function refresh(){st=await (await fetch('api/state')).json();paint();}
function paint(){const rej=new Set(st.rejected);
 st.items.forEach(it=>document.getElementById('i'+it.id).classList.toggle('no',rej.has(it.id)));
 const kept=st.items.length-rej.size;
 document.getElementById('top').textContent=`${kept} of ${st.items.length} kept · ${st.area} m² seen · `+
  `density ${st.checked} /m² checked (detector said ${st.density}) · tap = not trash`;}
load();
</script></body></html>"""


def route(rev: Review, method: str, path: str, body: bytes = b"") -> tuple[int, str, bytes]:
    """One request (path relative to the page, e.g. "api/state"): (status, content type, body)."""
    ids = {r["item"] for r in rev.items}
    if method == "GET":
        if path == "":
            return 200, "text/html; charset=utf-8", PAGE.encode()
        if path == "api/state":
            return 200, "application/json", json.dumps(rev.state()).encode()
        if path.startswith("crop/") and path[5:] in ids:
            return 200, "image/jpeg", rev.crop(path[5:])
    elif method == "POST" and path.startswith("api/toggle/") and path[11:] in ids:
        rev.toggle(path[11:])
        s = rev.state()
        print(f"{rev.survey.name}: {len(s['items']) - len(s['rejected'])} of {len(s['items'])} kept, "
              f"{s['checked']} items/m^2", flush=True)
        return 200, "text/plain", b"ok"
    return 404, "text/plain", b"not found"


def make_handler(rev: Review):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, method: str):
            code, ctype, out = route(rev, method, unquote(self.path.split("?")[0]).lstrip("/"))
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):
            self._reply("GET")

        def do_POST(self):
            self._reply("POST")
    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("survey", type=Path)
    ap.add_argument("--analysis", default="analysis")
    ap.add_argument("--port", type=int, default=8002)
    args = ap.parse_args()
    rev = Review(args.survey, args.analysis)
    print(f"{len(rev.items)} items, {len(rev.rejected)} rejected so far; open http://<this machine>:{args.port}"
          f"   (Pi: http://neev-rpi5-green.local:{args.port})")
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(rev))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
