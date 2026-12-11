# Trash detector: data and results

What was tried for roadmap step 6, and how it scored. Commands are in
`tools/coco_to_yolo.py`, `tools/train_detector.py`, `tools/synth_survey.py`,
`tools/analyze.py` and `tools/survey_eval.py`. Weights live in `data/models/`
(not in git); the Pi uses `data/models/trash.pt`.

## Data

| set | what | fits our camera? | licence |
|---|---|---|---|
| BePLi v2 | 3722 wide beach photos (~750 x 560 px), 13 plastic classes, 119k boxes | no: median item ~13 px, landscape views | CC BY-NC-SA, non-commercial research only |
| TACO | 1500 close-up photos of litter on the ground (often top-down, 2-4k px), 60 classes, 4.8k boxes | closest public match: items fill 3-50 % of the frame | CC BY 4.0 |
| PlastOPol | 2418 close-up photos of plastic litter, many on beaches and in grass, 1 class, 5.3k boxes | close-up like TACO | CC BY 4.0 |

All are turned into one class ("trash") with a random 150-image test split.
Cite BePLi (JAMSTEC, BePLi Dataset v2, SEANOE, doi:10.17882/96963) TACO
(Proença & Simões 2020, arXiv:2003.06975) and PlastOPol (Córdova et al.
2022, Sensors 22(2):548, doi:10.3390/s22020548; data doi:10.5281/zenodo.5829156)
in anything published.

Nothing public shows our view: 0.19 mm/px straight down on sand with shells,
pebbles and seaweed around. Natural debris is the main source of false finds
(below), and only labelled frames from our own camera can fix and measure
that: `tools/label.py` on a sand survey.

## Results (2026-12-09)

Two tests:

- **TACO test**: 150 held-out TACO photos; best F1 over score thresholds
  (`tools/detect_eval.py`, IoU 0.5).
- **Synthetic surveys**: the simulated rover films a painted sand plot (gyro
  on) with litter cut out of TACO *test* photos (never trained on) plus
  painted shells, pebbles, twigs and seaweed, and the whole analysis runs
  (`synth_survey.py` -> `analyze.py` -> `survey_eval.py`). Two plots: 40
  items in 3 m^2 (seed 11) and 50 in 4 m^2 (seed 12), each with as many
  natural things. Count error = items found / true items on the ground seen
  - 1. The painted natural things are crude (flat ellipses, lines), so the
  false-find numbers say "it can be fooled", not how often on a real beach.

| model | TACO test F1 (P / R) | synthetic count error | of which false finds on natural things | CPU cost |
|---|---|---|---|---|
| YOLOE-11l zero-shot (text prompts, 1280) | 0.42 (0.50 / 0.36) | +45 %, +69 % | 16 / 16, 23 / 30 | ~15 s/frame on the Pi |
| YOLO11s on BePLi (768) | 0.39 (0.46 / 0.34) | not run | | |
| YOLO11n on TACO (640), thresh 0.4 | 0.52 (0.63 / 0.44) | +28 %, +56 % | 16 / 16, 20 / 26 | Pi ~0.5 s/frame |
| YOLO11s on TACO, flipud (640), thresh 0.5 | 0.56 (0.69 / 0.47) | +20 %, +48 % | 13 / 13, 19 / 25 | ~1.7x n |
| YOLO11n on TACO + BePLi, flipud (640), thresh 0.5 | 0.52 (0.69 / 0.42) | +12 %, +25 % | 10 / 10, 12 / 17 | Pi ~0.5 s/frame |
| **YOLO11s on TACO + BePLi, flipud (640), thresh 0.5** | 0.56 (0.59 / 0.54) | +10 %, +27 % | 6 / 6, 13 / 19 | ~1.7x n: Pi ~0.9 s/frame (estimate) |

Chosen: `tacobepli-s640-flip.pt` (copy to the Pi as `data/models/trash.pt`)
at thresh 0.5 (`[analysis] thresh`). At 0.6 the synthetic counts are +8 %,
+15 % with recall down to 0.83-0.93: the threshold has to come from real
labelled frames.

