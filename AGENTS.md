# DuneBroom v2

Tracked rover that surveys a beach plot with a downward camera and reports
trash density (items/m²). Measures only; does not collect. v1 (trash
collector) is deleted; ignore it. Project site source: `../DuneBroom-Website`.
Information in the website might not be up to date.
The research plan (`docs/DuneBroom Project Plan.pdf`, Oct 2026) is a rough
draft; drop requirements that don't serve the goal. Read it if useful, but
parts are outdated (e.g. one-way lanes, detection during the drive, YOLOv8,
no IMU): this file wins where they disagree.
Looking at a picture of the robot from the dunebroom website can be helpful, ask me for
other pictures if needed

## Rules

- No AI co-author trailers (`Co-Authored-By:` etc.) or "Generated with ..."
  lines in commits or PR descriptions.
- Motors: the user must confirm before any command that moves them, so
  they can put the rover somewhere clear (on the floor or tracks up, as
  the test needs).
- Never set `closed_loop = true` while encoders are broken: the driver then
  runs both motors at full power regardless of channel.
- Update **Status** below in the same commit as the work it describes.
- If a tool or workflow default gets in the way of the work (slow, indirect,
  pointless here), say so plainly and propose the better way; don't silently
  work around the user. The user's explicit choices override those defaults.
- Logbook: `docs/LOG.md`, one short entry per day, newest at the top (`## date — ~N h`, then a
  few high-level bullets). Update it with each day's work; no details there.
  Keep this file to current state: history goes in the log and commits.

## Hardware (measured)

- Raspberry Pi 5 (8 GB), hostname `neev-rpi5-green`, user `groverneev`, repo at
  `~/DuneBroom-Code`. Debian 13, Python 3.13, OpenCV 4.10, arduino-cli + avr
  core; ML venv at `~/dbml` (torch CPU, transformers, ultralytics). Add any
  package needed; act like you own the Pi.
- Elegoo Uno R3 on USB (`/dev/serial/by-id/*Arduino*`), I2C to a Hiwonder
  4-ch encoder motor driver V1.4 at 0x34.
- Two JGB37-3865-520 motors (45:1, 12 V, 150 RPM) with encoder boards.
  **Right track = M3 (ch 2), left track = M4 (ch 3)**, positive = forward.
  Driver ports M3/M4 have mirrored pin labels: M4 = M+ VCC A B GND M- top to
  bottom, M3 the reverse. Count plug holes from the M+ end.
