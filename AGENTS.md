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
  Keep this file to current state.

## Hardware (measured)

- Raspberry Pi 5 (8 GB), hostname `neev-rpi5-green`, user `groverneev`, repo at
  `~/DuneBroom-Code`. Debian 13, Python 3.13, pyserial, arduino-cli + avr core.
  No OpenCV/ultralytics yet (we can add any package needed; act like you own the pi
  and feel free to do what you need on it)
- Elegoo Uno R3 on USB (`/dev/serial/by-id/*Arduino*`), I2C to a Hiwonder
  4-ch encoder motor driver V1.4 at 0x34. Battery ~12.5 V.
- Two JGB37-3865-520 motors (45:1, 12 V, 150 RPM) with encoder boards.
  **Right track = M3 (ch 2), left track = M4 (ch 3)**, positive = forward.
- **Encoders: one channel per motor is stuck low** (bench test 2026-11-22):
  left A dead / B live, right B dead / A live; LEDs on. The driver's
  quadrature decode therefore reads 0. In encoder motor type the driver
  ignores PWM, and speed mode on any channel spins both motors flat out.
  Firmware runs open-loop PWM: ~30% doesn't move the tracks, 60% is slow.
  Driver ports M3/M4 have mirrored pin labels: M4 = M+ VCC A B GND M- top to
  bottom, M3 the reverse. Count plug holes from the M+ end.
- Pi power: SunFounder PiPower 5 UPS HAT (I2C 0x5c, fw 2.0.9) on the GPIO
  header, 7.4 V 2000 mAh pack. Charge via the HAT's USB-C **INPUT** port (PD,
  negotiates 15 V), never the Pi's own USB-C. CHARGE SEL DIP both ON = 20 W
  (~2.35 A measured); with 96 W charger the HAT draws ~26 W total. Pi draws
  ~4.5 W idle, ~10 W at 4-core stress; ~1 A from the pack at idle on battery
  (~2 h runtime from full). Buzzer beeps when input is unplugged (normal).
  `pipower5` CLI 1.2.3 (`-a` full status, `-bp` %, `-ichg`, `-ii`);
  `pipower5.service` enabled, safe shutdown at 10 %; dashboard on :34001.
  I2C was enabled with raspi-config. `dtparam=uart0=on` (2026-11-26) gives
  `/dev/ttyAMA0` on GPIO14/15 for the BNO055; serial0/console stay on the
  debug port (ttyAMA10). Long days: Anker Nano power bank on the
  INPUT port. Motors stay on the Hiwonder 11.1 V 6000 mAh pack (separate charger).
- Camera: Logitech C920 PRO (USB, `/dev/v4l/by-id/usb-046d_HD_Pro_Webcam_C920_*-index0`),
  pointing down. MJPG up to 1920x1080@30. Has manual exposure (100 us units),
  gain, focus 0-250 (~45 at current height), white balance 2000-6500 K.
  `rover/camera.py` locks them (auto settles, then frozen; exposure capped by
  `[camera] exposure_max`). OpenCV 4.10 (python3-opencv) installed on the Pi.

## Working on the robot

- **Two ways in.** (1) Laptop: code written there, pushed to `main`, then
  `git pull` on the Pi over SSH (below). (2) Phone only (field): T3 Code on
  the phone, through T3 Connect, to the Pi's own T3 environment, project
  "DuneBroom (rover)" at `~/DuneBroom-Code`. Then the agent runs **on the
  Pi**: run commands directly (no `ssh dunebroom`), read frames straight
  from `data/`, commit and push from the Pi (git uses `gh` for GitHub credentials, set
  with `gh auth setup-git`; without it a push hangs after a reboot). Field
  setup: turn on the phone hotspot, power the Pi; it joins the hotspot and
  opens the T3 desktop app at boot (desktop autologin; the app is started by
  `~/.config/autostart/t3code.desktop` and runs the server + T3 Connect;
  `t3 status` shows T3 Connect on). No background service (`t3 up`): the
  app owns the server. Always headless: `video=HDMI-A-1:1920x1080@60D` in
  cmdline.txt forces a display, so the desktop runs with no monitor; view
  it with AnyDesk from the phone. The login keyring has a blank password
  (2026-11-28) so it unlocks at autologin; otherwise a password prompt
  blocks T3 at boot (tokens are unencrypted on the SD card). Needs internet through the hotspot for the
  agent. Sudo needs no password (below).
