#!/usr/bin/env python3
"""Label trash in frames from a phone browser (roadmap 9: the real ground truth).

    python3 tools/label.py data/surveys/<run>         then open http://neev-rpi5-green.local:8001
    python3 tools/label.py data/captures/<run> --pre data/detect/<model>/detections.json
    python3 tools/label.py DIR --all                  every frame, not just the analysed ones

Frames: for a survey with an analysis, the frames the analysis picked (the
ones that matter for its count); otherwise every JPEG in DIR/frames or DIR.
Each frame opens with boxes already drawn: the saved labels if any, else the
detector's (the analysis' detections.json, or --pre) above --thresh, less
any rejected in tools/review_items.py. Fix
them: tap a box to select it, Delete removes it; in Draw mode drag to add a
box (Pan mode lets the page scroll and pinch-zoom). Next saves the frame as
checked, including "nothing here" (a frame saved with no boxes is a verified
empty frame, which trains the detector what isn't trash).

Saved as COCO in DIR/labels.json after every frame:
    python3 tools/detect_eval.py DIR/labels.json DIR/analysis/detections.json
    python3 tools/coco_to_yolo.py --src DIR --out SET --test 0   (training set)
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import cv2


class Store:
    """Frames, pre-filled boxes and the COCO labels file."""

    def __init__(self, folder: Path, pre: Path | None, thresh: float, all_frames: bool):
        self.folder = folder
        self.path = folder / "labels.json"
        self.lock = threading.Lock()
        analysis = folder / "analysis"
        if pre is None and (analysis / "detections.json").exists():
            pre = analysis / "detections.json"
        rejected = rejected_boxes(analysis) if pre is not None and pre.parent == analysis else set()
        self.pre = {}
        if pre is not None:
            raw = json.loads(pre.read_text())
            self.pre = {stem: [d["box"] for d in r["detections"] if d.get("trash", True) and d["score"] >= thresh
                               and (stem, tuple(round(v) for v in d["box"])) not in rejected]
                        for stem, r in raw.items()}
        imgs = sorted((folder / "frames").glob("*.jpg")) or sorted(folder.glob("*.jpg"))
        if self.pre and not all_frames:
            imgs = [p for p in imgs if p.stem in self.pre]
        self.files = {p.stem: p for p in imgs}
        self.order = [p.stem for p in imgs]
        self.coco = json.loads(self.path.read_text()) if self.path.exists() else {
            "images": [], "annotations": [], "categories": [{"id": 0, "name": "trash"}]}

    def _image(self, stem: str):
        return next((im for im in self.coco["images"] if Path(im["file_name"]).stem == stem), None)

    def listing(self) -> list[dict]:
        done = {Path(im["file_name"]).stem: im["id"] for im in self.coco["images"]}
        counts: dict[int, int] = {}
        for a in self.coco["annotations"]:
            counts[a["image_id"]] = counts.get(a["image_id"], 0) + 1
        return [{"stem": s, "done": s in done, "n": counts.get(done.get(s), 0)} for s in self.order]

    def boxes(self, stem: str) -> dict:
        with self.lock:
            im = self._image(stem)
            if im is not None:
                bx = [[a["bbox"][0], a["bbox"][1], a["bbox"][0] + a["bbox"][2], a["bbox"][1] + a["bbox"][3]]
                      for a in self.coco["annotations"] if a["image_id"] == im["id"]]
                return {"boxes": bx, "source": "saved"}
        return {"boxes": self.pre.get(stem, []), "source": "detector" if stem in self.pre else "none"}

    def save(self, stem: str, boxes: list[list[float]]) -> None:
        p = self.files[stem]
        with self.lock:
            im = self._image(stem)
            if im is None:
                h, w = _size(p)
                im = {"id": max((i["id"] for i in self.coco["images"]), default=0) + 1,
                      "file_name": p.relative_to(self.folder).as_posix(), "width": w, "height": h}
                self.coco["images"].append(im)
            self.coco["annotations"] = [a for a in self.coco["annotations"] if a["image_id"] != im["id"]]
            next_id = max((a["id"] for a in self.coco["annotations"]), default=0) + 1
            for k, (x0, y0, x1, y1) in enumerate(boxes):
                x0, x1 = sorted((max(0.0, x0), min(float(im["width"]), x1)))
                y0, y1 = sorted((max(0.0, y0), min(float(im["height"]), y1)))
                if x1 - x0 >= 3 and y1 - y0 >= 3:
                    self.coco["annotations"].append({"id": next_id + k, "image_id": im["id"], "category_id": 0,
                                                     "bbox": [round(x0, 1), round(y0, 1), round(x1 - x0, 1),
                                                              round(y1 - y0, 1)], "iscrowd": 0})
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.coco))
            tmp.replace(self.path)


def rejected_boxes(analysis: Path) -> set[tuple]:
    """(frame stem, rounded box) of every sighting of an item marked "not
    trash" in tools/review_items.py, so those boxes don't come back here."""
    if not (analysis / "review.json").exists() or not (analysis / "sightings.csv").exists():
        return set()
    rejected = set(json.loads((analysis / "review.json").read_text())["rejected"])
    with open(analysis / "sightings.csv", newline="") as f:
        return {(Path(r["frame"]).stem, tuple(int(v) for v in r["box"].split()))
                for r in csv.DictReader(f) if r["item"] in rejected}