- **Encoders: one channel per motor is dead** (left A, right B), so the
  driver's decoder reads 0 and its speed mode spins both motors flat out.
  Driver runs open-loop PWM (~30% doesn't move, 60% is slow); the Uno counts
  each motor's live channel on D2/D3 (firmware v7) for distance moves.
- Motor power: Hiwonder 11.1 V 6000 mAh pack (own charger), ~12.5 V full.
- Pi power: SunFounder PiPower 5 UPS HAT (I2C 0x5c) with a 7.4 V 2000 mAh
  pack, ~2 h runtime idle. Charge via the HAT's USB-C **INPUT** port, never
  the Pi's own USB-C (DIP CHARGE SEL both ON = 20 W); Anker Nano power bank
  there for long days. Buzzer beeps when input is unplugged (normal).
  `pipower5 -a` full status; safe shutdown at 10 %; dashboard on :34001.
  Official Active Cooler fitted: no throttling under full load.
- IMU: Adafruit LSM9DS1 (the BNO055 order came as this twice; kept it).
  I2C bus 1 with the PiPower HAT: accel/gyro 0x6B, mag 0x1E (WHO_AM_I
  0x68 / 0x3D). VIN -> pin 1 (3.3 V), SDA -> 3, SCL -> 5, GND -> 6.
  Raw sensor, no on-chip fusion: the Pi integrates gyro Z (clockwise seen
  from above = negative Z, so yaw = -gz) and re-zeroes bias while stopped;
  magnetometer unused. Mount flat, chip up, on rigid chassis away from
  heat. Header soldered and wired 2026-12-10 (GND joint may be hollow:
  reflow if readings drop out).
- Camera: Logitech C920 PRO (USB, `/dev/v4l/by-id/usb-046d_HD_Pro_Webcam_C920_*-index0`),
  pointing down, hot glued. MJPG up to 1920x1080@30; manual exposure (100 us
  units), gain, focus (fixed 45), white balance. `rover/camera.py` locks
  them (auto settles, then frozen at `target_brightness`, exposure capped by
  `[camera] exposure_max`).

## Working on the robot

- **Two ways in.** (1) Laptop: code written there, pushed to `main`, then
  `git pull` on the Pi over SSH: `ssh dunebroom` (laptop `~/.ssh/config`,
  key `~/.ssh/dunebroom_pi`, host `neev-rpi5-green.local`). (2) Phone only
  (field): T3 Code on the phone, through T3 Connect, to the Pi's own T3
  environment (`7f7b1199-3089-4593-bf7a-705316869cf1`), project "DuneBroom
  (rover)". The agent then runs **on the Pi**: run commands directly, read
  frames straight from `data/`, commit and push from the Pi (git uses `gh`
  for credentials via `gh auth setup-git`; without it a push hangs).
- **Pi boot:** desktop autologin, then `~/.config/autostart/t3code.desktop`
  opens the T3 desktop app, which runs the server + T3 Connect (no `t3 up`
  service). Always headless: `video=HDMI-A-1:1920x1080@60D` in cmdline.txt
  forces a display; view the desktop with AnyDesk from the phone. The login
  keyring has a blank password so T3 isn't blocked by an unlock prompt
  (tokens are unencrypted on the SD card). Sudo needs no password
  (`/etc/sudoers.d/010_groverneev-nopasswd`); the login password is unchanged.
  The C920's microphone is disabled in WirePlumber
  (`~/.config/wireplumber/wireplumber.conf.d/50-disable-c920-mic.conf`):
  AnyDesk streamed it as noise to the phone. Video is unaffected.
- **Wi-Fi** (power saving off): home `marketwizard` (priority 0), then the
  field hotspots at priority -1: iPhone (connection `hotspot`; only
  advertises while its Personal Hotspot screen is open; turn on Maximize
  Compatibility if the Pi doesn't join) and Pixel (`pixel`, SSID
  `Pixel_5070`; SSH by name works). The agent needs internet through the
  hotspot.
- The user watches motor tests in person and reports what moved.
- Tools: `tools/preflight.py` checks Arduino, batteries, camera, ground
  texture, temperature and disk (no motors). `tools/survey.py plan|run
  --width W --length L` (metres; `--dry-run` uses `rover/sim.py`,
  `--no-gyro` steers by encoders only; run in `tmux`, a dropped session
  stops it cleanly). `tools/drive_capture.py --seconds S [--speed P]` drives
  straight while recording (moves motors). `tools/capture.py` saves locked
  frames + odometry to `data/captures/` (gitignored).
  `tools/contact_sheet.py data/captures/<run>` makes labelled sheets for
  counting trash by eye (ground slides top to bottom driving forward; an
  item stays in view ~4 frames at 5 fps). `tools/live_view.py` streams the
  camera to http://neev-rpi5-green.local:8000 with a tilt readout (`--snap
  S` saves lens views); `tools/camera_cal.py` calibrates with
  `docs/checkerboard_25mm.pdf`. `tools/ground_shift.py live|pair|replay`,
  `tools/imu.py`, `tools/power.py`, `tools/detect_trial.py`.
  After a survey: `tools/analyze.py data/surveys/<run>` counts items once and
  writes `analysis/` (density, items.csv, map.png, items.jpg);
  `tools/survey_eval.py` scores it against `truth.json`;
  `tools/synth_survey.py` films a painted beach with the simulated rover
  (truth + oracle boxes included) to test all of that without hardware.
  `tools/field.py` (phone page, :8080): all surveys with count/density,
  map, start an analysis (no motors), review and label each survey; the
  same review/label pages also run alone:
  `tools/review_items.py <run>` (:8002): tap counted items
  that aren't trash -> checked density + precision in minutes.
  `tools/label.py DIR` (:8001) checks/fixes the detector's boxes frame by
  frame into DIR/labels.json (COCO, for detect_eval and training via
  `coco_to_yolo.py`).
  `tools/flash.sh` uploads `firmware/dunebroom_motor` (serial protocol at
  the top of the sketch); `tools/rover_cli.py` and `tools/diag_*.py` test
  motion (`diag_i2c_wiggle.py` hunts loose Uno-driver wires).
- Tests: `python3 tests/test_gyro.py`, `tests/test_survey.py`,
  `tests/test_ground_shift.py`, `tests/test_detect_eval.py`,
  `tests/test_analysis.py`, `tests/test_camera.py`, `tests/test_survey_camera.py`,
  `tests/test_coco_to_yolo.py` (no pytest); also run on the laptop.
- Track wiring and calibration live in `config/rover.toml`; recalibrating
  never needs a reflash (firmware works in encoder ticks).

## Decisions

- Survey: rover starts at a marked plot corner facing lane 1; plot size is
  entered; position comes from odometry (and later image ground-shift).
- Serpentine lanes (back and forth), not same-direction lanes: half the driving.
- Drive first, analyze after: during the survey only capture frames + odometry;
  detection, de-duplication and density run as a batch on the Pi afterwards.
  The same code replays saved surveys on a laptop.
- Everything runs on the Pi with no internet; only model training is off-board.
- Arduino owns motor safety: 600 ms watchdog (Pi heartbeat), stall stop,
  non-blocking moves.

## Rough Roadmap

1. Motion: accurate drive/turn by distance (encoders work via the Uno; needs calibration).
2. Capture: locked camera settings, frames saved with timestamps + odometry.
3. Camera calibration: px/cm, footprint, lens distortion -> config.
4. Dry-run lanes without ML; check coverage/area; these frames become training data.
5. Ground shift via phase correlation; surveyed-area accumulation.
6. Debris detector: try zero-shot open-vocabulary models (SAM 3, Grounding
   DINO, OWLv2...) first, measured on a small hand-labelled beach set. Train
   a small model (pre-labelled by the zero-shot one) only if that falls short.
   May run on the laptop if too slow for the Pi.
7. Count each item once (new-ground strips + lane bands).
8. Results: density, per-item CSV, detection map, summary JSON.
9. Evaluation tools: ground-truth format, replay, precision/recall, MAPE, CV.
10. Some form of Field UI (`tools/field.py`: results, review, labels)

## Status (2026-12-23)

- **Fair approval:** the project is listed as "Application accepted" (may
  begin) on the fair's status page, checked 2026-12-23. Its rules say to
  check with the review committee (SRC) before significant changes to the
  approved plan (usually answered within a day). Ask about ours before
  scored tests: serpentine lanes, detection after the drive, counting by
  mapped position, YOLO11, added gyro.
- **Tools vs the plan's criteria, to fix before scored tests:**
  `survey_eval.py` matches within 40 mm (plan: 1 cm or half the item) and
  reports no recall per size group; a 5 mm item is ~26 px in a frame but
  ~9 px at the detector's 640 input (try `--imgsz` or tiling);
  `match_mm = 30` can merge separate items closer than 3 cm.
- **Next:** a short floor survey with the gyro (checks the new
  turn-time recording on hardware); sand calibration matters more than
  hardwood (`ticks_per_mm` changed stops with firmware v7: recheck there). On the beach, analyse each
  survey with both models on the Pi (`field.py` has a model choice:
  other models go to `an-<model>/` and the page lists their counts). First sand session, in order: `preflight.py`,
  hand-push `ground_shift.py live` ~1 m along a tape, small survey in tmux
  (`survey.py run --width 1 --length 2 --no-gyro --label sand1`, user
  confirms in person), `capture.py --snapshot` over real trash and shells.
  Then on the Pi: `~/dbml/bin/python tools/analyze.py data/surveys/<run>
  --pose hybrid` (prints the forward image edge and slip: fix
  `image_forward`, then rerun with `--pose visual`), `review_items.py` (real
  precision), `label.py` (first real test set).
- **Motion (1):** drive by distance works: ticks_per_mm 5.36 on hardwood
  (measured with firmware v6; recheck, and on sand). Open-loop, the left
  track runs ~4% ahead. Firmware v7 fixed stops: v6 also zeroed the
  driver's speed register, and about a third of stops then kept the old
  PWM for up to 0.45 s (likely the "lost stop" once blamed on a loose
  wire). Turns: settled angle = (ticks - 41) / 7.36, single turns scatter
  ~±8%, the chassis slides on ~0.35 s after the tracks stop.
- **Gyro (hardware, hardwood):** LSM9DS1 bias -0.2 deg/s, noise 0.07
  deg/s, still drift ~0.05 deg/min, a hand-made 360 read 358.7. One first
  run calibrated a bogus -10 deg/s bias (moved while calibrating?).
  `rover/heading.py` turns to absolute headings: encoder turn, wait until
  the gyro reads still, then corrections (learns the turn ratio and the
  extra ~2.5 deg small corrections move). 48 turns at speed 60/70: all
  within 1.5 deg, ~2.6 moves and ~2.2 s each, 0 read errors. Motors
  running (steady spins): 0.25 s windows vary 1.3-82 deg/s, far over
  `STILL_MAX_SD` 0.25, so bias updates can't happen while moving; peaks
  191 deg/s (saturation cutoff 235). `preflight.py` checks the gyro.
  Turns in place creep: ~200 test turns brushed a wall. Not yet
  measured: sand.
- **Capture (2):** 5 fps 1080p frames + odometry. Lock meters to brightness
  120, exposure cap 2 ms. Surveys now re-meter gain/exposure at each
  segment stop when a frame is >30% off target (`Camera.relevel`; focus and
  white balance stay; logged as `relevel` events, exposure/gain per frame in
  frames.csv): simulated only, check shade -> sun on the beach. Blur while
  moving (sharpness ~250 vs ~1100 still) comes mostly from camera shake;
  the analysis picks the sharpest frame per spot.
- **Camera calibration (3) done:** `config/camera_calibration.json`. Camera
  269 mm up, level within 0.6 deg; a frame sees 374 x 210 mm at 0.194
  mm/px; fit RMS 0.94 px. If the camera moves: `live_view.py --snap S`, then
  `camera_cal.py solve --session S --height-mm H` (tape-measured height;
  flat views alone can't fix the focal length), then `ground`.
- **Survey runner (4), simulated only:** `rover/survey.py` plans serpentine
  lanes from the camera footprint (20% side overlap), drives 500 mm
  segments steering back onto the lane line by odometry, checks the power
  guard (Pi 12 %, motor 10.5 V) between moves, saves frames.csv,
  events.jsonl and summary.json under `data/surveys/`. Dry runs end within
  ~3 cm of plan; with `--no-gyro` up to ~30 cm off. To measure:
  Camera measured 310 mm ahead of the turning centre (turn-in-place
  frames, 2026-12-10), so lane ends drive 620 mm extra. Frames are saved
  at 15 fps while turning (`turn_fps`; 5 fps the view swung ~130 mm per
  frame, too far for the image heading); the Pi keeps up. Stopping every
  segment may be jerky.
- **Ground shift (5) started:** `rover/ground_shift.py` measures slide +
  rotation between frames (Fourier-Mellin + phase correlation);
  `GroundTracker` sums them against a key frame. Synthetic sand ~0.1 mm per
  pair; ~0.2 s per pair on the Pi. Limits: slide under ~100 mm per frame;
  blank ground (response < 0.05) holds the pose. Next: hand-push along a
  tape to find which image direction is forward and check scale.
- **Detector (6):** details and numbers in `docs/detector.md`. Zero-shot
  models (YOLOE-11l best) are too slow on the Pi (4-15 s/frame) and weak on
  thin plastic. Own model: YOLO11s trained on the PC on TACO (close-up
  litter, CC BY 4.0) + BePLi (beach photos; its driftwood and stones teach
  background): `data/models/tacobepli-s640-flip.pt`, F1 0.56 on TACO test
  (YOLOE 0.42). On the Pi too: a full analysis of an 85-frame survey
  takes 65 s (37 s with `trash.pt`). On synthetic surveys it finds ~90 % of the litter;
  most errors are natural things (shells, pebbles) taken for trash. Real
  labelled beach frames are the bottleneck: they set `[analysis] thresh`
  and are the only real test. `tools/detect_trial.py` runs any model on
  images, `tools/detect_eval.py` scores against COCO labels,
  `tools/train_detector.py` trains and scores.
- **Analysis (7-9), synthetic only:** `rover/analysis.py` picks lane frames
  spaced to see all ground once (sharpest per spot, ~3 of 8), detects, maps
  boxes to plot mm (lens model + pose), joins sightings of one item within
  a lane and across lanes, decides which lane owns ground two lanes saw,
  and divides by the ground actually seen. With true boxes: count within
  1-2 % with the gyro. Without it lanes skew ~20 deg (count 15-30 % off);
  `--pose hybrid` (heading from image rotation, mount independent) brings
  that to +4-8 %, `--pose visual` (distance from images too) also cancels
  track slip (10 % slip: density -6 % vs -11 %). Both print which image
  edge the ground says is forward and image/encoder distance (slip).
  On hardware: image rotation matched the gyro within 0.3 deg over 12
  turn steps, and `image_forward = "top"` is confirmed.
- **Detector on the Pi now:** `data/models/trash.pt` there is a YOLO11n
  trained overnight on BePLi crops zoomed to our scale
  (`coco_to_yolo.py --zoom N`, recipe `tools/train_night.py`): F1 0.59 /
  count error 32 % on zoomed BePLi test crops, 0.24 s/frame at 640, conf
  ~0.2. Boxes wrappers and paper on backyard frames, skips leaves, misses
  thin black zip ties. Compared on every test (`docs/detector.md`): no
  model wins everywhere; on the synthetic beach it counts like
  `tacobepli-s640-flip` (+20 % vs +19 % at 0.5) and is faster, so it
  stays for now. Use thresh 0.5, not 0.2 (+47 % there). Adding PlastOPol
  helps on PlastOPol but adds false finds on shells and pebbles.
- **Shells (in progress):** held-out shells pasted on beach crops: every
  current model calls 39-51 % of them trash at 0.5 (`tools/shell_eval.py`).
  Training set with shells pasted as background is built
  (`tools/shell_paste.py`, `docs/detector.md`); training waits for the GPU (command in `docs/detector.md`).
- **Phone-only control works** from a cold boot on home Wi-Fi; untested with
  only the hotspot around (home has priority, so test away from home).
- **Watch:** I2C between Uno and driver (a loose SDA wire once lost a stop;
  rewired, firmware v6 retries; glue the wires). Wi-Fi drops (power saving
  now off).
- **To do:** chassis mount for the Pi + HAT; try the Anker on the HAT.
- **Blocked:** nothing.