- `tools/drive_capture.py --seconds S [--speed P]` drives straight while
  recording (moves motors: user confirms first);
  `tools/contact_sheet.py data/captures/<run>` makes labelled sheets for
  looking through frames (count trash by eye: ground slides top to bottom
  when driving forward, an item stays in view ~4 frames at 5 fps).
- `tools/capture.py` saves locked frames + odometry to `data/captures/`
  (gitignored); `tools/camera_cal.py` calibrates the camera with
  `docs/checkerboard_25mm.pdf`; `tools/live_view.py` streams the camera to
  http://neev-rpi5-green.local:8000 with a live tilt readout for aiming (`--snap S` auto-saves lens views); `tools/imu.py` checks the BNO055 and runs
  gyro turns; `tools/ground_shift.py live|pair|replay` tracks the camera over
  the ground from images alone; `tools/power.py` shows both batteries; `tools/diag_i2c_wiggle.py`
  hunts loose Uno-driver wires.
- `tools/survey.py plan|run --width W --length L` (metres) plans/runs a
  survey; `run --dry-run` uses the simulated rover (`rover/sim.py`);
  `--no-gyro` steers by encoders only. A dropped SSH session stops it cleanly
  (motors stop, summary saved); run it inside `tmux` to survive drops.
  `tools/preflight.py` checks Arduino, batteries, camera, ground texture,
  temperature and disk before a run (no motors).
- Pi sudo needs no password (`/etc/sudoers.d/010_groverneev-nopasswd`,
  2026-11-28; delete it to undo). The login password is unchanged. Wi-Fi
  power saving is off (`/etc/NetworkManager/conf.d/wifi-powersave-off.conf`).
  Wi-Fi: home (`marketwizard`, priority 0) and the user's iPhone hotspot
  (connection `hotspot`, priority -1, added 2026-11-28) and the Pixel hotspot
  (`pixel`, SSID `Pixel_5070`, priority -1; SSH by name works on it) for the field. The
  iPhone only advertises while its Personal Hotspot screen is open; if the
  Pi doesn't join, turn on Maximize Compatibility. In the field, if the
  laptop isn't on the hotspot, use T3 on the phone (above) instead of SSH.
- Tests: `python3 tests/test_gyro.py`, `tests/test_survey.py`, `tests/test_ground_shift.py`
  (no pytest). The laptop has pyserial and opencv-python-headless (installed
  2026-11-28), so they also run there.
- `tools/flash.sh` uploads `firmware/dunebroom_motor` (serial protocol is
  documented at the top of the sketch). `tools/rover_cli.py` and
  `tools/diag_*.py` test motion.
- Laptop agents reach the Pi by SSH: `ssh dunebroom` (laptop `~/.ssh/config`,
  key `~/.ssh/dunebroom_pi`, host `neev-rpi5-green.local`; set up again
  2026-11-28). The Pi's T3 environment is `7f7b1199-3089-4593-bf7a-705316869cf1`. The user watches motor tests in person and reports what moved.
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

## Status (2026-11-28)

- **Now:** motion calibrated on hardwood: ticks_per_mm = 5.36 (933.5 mm,
  straight, repeatable). Turns: 7.54 ticks/deg, but skid turns scatter
  ~+-10% run to run (4 x 90 deg came out 450 deg). Encoder-only turning
  isn't accurate enough for lane ends. Fix: Adafruit BNO055 IMU ordered
  2026-11-25 (arrives ~11-29); plan to wire it to the Pi in UART mode (PS1
  high) to avoid Pi I2C clock-stretching trouble. Code ready, untested on
  hardware: `rover/imu.py` (UART, IMUPLUS mode, unwrapped clockwise yaw) and
  `rover/heading.py` (encoder turn, then gyro-measured corrections; learns
  the measured/commanded ratio; turns to absolute headings; lanes driven in
  segments re-squared between them). Simulated: 98% of turns within 1.5 deg.
  Pi UART enabled. Sunday: wire it, `tools/imu.py watch`, then `turn`.
  Recheck distance on sand.
