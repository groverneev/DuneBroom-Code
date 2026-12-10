#!/usr/bin/env python3
"""Field page for the phone: surveys, their results, review and labels (roadmap 10).

    python3 tools/field.py            then open http://neev-rpi5-green.local:8080

Lists data/surveys/ (newest first) with each survey's status and, once
analysed, its count, ground seen and density (and the checked density after
a review). A survey's page shows the map and summary, can start the analysis
(tools/analyze.py in the ML venv, in the background: detection only, the
motors never move), and opens the item review (tools/review_items.py) and
frame labelling (tools/label.py) for that survey.
"""

from __future__ import annotations

import argparse
import html
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import label as label_tool  # noqa: E402
from tools import review_items as review_tool  # noqa: E402

SURVEYS = ROOT / "data" / "surveys"
ML_PYTHON = Path.home() / "dbml" / "bin" / "python"

STYLE = """<meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<style>body{margin:0;background:#111;color:#eee;font:15px system-ui,sans-serif}main{padding:10px;max-width:900px;margin:auto}
a{color:#7cf}table{border-collapse:collapse;width:100%}td,th{padding:6px 4px;border-bottom:1px solid #333;text-align:left}
.b{display:inline-block;padding:9px 13px;margin:4px 4px 4px 0;border-radius:6px;background:#345;color:#eee;
text-decoration:none;border:0;font:inherit}img{max-width:100%}pre{white-space:pre-wrap;font-size:12px;color:#aaa}
.dim{color:#888}</style>"""


def read_json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


class Field:
    def __init__(self, surveys: Path, python: str):
        self.surveys = surveys
        self.python = python
        self.lock = threading.Lock()
        self.jobs: dict[str, subprocess.Popen] = {}
        self.reviews: dict[str, review_tool.Review] = {}
        self.labels: dict[str, label_tool.Store] = {}

    def runs(self) -> list[Path]:
        if not self.surveys.exists():
            return []
        return sorted((p for p in self.surveys.iterdir() if (p / "frames.csv").exists() or (p / "plan.json").exists()),
                      key=lambda p: p.name, reverse=True)

    def run(self, name: str) -> Path | None:
        p = self.surveys / name
        return p if "/" not in name and "\\" not in name and p.is_dir() else None

    def running(self, name: str) -> bool:
        job = self.jobs.get(name)
        return job is not None and job.poll() is None

    def models(self) -> list[str]:
        """Weights in data/models; trash.pt (the default) first."""
        names = sorted(p.stem for p in (ROOT / "data" / "models").glob("*.pt"))
        return sorted(names, key=lambda n: n != "trash")

    def analyze(self, name: str, pose: str, model: str = "trash") -> None:
        """trash.pt writes analysis/ (reviewed and labelled); any other model
        writes an-<model>/ next to it, to compare counts."""
        with self.lock:
            if self.running(name):
                return
            folder = self.surveys / name
            log = open(folder / "analysis.log", "w")
            cmd = [self.python, "-u", str(ROOT / "tools" / "analyze.py"), str(folder)]
            if pose in ("hybrid", "visual"):
                cmd += ["--pose", pose]
            if model != "trash" and model in self.models():
                cmd += ["--weights", str(ROOT / "data" / "models" / f"{model}.pt"), "--out", f"an-{model}"]
            else:
                self.reviews.pop(name, None)       # results will change
                self.labels.pop(name, None)
            self.jobs[name] = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)

    def review(self, name: str) -> review_tool.Review | None:
        if name not in self.reviews and (self.surveys / name / "analysis" / "items.csv").exists():
            self.reviews[name] = review_tool.Review(self.surveys / name)
        return self.reviews.get(name)

    def label(self, name: str) -> label_tool.Store:
        if name not in self.labels:
            self.labels[name] = label_tool.Store(self.surveys / name, None, 0.25, False)
        return self.labels[name]

    # ---- pages ----

    def index(self) -> str:
        rows = []
        for p in self.runs():
            s = read_json(p / "summary.json") or {}
            a = read_json(p / "analysis" / "summary.json")
            r = read_json(p / "analysis" / "review.json")
            if self.running(p.name):
                res = "analysing..."
            elif a:
                res = f"{a['items']} items / {a['area_m2']:.2f} m&sup2; = <b>{a['density_per_m2']}</b>/m&sup2;"
                if r:
                    res += f" (checked {r['density_checked']})"
            else:
                res = '<span class=dim>not analysed</span>'
            status = html.escape(str(s.get("status", "?")))
            rows.append(f"<tr><td><a href='s/{p.name}/'>{html.escape(p.name)}</a><br>"
                        f"<span class=dim>{status}, {s.get('frames', '?')} frames</span></td><td>{res}</td></tr>")
        body = "".join(rows) or "<tr><td>No surveys yet (data/surveys/).</td></tr>"
        return (f"<!doctype html><html><head><title>DuneBroom field</title>{STYLE}</head><body><main>"
                f"<h2>Surveys</h2><table>{body}</table></main></body></html>")

    def survey(self, name: str) -> str:
        p = self.surveys / name
        s = read_json(p / "summary.json") or {}
        a = read_json(p / "analysis" / "summary.json")
        r = read_json(p / "analysis" / "review.json")
        parts = [f"<p><a href='../../'>&larr; surveys</a></p><h2>{html.escape(name)}</h2>",
                 f"<p>{html.escape(str(s.get('status', '?')))}, {s.get('frames', '?')} frames, "
                 f"{s.get('lanes_done', '?')}/{s.get('lanes_planned', '?')} lanes</p>"]
        if self.running(name):
            log = (p / "analysis.log").read_text(errors="replace")[-1500:] if (p / "analysis.log").exists() else ""
            parts.append(f"<p><b>Analysing...</b> (reload to update)</p><pre>{html.escape(log)}</pre>")
        else:
            if a:
                parts.append(
                    f"<p><b>{a['items']}</b> items in {a['area_m2']:.2f} m&sup2; seen "
                    f"({a['coverage']:.0%} of the plot): <b>{a['density_per_m2']}</b> items/m&sup2;"
                    + (f"; checked: {r['kept']} kept, <b>{r['density_checked']}</b>/m&sup2;" if r else "")
                    + f"<br><span class=dim>poses: {a.get('pose', 'odometry')}, model {html.escape(str(a.get('model')))},"
                      f" thresh {a.get('thresh')}</span></p>")
                c = a.get("image_check") or {}
                if "forward_edge" in c:
                    parts.append(f"<p class=dim>images say forward = {c['forward_edge']}, "
                                 f"image / encoder distance {c['distance_ratio']}</p>")
                parts.append("<p><a class=b href='review/'>Review items</a><a class=b href='label/'>Label frames</a>"
                             "<a class=b href='items.jpg'>All crops</a></p><img src='map.png'>")
            others = [(d.name[3:], read_json(d / "summary.json")) for d in sorted(p.glob("an-*"))]
            others = [(m, o) for m, o in others if o]
            if others:
                parts.append("<p class=dim>Other models: " + "; ".join(
                    f"{html.escape(m)} {o['items']} items, {o['density_per_m2']}/m&sup2; ({o.get('pose', 'odometry')})"
                    for m, o in others) + "</p>")
            opts = "".join(f"<option>{html.escape(m)}</option>" for m in self.models())
            parts.append("<form method=post action='analyze'><p>Model <select name=model>" + opts + "</select></p><p>"
                         + "".join(f"<button class=b name=pose value={v}>{'Re-a' if a else 'A'}nalyse ({v})</button>"
                                   for v in ("odometry", "hybrid", "visual"))
                         + "</p><p class=dim>Detection runs on the Pi (~0.5 s per picked frame); motors don't"
                           " move. Models other than trash go to an-&lt;model&gt;/ for comparison;"
                           " review and labels use trash.</p></form>")
            if (p / "analysis.log").exists() and not a:
                parts.append(f"<pre>{html.escape((p / 'analysis.log').read_text(errors='replace')[-1500:])}</pre>")
        return (f"<!doctype html><html><head><title>{html.escape(name)}</title>{STYLE}</head><body><main>"
                + "".join(parts) + "</main></body></html>")