def _size(p: Path) -> tuple[int, int]:
    img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    return img.shape[0], img.shape[1]


PAGE = r"""<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>DuneBroom labels</title>
<style>
body{margin:0;background:#111;color:#eee;font:15px system-ui,sans-serif}
#bar{position:sticky;top:0;z-index:2;background:#222;padding:6px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}
button{font:inherit;padding:8px 12px;border:0;border-radius:6px;background:#444;color:#eee}
button.on{background:#2a7}#del{background:#a33}
#wrap{overflow:auto}canvas{display:block;width:100%}
#info{flex:1 1 100%;font-size:13px;color:#aaa}
</style></head><body>
<div id=bar>
<button id=prev>&larr;</button><button id=next>Save &rarr;</button>
<button id=mode>Pan</button><button id=zoom>1&times;</button><button id=del>Delete</button>
<button id=todo>Next unchecked</button>
<div id=info></div></div>
<div id=wrap><canvas id=c></canvas></div>
<script>
let list=[],i=0,boxes=[],sel=-1,img=new Image(),draw=false,zoom=1,drag=null,source='';
const c=document.getElementById('c'),g=c.getContext('2d'),info=document.getElementById('info');
async function load(){list=await (await fetch('api/list')).json();
 const k=list.findIndex(f=>!f.done);i=k<0?0:k;show();}
async function show(){const f=list[i];const r=await (await fetch('api/boxes/'+f.stem)).json();
 boxes=r.boxes.map(b=>b.slice());source=r.source;sel=-1;img=new Image();img.onload=paint;img.src='img/'+f.stem;}
function paint(){c.width=img.naturalWidth;c.height=img.naturalHeight;c.style.width=(100*zoom)+'%';
 g.drawImage(img,0,0);const lw=Math.max(3,img.naturalWidth/400);
 boxes.forEach((b,k)=>{g.lineWidth=k==sel?lw*2:lw;g.strokeStyle=k==sel?'#ff0':'#f33';
  g.strokeRect(b[0],b[1],b[2]-b[0],b[3]-b[1]);});
 if(drag&&drag.b){const b=drag.b;g.strokeStyle='#0ff';g.lineWidth=lw;g.strokeRect(b[0],b[1],b[2]-b[0],b[3]-b[1]);}
 const done=list.filter(f=>f.done).length,f=list[i];
 info.textContent=`${f.stem}  (${i+1}/${list.length}, ${done} checked)  ${boxes.length} boxes  from ${source}`+(f.done?'  [checked]':'');}
function pt(e){const r=c.getBoundingClientRect();return[(e.clientX-r.left)*c.width/r.width,(e.clientY-r.top)*c.height/r.height];}
function hit(p){let best=-1,area=1e18;boxes.forEach((b,k)=>{const a=(b[2]-b[0])*(b[3]-b[1]);
 if(p[0]>=b[0]&&p[0]<=b[2]&&p[1]>=b[1]&&p[1]<=b[3]&&a<area){best=k;area=a;}});return best;}
c.addEventListener('pointerdown',e=>{const p=pt(e);drag={p,moved:false,b:null};if(draw)c.setPointerCapture(e.pointerId);});
c.addEventListener('pointermove',e=>{if(!drag||!draw)return;const p=pt(e),q=drag.p;
 if(Math.hypot(p[0]-q[0],p[1]-q[1])>8){drag.moved=true;
  drag.b=[Math.min(p[0],q[0]),Math.min(p[1],q[1]),Math.max(p[0],q[0]),Math.max(p[1],q[1])];paint();}});
c.addEventListener('pointerup',e=>{if(!drag)return;
 if(drag.moved&&drag.b){const b=drag.b;if(b[2]-b[0]>6&&b[3]-b[1]>6){boxes.push(b);sel=boxes.length-1;}}
 else{const k=hit(drag.p);sel=(k==sel)?-1:k;}drag=null;paint();});
function mode(){draw=!draw;const m=document.getElementById('mode');m.textContent=draw?'Draw':'Pan';
 m.className=draw?'on':'';c.style.touchAction=draw?'none':'auto';}
document.getElementById('mode').onclick=mode;
document.getElementById('zoom').onclick=()=>{zoom=zoom==1?2:zoom==2?3:1;
 document.getElementById('zoom').textContent=zoom+'×';paint();};
document.getElementById('del').onclick=()=>{if(sel>=0){boxes.splice(sel,1);sel=-1;paint();}};
async function save(){const f=list[i];await fetch('api/save/'+f.stem,{method:'POST',body:JSON.stringify(boxes)});
 f.done=true;f.n=boxes.length;}
document.getElementById('next').onclick=async()=>{await save();if(i<list.length-1)i++;show();};
document.getElementById('prev').onclick=()=>{if(i>0)i--;show();};
document.getElementById('todo').onclick=()=>{const k=list.findIndex((f,j)=>!f.done&&j>i);
 const k2=k<0?list.findIndex(f=>!f.done):k;if(k2>=0){i=k2;show();}};
document.addEventListener('keydown',e=>{if(e.key=='Delete'||e.key=='Backspace')document.getElementById('del').click();
 if(e.key=='ArrowRight')document.getElementById('next').click();if(e.key=='ArrowLeft')document.getElementById('prev').click();
 if(e.key=='d')mode();});
load();
</script></body></html>"""


