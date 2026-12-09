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

Both are turned into one class ("trash") with a random 150-image test split.
Cite BePLi (JAMSTEC, BePLi Dataset v2, SEANOE, doi:10.17882/96963) and TACO
(Proença & Simões 2020, arXiv:2003.06975) in anything published.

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
   frames without trash, or crops of BePLi at our scale.