Later, PlastOPol added (YOLO11s, flipud, 640, trained on TACO + PlastOPol +
BePLi train, `all3-s640-flip.pt`), compared over four synthetic surveys
(`eval_synth.py`, seeds 11-14, 187 items) and the PlastOPol test split
(never seen by the earlier models, so their numbers are a transfer test):

| model | TACO test F1 | PlastOPol test F1 (P / R) | 4 surveys at 0.5: recall, count error, false on natural |
|---|---|---|---|
| YOLO11n TACO | 0.52 | 0.62 (0.70 / 0.55) | +27 % |
| YOLO11s TACO flipud | 0.56 | 0.64 (0.74 / 0.57) | +33 % |
| YOLO11n TACO + BePLi | 0.52 | 0.63 (0.66 / 0.60) | +27 % |
| **YOLO11s TACO + BePLi** | 0.56 | 0.63 (0.73 / 0.56) | 0.91, +19 %, 44 |
| YOLO11s TACO + PlastOPol + BePLi | 0.57 | 0.77 (0.86 / 0.69) | 0.91, +30 %, 66 |

It learns PlastOPol but is fooled by the painted shells and pebbles more
often, so the choice stays `tacobepli-s640-flip`. The synthetic naturals are
crude; if the real sand frames disagree, `all3-s640-flip.pt` is the
candidate to try next.

Then all five candidates on every test (2026-12-09 afternoon), including the
overnight BePLi-zoom models (`tools/train_night.py`: BePLi crops enlarged 4x
to our scale) and a YOLO11n on TACO + PlastOPol + zoomed BePLi
(`mix-n640-flip`). F1 is best over thresholds; synthetic at 0.5 over the
four surveys (187 items). * = trained on that set's train split.

| model | TACO | PlastOPol | zoomed BePLi | synthetic recall, count error, false on natural | Pi s/frame |
|---|---|---|---|---|---|
| s TACO + BePLi (`tacobepli-s640-flip`) | 0.56* | 0.63 | 0.54 | 0.91, +19 %, 44 | ~0.6 |
| s TACO + PlastOPol + BePLi (`all3`) | 0.57* | 0.77* | 0.54 | 0.91, +30 %, 66 | ~0.9 (est.) |
| n zoomed BePLi (`zoom-n640`, on the Pi) | 0.39 | 0.56 | 0.61* | 0.86, +20 %, 52 | 0.24 |
| s zoomed BePLi (`zoom-s640`) | 0.41 | 0.56 | 0.61* | 0.91, +29 %, 58 | ~0.9 (est.) |
| n TACO + PlastOPol + zoomed BePLi (`mix-n640-flip`) | 0.52* | 0.76* | 0.60* | 0.94, +35 %, 70 | ~0.25 (est.) |

No model wins everywhere: each is best on what it trained on. The
synthetic litter is cut from TACO photos, which favours TACO-trained
models; the painted shells and pebbles don't, and there adding PlastOPol
always adds false finds (44 -> 66, 52 -> 70). On the Pi a whole analysis of an 85-frame
synthetic survey (3 m^2) took 37 s with `zoom-n640` and 65 s with
`tacobepli-s640-flip` (+25 % vs +10 % on that survey): both are cheap next
to the drive, so speed doesn't decide. `zoom-n640` stays as `trash.pt`
for now; at the Pi's conf ~0.2 it overcounts the synthetic beach (+47 % at
0.3), so `[analysis] thresh` 0.5 matters. Put `tacobepli-s640-flip.pt`
on the Pi too (`analyze.py --weights`) and let the first labelled sand
frames choose.

Findings:

- Trained on TACO, a small YOLO beats the zero-shot models on close-up
  litter and is ~30x faster on the Pi. BePLi alone doesn't transfer (wrong
  scale).