- **Camera calibration (roadmap 3) done 2026-11-28:** `config/camera_calibration.json`.
  Camera 269 mm above the floor (tape: 270), level (<0.6 deg both ways), one
  frame sees 374 x 210 mm at 0.194 mm/px; C920 at 1080p ~70 deg wide, small
  distortion, fit RMS 0.94 px; `[camera] focus` fixed at 45. Fitted from 19 flat
  floor views with the focal length set by the tape-measured height
  (`solve --height-mm`): flat views alone can't fix focal length, and tilted
  views of the loose paper bent (RMS 6.6 px). Camera hot glued afterwards;
  `aim` recheck unchanged (269 mm, 0.5 deg). Redo if the camera moves:
  `live_view.py --snap S`, `solve --session S --height-mm H`, `ground`.
- **Ground shift (roadmap 5) started 2026-11-28:** `rover/ground_shift.py`
  measures camera slide + rotation between frames (undistort at half size,
  Fourier-Mellin rotation, then phase correlation), and `GroundTracker` adds
  them up against a key frame (no drift standing still). Synthetic sand:
  0.13 mm / 0.03 deg per pair; 400 mm lane + 90 deg turn + 200 mm ends 0.9 mm
  / 0.1 deg off. Real floor standing still 15 s: 0.2 mm. Pi: ~0.2 s per
  pair, fine for the batch after a survey. Limits: per-frame slide must stay
  under ~100 mm (half the 210 mm view; 5 fps at 280 mm/s = 56 mm); blank
  ground gives response < 0.05 (counted as weak, pose held). Next: push the
  rover by hand a taped distance (`live`) to find which image direction is
  forward and check the scale; then replay a driven capture vs encoders.
