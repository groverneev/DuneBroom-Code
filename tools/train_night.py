"""Overnight detector training on the Windows PC (RTX 5070 Ti), as run on
2026-12-08. Needs BePLi v2 extracted, the plain set from
`bepli_to_yolo.py --out C:/datasets/bepli2_yolo`, this repo cloned at
C:/datasets/DuneBroom-Code, and a Python with CUDA torch + ultralytics:

    python -P tools/train_night.py

Builds the zoomed set, trains YOLO11n on plain (A, 1024) and zoomed (B, 640)
BePLi, scores both on both test splits with detect_eval, trains YOLO11s (C)
on whichever did better at our scale, then scores zero-shot YOLOE. Runs
every step even if one fails; progress in C:/datasets/runs/night/status.txt,
scores in results.json. Keeps Windows awake while it runs. Re-running skips
finished steps."""

import ctypes
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

D = Path("C:/datasets")
REPO = D / "DuneBroom-Code"
NIGHT = D / "runs" / "night"
NIGHT.mkdir(parents=True, exist_ok=True)
BASE = D / "bepli2_yolo"
ZOOM = D / "bepli2_zoom"
RESULTS = NIGHT / "results.json"
sys.path.insert(0, str(REPO / "tools"))


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(NIGHT / "status.txt", "a") as f:
        f.write(line + "\n")


def step(name, fn):
    t = time.time()
    log(f"START {name}")
    try:
        out = fn()
        log(f"DONE {name} in {(time.time() - t) / 60:.0f} min")
        return out
    except Exception:
        log(f"FAILED {name}: {traceback.format_exc()}")
        return None


def build_zoom():
    if (ZOOM / "data.yaml").exists():
        log("zoom set exists, skipping")
        return
    subprocess.run([sys.executable, "-P", str(REPO / "tools" / "bepli_to_yolo.py"),
                    "--src", str(D / "bepli2" / "extract" / "BePLi_dataset_v2"),
                    "--out", str(ZOOM), "--zoom", "4"], check=True, cwd=REPO)


def train(name, model, data, imgsz, hours):
    from ultralytics import YOLO
    best = NIGHT / name / "weights" / "best.pt"
    if (NIGHT / name / "done").exists():
        log(f"{name} already trained")
        return best
    w = D / "runs" / f"{model}.pt"
    YOLO(str(w) if w.exists() else f"{model}.pt").train(
        data=str(data / "data.yaml"), imgsz=imgsz, epochs=300, time=hours, patience=25, batch=-1,
        flipud=0.5, project=str(NIGHT), name=name, exist_ok=True, workers=8, plots=True)
    (NIGHT / name / "done").write_text("ok")
    return best


def score(tag, detect, ds):
    """detect(bgr) -> [(score, [x0,y0,x1,y1])]; scores ds's test split with detect_eval."""
    import cv2
    import detect_eval as de
    pred, secs = {}, []
    for p in sorted((ds / "images" / "test").glob("*.jpg")):
        bgr = cv2.imread(str(p))
        t = time.perf_counter()
        dets = detect(bgr)
        secs.append(time.perf_counter() - t)
        pred[p.stem] = {"detections": [{"label": "trash", "score": round(s, 4), "box": [round(v, 1) for v in b],
                                        "trash": True} for s, b in dets]}
    path = NIGHT / "eval" / f"{tag}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(pred))
    gt, pr = de.load_gt(ds / "test_gt.json"), de.load_pred(path)
    out = {"tag": tag, "test": ds.name, "ms_per_img": round(1000 * sum(secs) / len(secs), 1)}
    for merge in (False, True):
        rows = [de.evaluate(gt, pr, t / 20, 0.5, merge) for t in range(1, 20)]
        best = max(rows, key=lambda r: r["f1"])
        out["merged" if merge else "plain"] = {k: round(v, 3) if isinstance(v, float) else v for k, v in best.items()}
    res = json.loads(RESULTS.read_text()) if RESULTS.exists() else []
    res.append(out)
    RESULTS.write_text(json.dumps(res, indent=1))
    log(f"SCORE {tag} on {ds.name}: F1 {out['plain']['f1']} (merged {out['merged']['f1']}), "
        f"count err {out['plain']['count_err_rel']}, {out['ms_per_img']} ms/img")
    return out


def yolo_detector(weights, imgsz):
    from ultralytics import YOLO
    m = YOLO(str(weights))

    def run(bgr):
        r = m.predict(bgr, conf=0.05, imgsz=imgsz, verbose=False, max_det=500)[0]
        return list(zip(r.boxes.conf.tolist(), r.boxes.xyxy.tolist()))
    return run


def f1(tag):
    res = json.loads(RESULTS.read_text()) if RESULTS.exists() else []
    return max([r["plain"]["f1"] for r in res if r["tag"] == tag] or [-1])


def yoloe_baseline(ds, sz):
    import detect_trial as dt
    run = dt.MODELS["yoloe"](imgsz=sz)

    def detect(bgr):
        return [(s, b) for l, s, b in dt.nms_by_box(run(bgr, 0.05)) if dt.is_trash(l)]
    return score(f"yoloe_{sz}_{ds.name}", detect, ds)


def main():
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    log("night.py started")
    step("build zoom set", build_zoom)
    A = step("train A: yolo11n plain BePLi 1024", lambda: train("A_n_plain", "yolo11n", BASE, 1024, 1.5))
    B = step("train B: yolo11n zoomed 640", lambda: train("B_n_zoom", "yolo11n", ZOOM, 640, 2.0))

    # Zoomed test = our camera's scale. A gets shrunk inputs too (downscale at inference).
    for w, nm, runs in ((A, "A", [(BASE, 1024), (ZOOM, 640), (ZOOM, 320), (ZOOM, 256)]),
                        (B, "B", [(ZOOM, 640), (BASE, 1024)])):
        if w and Path(w).exists():
            for ds, sz in runs:
                step(f"score {nm}@{sz} on {ds.name}", lambda w=w, ds=ds, sz=sz, nm=nm:
                     score(f"{nm}_{sz}_{ds.name}", yolo_detector(w, sz), ds))

    # Third model: yolo11s on whichever data did better at our scale.
    a_best = max(f1(f"A_{sz}_bepli2_zoom") for sz in (640, 320, 256))
    b_best = f1("B_640_bepli2_zoom")
    use_zoom = b_best >= a_best
    log(f"at our scale: A best F1 {a_best}, B F1 {b_best} -> yolo11s on {'zoomed' if use_zoom else 'plain'}")
    C = step("train C: yolo11s", lambda: train("C_s_zoom" if use_zoom else "C_s_plain", "yolo11s",
                                             ZOOM if use_zoom else BASE, 640 if use_zoom else 1024, 2.5))
    if C and Path(C).exists():
        runs = [(ZOOM, 640), (BASE, 1024)] if use_zoom else [(BASE, 1024), (ZOOM, 640), (ZOOM, 320)]
        for ds, sz in runs:
            step(f"score C@{sz} on {ds.name}", lambda ds=ds, sz=sz: score(f"C_{sz}_{ds.name}", yolo_detector(C, sz), ds))

    step("zero-shot YOLOE@1280 on bepli2_yolo", lambda: yoloe_baseline(BASE, 1280))
    step("zero-shot YOLOE@640 on bepli2_zoom", lambda: yoloe_baseline(ZOOM, 640))
    log("ALL DONE")


if __name__ == "__main__":
    main()
