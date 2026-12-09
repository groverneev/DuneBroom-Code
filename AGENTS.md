# DuneBroom v2

Tracked rover that surveys a beach plot with a downward camera and reports
trash density (items/m²). Measures only; does not collect. v1 (trash
collector) is deleted; ignore it. Project site source: `../DuneBroom-Website`.
Information in the website might not be up to date.
The research plan is a rough draft; drop requirements that don't serve the goal.
(You don't have this plan)
Looking at a picture of the robot from the dunebroom website can be helpful, ask me for
other pictures if needed

## Rules

- No AI co-author trailers (`Co-Authored-By:` etc.) or "Generated with ..."
  lines in commits or PR descriptions.
- Motor tests: tracks off the ground, and the user must confirm before any
  command that moves motors.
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
  each motor's live channel on D2/D3 (firmware v6) for distance moves.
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
  heat. Header **not soldered yet**: press-fit contact drops out.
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
  `tools/review_items.py <run>` (phone page, :8002): tap counted items
  that aren't trash -> checked density + precision in minutes.
  `tools/label.py DIR` (:8001) checks/fixes the detector's boxes frame by
  frame into DIR/labels.json (COCO, for detect_eval and training via
  `coco_to_yolo.py`).
  `tools/flash.sh` uploads `firmware/dunebroom_motor` (serial protocol at
  the top of the sketch); `tools/rover_cli.py` and `tools/diag_*.py` test
  motion (`diag_i2c_wiggle.py` hunts loose Uno-driver wires).
- Tests: `python3 tests/test_gyro.py`, `tests/test_survey.py`,
  `tests/test_ground_shift.py`, `tests/test_detect_eval.py`,
  `tests/test_analysis.py`, `tests/test_camera.py`, `tests/test_survey_camera.py`
  (no pytest); also run on the laptop.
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
10. Some form of Field UI

## Status (2026-12-09)

- **Next:** solder the LSM9DS1 header (VIN, 3V3, GND, SCL, SDA), then
  `tools/imu.py watch` still (drift, noise: tune `CALIBRATE_MAX_SD` and
  the `STILL_*` thresholds in `rover/imu.py`) and with hand turns (sign;
  a 360 deg turn checks scale), then `turn`. Before the beach: pull on the
  Pi, copy `data/models/tacobepli-s640-flip.pt` from the PC to the Pi as
  `data/models/trash.pt`. First sand session, in order: `preflight.py`,
  hand-push `ground_shift.py live` ~1 m along a tape, small survey in tmux
  (`survey.py run --width 1 --length 2 --no-gyro --label sand1`, user
  confirms in person), `capture.py --snapshot` over real trash and shells.
  Then on the Pi: `~/dbml/bin/python tools/analyze.py data/surveys/<run>
  --pose hybrid` (prints the forward image edge and slip: fix
  `image_forward`, then rerun with `--pose visual`), `review_items.py` (real
  precision), `label.py` (first real test set).
- **Motion (1):** drive by distance works: ticks_per_mm 5.36 on hardwood,
  straight and repeatable (recheck on sand). Turns 7.54 ticks/deg but skid
  turns scatter ~±10%, too much for lane ends; open-loop, the left track
  runs ~4% ahead. Fix is the gyro: `rover/imu.py` (LSM9DS1: gyro Z at 238 Hz
  integrated on the Pi, bias measured still at start and nudged in still
  moments, unwrapped clockwise yaw; dropouts, chip resets and saturation
  raise ImuError so turns stop; fake-bus tests only) and `rover/heading.py` (encoder turn, then gyro
  corrections; turns to absolute headings) are written, simulated only
  (98% of turns within 1.5 deg).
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
  `[survey] camera_ahead_mm`. Stopping every segment may be jerky.
- **Ground shift (5) started:** `rover/ground_shift.py` measures slide +
  rotation between frames (Fourier-Mellin + phase correlation);
  `GroundTracker` sums them against a key frame. Synthetic sand ~0.1 mm per
  pair; ~0.2 s per pair on the Pi. Limits: slide under ~100 mm per frame;
  blank ground (response < 0.05) holds the pose. Next: hand-push along a
  tape to find which image direction is forward and check scale.
- **Detector (6) trial:** `~/dbml/bin/python tools/detect_trial.py --model
  ... IMG...` into data/detect/. On an indoor test scene YOLOE-11l text
  prompts is the lead (14 s/frame at imgsz 1280, cleanest boxes, but weak
  on zip ties); thin plastic fools every model. Ruled out: OWLv2 (19 s, zip
  ties as "twig"), YOLO-World (nothing), Grounding DINO / MM-GDINO / LLMDet
  (32 s, weak or junk boxes), YOLOE prompt-free, HF litter YOLOv8n,
  Florence-2 (never finished). SAM 3 (`--model sam3`) runs from the ungated
  mirror `jetjodh/sam3` (facebook/sam3 access still pending): on backyard
  frames it boxed the wrapper and paper scraps and skipped twigs, but split
  the wrapper into overlapping boxes and once boxed the whole frame; 27
  s/frame on the laptop CPU, Pi untimed. YOLOE on the Pi: 15 s/frame at
  1280 (splits zip ties into several boxes), 4 s at 640 (misses one).
  `tools/detect_eval.py GT.json detections.json [--merge]` scores against
  COCO labels (precision/recall/count error; `--merge` joins overlapping
  boxes into one item). **Own detector (2026-12-09, docs/detector.md):**
  BePLi turned out to be wide landscape photos (items ~13 px) and doesn't
  transfer; TACO (close-up litter, CC BY 4.0) does. YOLO11s trained on TACO
  + BePLi (BePLi's driftwood and stones as background) on the PC:
  `data/models/tacobepli-s640-flip.pt`, F1 0.56 on TACO test vs 0.42 for
  YOLOE; on synthetic surveys count +10 to +27 % at thresh 0.5, nearly all
  from natural things (painted shells, pebbles) taken for trash. Not on the
  Pi yet: copy it there as `data/models/trash.pt` (est. ~0.9 s/frame at
  640). Real labelled beach frames (`label.py`) are now the bottleneck:
  they set the threshold and are the only real test.
- **Analysis (7-9), synthetic only:** `rover/analysis.py` picks lane
  frames spaced to see all ground once (sharpest per spot, ~3 of 8),
  detects, maps boxes to plot mm (lens model + odometry; `[analysis]
  image_forward = "top"` is from the contact sheets, unconfirmed), joins
  sightings within a lane, and gives each lane the band nearest its line;
  density = items / ground actually seen. On synthetic plots with true
  boxes: count within 1-2% with the gyro. Without it, turn scatter skews
  lanes ~20 deg (count 15-30% off, much of the plot unseen); `analyze.py
  --pose hybrid` takes headings from image rotation between frames (mount
  independent) and distance from encoders: end heading within 0.5 deg,
  count +4-8% on what was seen. `--pose visual` also takes distance from
  the images (track slip on sand: with 10% slip density -6% vs -11%, items
  placed within 9 mm vs 31 mm). hybrid/visual print which image edge the
  ground says is forward and image/encoder distance: run hybrid on the first
  sand survey to confirm `image_forward` and measure slip, then use visual.
- **Phone-only control works** from a cold boot on home Wi-Fi; untested with
  only the hotspot around (home has priority, so test away from home).
- **Watch:** I2C between Uno and driver (a loose SDA wire once lost a stop;
  rewired, firmware v6 retries; glue the wires). Wi-Fi drops (power saving
  now off).
- **To do:** chassis mount for the Pi + HAT; try the Anker on the HAT.
- **Blocked:** nothing.