- **Detector trial (roadmap 6) started 2026-11-28:** ML venv on the Pi at
  `~/dbml` (system site packages + torch 2.15 CPU, transformers, ultralytics);
  `~/dbml/bin/python tools/detect_trial.py --model owlv2|yoloworld IMG...`
  boxes trash (red) vs natural prompts (green) into data/detect/. First indoor
  scene (wood floor, zip ties, tennis ball, leaves): OWLv2 base 19 s/frame on
  the Pi, found the ball (0.62) and all 3 leaves, but called zip ties
  "twig"; YOLO-World v2-s 3.4 s, found nothing above 0.05; Grounding DINO
  base 32 s, leaves 0.41-0.43, zip ties as "cable tie" but only 0.11-0.17,
  ball mislabelled "cigarette butt" (still trash), duplicate boxes. Then:
  YOLOE-11l text prompts 14 s at imgsz 1280, cleanest (ball 0.53, leaves,
  2 zip ties as "cable tie" 0.2-0.3, missed the long one, no junk boxes);
  MM-Grounding-DINO base 32 s, ball 0.75 but zip ties "twig"; LLMDet base
  32 s, similar plus many small boxes; YOLOE prompt-free ("sphere", "tree
  frog") and the HF litter YOLOv8n (one half-frame box) useless; Florence-2
  never finished a frame on the Pi (>15 min), dropped. Lead: YOLOE (try
  imgsz 640 for speed, visual prompts for thin plastic). SAM 3
  (`--model sam3`) written, untested: HF token saved on the Pi but the
  facebook/sam3 license isn't approved yet (403). Next: real beach frames
  and a small hand-labelled set. All are slow on the Pi: run only on
  new-ground frames, or on the laptop.
- **Watch: flaky I2C** between Uno and driver. 2026-11-25: `ERR I2C` at
  startup, then a lost stop left the robot driving forward after DONE TARGET
  until a new connection reset the Uno. Firmware v5 retries stops and
  re-sends stop every 100 ms while idle; v6 also retries speed writes.
  Wiggle test (`tools/diag_i2c_wiggle.py`) traced it to the SDA wire
  (SCL/GND clean); after rewiring SDA it passed. Glue/secure the I2C wires.
- **Works:** `drive --mm` / `turn --deg`, encoder-counted moves (firmware v4: Uno counts the live channel
  of each motor on D2/D3; `drive --ticks` reached target 1997/2017 on lifted
  tracks), timed open-loop driving, watchdog, Pi<->Uno link.
- **Capture (roadmap 2) started 2026-11-25:** camera locking and frame
  capture with odometry work (5 fps, 1080p). 2026-11-28 first capture while
  driving (2 s at speed 70, 545 mm straight): frames blown out (mean 250/255)
  and smeared. Cause: the C920 reports a wrong gain on auto (109 when ~0 is
  right) and the lock copied it. Lock now meters frames to
  `target_brightness` 120; exposure cap cut 8 ms -> 2 ms (`exposure_max` 20).
  Indoors that locks at gain ~29, brightness 120. Recheck blur while driving.
- **Survey runner (roadmap 4) written, simulated only:** `rover/survey.py`
  plans serpentine lanes from the camera footprint (20% side overlap),
  drives them in 500 mm segments steering back onto each lane's line by
  odometry (encoders + gyro yaw), checks the power guard between moves, and
  saves frames.csv with pose/heading/phase/lane per frame, events.jsonl and
  summary.json under `data/surveys/`. Dry runs end within ~3 cm of the
  planned line. To measure: `[survey] camera_ahead_mm`. Stopping every
  segment may be slow/jerky: revisit after the blur test. `--no-gyro`
  (2026-11-28) for driving before the BNO055 is fitted: simulated 1.5 x 3 m
  runs complete but end up to ~30 cm off (turn scatter goes unseen); replay
  ground shift on the frames to see the true path.
- **Power guards:** `rover/power.py` reads Pi % and motor pack V; PowerGuard
  is ready for the survey runner: one minimum per battery (Pi 12 %, motor
  10.5 V) for both starting and stopping.
- **Watch: Wi-Fi drops:** the Pi fell off Wi-Fi for a few minutes on
  2026-11-27 without rebooting; power saving turned off 2026-11-28.
- **Field trip pending (planned 2026-11-28):** first sand session, in order:
  `preflight.py`, hand-push `ground_shift.py live` ~1 m along a tape, small
  survey in tmux (`survey.py run --width 1 --length 2 --no-gyro --label
  sand1`, user confirms in person), `capture.py --snapshot` over real trash
  and shells for the detector set. Then replay ground shift on the survey.
- **Phone-only control set up 2026-11-28:** T3 desktop app opens at login
  (autostart entry; the background service was never actually installed),
  T3 Connect on, project "DuneBroom (rover)" added, Pixel hotspot saved.
  Cold boot works (2026-11-28, headless, on home Wi-Fi): app up 9 s after
  boot, thread from the phone connected; the keyring prompt at boot is
  fixed (blank keyring password; confirmed on reboot). Not yet proven: the same with only
  the hotspot around (home Wi-Fi has priority, so test away from home).
- **Outdoor drives 2026-11-28 (concrete, 2-20 s at speed 70):** metered
  exposure holds in even shade, but frames blow out going shade -> sun and
  go dark on dark soil (lock is once per run): re-lock between survey
  segments. Blur while moving: sharpness ~250 vs ~1100 still (camera shake
  more than motion; speed 60 barely helped). Open-loop drift: left track
  ~4% more ticks (1,000-1,200 over 5.6 m). Hand counts: 5-7 items over
  ~2.1 m² per 20 s run (paper scraps, zip ties, lemon half, wrapper).
- **Blocked:** nothing.
- **PiPower 5 installed (2026-11-22):** power side passes. Under 4-core
  stress on the 96 W charger: no undervoltage, source stays external, battery
  charges. Not yet tested with the Anker. **Cooling passes (2026-11-27):**
  official Active Cooler fitted under the HAT; 10-min 4-core stress on
  battery levels at 73-75 °C, 2.4 GHz throughout, throttled=0x0, fan ~8800
  rpm (was 84 °C and throttling). Still to do: a chassis mount for the Pi + HAT.