def make_handler(field: Field):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, ctype: str, body: bytes, location: str | None = None):
            self.send_response(code)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, method: str, body: bytes = b""):
            path = unquote(self.path.split("?")[0])
            if path == "/":
                return self._send(200, "text/html; charset=utf-8", field.index().encode())
            parts = path.split("/", 3)            # "", "s", name, rest
            if len(parts) < 3 or parts[1] != "s" or field.run(parts[2]) is None:
                return self._send(404, "text/plain", b"not found")
            name = parts[2]
            if len(parts) == 3:
                return self._send(301, "text/plain", b"", location=f"/s/{name}/")
            rest = parts[3]
            folder = field.surveys / name
            if rest == "" and method == "GET":
                return self._send(200, "text/html; charset=utf-8", field.survey(name).encode())
            if rest in ("map.png", "items.jpg") and (folder / "analysis" / rest).exists():
                ctype = "image/png" if rest.endswith("png") else "image/jpeg"
                return self._send(200, ctype, (folder / "analysis" / rest).read_bytes())
            if rest == "analyze" and method == "POST":
                form = parse_qs(body.decode())
                field.analyze(name, form.get("pose", ["odometry"])[0], form.get("model", ["trash"])[0])
                return self._send(303, "text/plain", b"", location=f"/s/{name}/")
            if rest == "review" or rest == "label":
                return self._send(301, "text/plain", b"", location=f"/s/{name}/{rest}/")
            if rest.startswith("review/"):
                rev = field.review(name)
                if rev is None:
                    return self._send(404, "text/plain", b"no analysis yet")
                return self._send(*review_tool.route(rev, method, rest[7:], body))
            if rest.startswith("label/"):
                return self._send(*label_tool.route(field.label(name), method, rest[6:], body))
            return self._send(404, "text/plain", b"not found")

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST", self.rfile.read(int(self.headers.get("Content-Length", 0))))
    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--surveys", type=Path, default=SURVEYS)
    ap.add_argument("--python", default=str(ML_PYTHON) if ML_PYTHON.exists() else sys.executable,
                    help="python that runs tools/analyze.py (the ML venv)")
    args = ap.parse_args()
    field = Field(args.surveys, args.python)
    print(f"{len(field.runs())} surveys in {args.surveys}; open http://<this machine>:{args.port}"
          f"   (Pi: http://neev-rpi5-green.local:{args.port})")
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(field))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