- On the synthetic surveys the litter itself is found well (recall
  0.88-0.95, items rarely counted twice); nearly every false find is a
  natural thing. TACO has no beaches, so it never learned that a shell
  isn't trash; adding BePLi (beach photos where everything unlabelled,
  driftwood and stones included, counts as background) cut those by a
  third without hurting TACO.
- Remaining finds marked "false" that aren't on natural things are real
  items placed 41-45 mm off (odometry drift by the last lane), just past the
  40 mm match tolerance.

## Shells as hard negatives (2026-12-10, in progress)

Shells and pebbles are the main false finds. "Shells in the Wild" (DS-77 on
Hugging Face, MIT, cite Alyssia Scott) is 776 studio photos of single broken
shells on dark felt. `tools/shell_paste.py cut` cuts 673 cleanly (dark shells
the felt threshold only half finds are dropped) and holds out every 8th
(82). `paste` puts 1-4 shells, unlabelled, on 1500 TACO and zoomed-BePLi
training photos (4-15 % of the short side, blurred to the spot's sharpness,
soft shadow, away from labelled litter): `~/datasets/shellpaste`, trained
with `~/datasets/taco_bepli_shells/data.yaml` (TACO + BePLi + shellpaste).

Test (`tools/shell_eval.py`): the 82 held-out shells pasted 389 times on 148
zoomed-BePLi test crops (`~/datasets/shelltest`); a detection on a shell is a
shell taken for trash. Pasted shells may look more out of place than real
ones, so this likely overstates the real rate; it compares models.

| model | shells taken for trash at 0.3 | at 0.5 |
|---|---|---|
| `zoom-n640` (on the Pi) | 53 % | 40 % |
| `tacobepli-s640-flip` | 63 % | 50 % |
| `all3-s640-flip` | 64 % | 51 % |
| `mix-n640-flip` | 52 % | 39 % |

Next: train `tacobepli-s640-flip`'s recipe on `taco_bepli_shells` (GPU) and
score it on this test and every earlier one. Everything is built on the
laptop (outside the repo): cut-outs in `~/datasets/shells/cutouts/{train,test}`,
pasted training photos in `~/datasets/shellpaste`, the shell test in
`~/datasets/shelltest`, and `~/datasets/taco_bepli_shells/data.yaml` (TACO +
BePLi + shellpaste train; TACO val/test). Command:

```
~/dbml/Scripts/python.exe tools/train_detector.py --data ~/datasets/taco_bepli_shells/data.yaml \
  --model yolo11s.pt --name tacobepli-shells-s640-flip --patience 30 \
  --extra flipud=0.5,close_mosaic=10
python tools/shell_eval.py ~/datasets/shelltest data/models/tacobepli-shells-s640-flip.pt
```

## Earlier: zero-shot trials (Nov 2026, on indoor and backyard frames)

YOLOE-11l with text prompts was the best: 14 s/frame at 1280 on the Pi
(4 s at 640, missing one item), cleanest boxes, weak on zip ties (split
into several boxes); thin plastic fools every model. Ruled out: OWLv2
(19 s, zip ties as "twig"), YOLO-World (found nothing), Grounding DINO /
MM-GDINO / LLMDet (32 s, weak or junk boxes), YOLOE prompt-free, a
HuggingFace litter YOLOv8n, Florence-2 (never finished). SAM 3 (ungated
mirror `jetjodh/sam3`; facebook/sam3 access pending) boxed a wrapper and
paper scraps and skipped twigs on backyard frames, but split the wrapper
and once boxed the whole frame; 27 s/frame on the laptop CPU.

## Next

1. Label real frames: run a sand survey (or `capture.py` over real trash
   and shells), `analyze.py`, then `label.py` on the survey to fix the boxes.
   That gives the first real test set; also train on it (with natural
   things left unlabelled as hard negatives).
2. If natural debris stays the problem, add more beach background: real
   frames without trash, or crops of BePLi at our scale. Pasted shells
   (above) are being tried.