def route(store: Store, method: str, path: str, body: bytes = b"") -> tuple[int, str, bytes]:
    """One request (path relative to the page, e.g. "api/list"): (status, content type, body)."""
    if method == "GET":
        if path == "":
            return 200, "text/html; charset=utf-8", PAGE.encode()
        if path == "api/list":
            return 200, "application/json", json.dumps(store.listing()).encode()
        if path.startswith("api/boxes/") and path[10:] in store.files:
            return 200, "application/json", json.dumps(store.boxes(path[10:])).encode()
        if path.startswith("img/") and path[4:] in store.files:
            return 200, "image/jpeg", store.files[path[4:]].read_bytes()
    elif method == "POST" and path.startswith("api/save/") and path[9:] in store.files:
        try:
            boxes = [[float(v) for v in b[:4]] for b in json.loads(body)]
        except (ValueError, TypeError, IndexError):
            return 400, "text/plain", b"bad boxes"
        store.save(path[9:], boxes)
        return 200, "text/plain", b"ok"
    return 404, "text/plain", b"not found"


def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, method: str, body: bytes = b""):
            code, ctype, out = route(store, method, unquote(self.path.split("?")[0]).lstrip("/"), body)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):
            self._reply("GET")

        def do_POST(self):
            self._reply("POST", self.rfile.read(int(self.headers.get("Content-Length", 0))))
    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--pre", type=Path, help="detections.json to pre-fill boxes (default: the analysis')")
    ap.add_argument("--thresh", type=float, default=0.25, help="pre-filled boxes need at least this score")
    ap.add_argument("--all", action="store_true", help="every frame, not only the ones with detections")
    ap.add_argument("--port", type=int, default=8001)
    args = ap.parse_args()
    store = Store(args.folder, args.pre, args.thresh, args.all)
    if not store.order:
        sys.exit(f"no frames in {args.folder}")
    done = sum(f["done"] for f in store.listing())
    print(f"{len(store.order)} frames ({done} checked); labels -> {store.path}")
    print(f"open http://<this machine>:{args.port}   (Pi: http://neev-rpi5-green.local:{args.port})")
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(store))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
