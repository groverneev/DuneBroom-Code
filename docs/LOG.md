# DuneBroom logbook

One short entry per day, newest at the top: approximate hours, then a few
high-level bullets on what was done, found and decided. Details live in
commits and `AGENTS.md`.

## 2026-12-23 — planning only (Claude in the cloud; no rover)
- The fair has approved the project. Its rules ask students to check before
  significantly changing the plan, so ask about our changes (lane pattern,
  when detection runs, counting method, model, gyro) before scored tests.
- Compared the research plan with the code: the scoring tool is looser than
  the plan's rule and doesn't split results by item size, and 5 mm items
  shrink to about 9 pixels before the detector sees them. To fix before
  scored tests.

## 2026-12-10 — ~1 h (soldering at school, in the computer architecture classroom; then Claude alone)
- Soldered the header onto the IMU (gyro) board, replacing the press-fit
  contact that kept dropping out. The ground joint looked possibly hollow
  in a photo; reflow it if readings drop out.
- Wired it to the Pi: found on the bus, no read errors. Standing still the
  heading drifts only ~0.05 deg/min, so the gyro is fit for steering.
- Turned the rover one full turn by hand: the gyro read 358.7 deg, so
  direction and scale are right.
- Claude, alone with the rover (turns in place only): found that about a
  third of motor stops didn't take for up to half a second, which caused
  most of the turn scatter; fixed in the Arduino firmware. Gyro-steered
  turns now land within 1.5 deg every time, in about 2 s.
- With the light on, the camera confirmed: picture forward is the image
  top, the picture's rotation matches the gyro, and the camera sits 31 cm
  ahead of the turning centre. Turns are now recorded faster so the
  picture-based heading keeps up.
- Detector: a test of how often it calls shells trash (all models: 40-50 %),
  and a training set with shells pasted in as "not trash". Training waits
  for the PC's GPU.

## 2026-12-09 — ~5 h (Claude on the home PC, plus overnight training; no rover)
- Overnight (unattended): trained trash detectors on the PC GPU from a
  public beach-plastic photo set, after enlarging its photos to match our camera's
  scale; that version clearly beat the unenlarged one.
- Picked the small model: about as accurate as the bigger one, three times
  faster, 0.24 s per frame on the Pi. It finds compact plastic and ignores
  leaves but misses thin black zip ties. Zero-shot models are far behind.
- Wrote the after-survey analysis: picks the sharpest frames that see all
  the ground, places every detection on the plot, counts each item once
  (also across lanes) and divides by the ground actually seen. Plus a
  simulated beach that the simulated rover films, so all of it can be
  tested with known answers.
- With a perfect detector the count is within 1-2 % when the gyro steers.
  Without the gyro, lanes skew ~20 deg and counts go 15-30 % off; taking
  the heading from how the picture rotates between frames fixes most of
  that, and taking the distance from the pictures too cancels track slip
  on sand. The analysis now also says which picture edge is forward and
  how much the tracks slipped.
- Detector: BePLi turned out to be wide beach landscapes with tiny items,
  useless for our close-up camera. TACO (close-up litter photos) works: a
  small YOLO trained on TACO + BePLi beats the big zero-shot models and is
  ~15x faster. On the simulated beach it finds ~90 % of the litter; most
  mistakes are shells and pebbles taken for trash. Real labelled beach
  frames are now what's missing.
- Added phone pages to reject wrong items after a survey and to label
  frames; the camera now re-meters brightness when the light changes.
- Found and fixed a bug that would have lost the first real survey: with
  the camera on, a survey saved no frames at all (missing folder), and only
  said so at the very end. Now it stops at once if recording fails.
- One phone page (`field.py`) now lists surveys and results, starts an
  analysis and opens review and labelling. Tried adding a third photo set
  (PlastOPol): better on its own photos, but more shells mistaken for
  trash on the simulated beach, so the TACO + BePLi model stays.
- Compared all five detectors on every test: none wins everywhere. The
  small overnight model stays on the Pi (counts like the best one at a
  quarter of the time); real labelled sand frames will decide.

## 2026-12-08 — ~2 h
- The BNO055 order arrived as an Adafruit LSM9DS1 twice; kept it. It has
  the same gyro + accelerometer we planned to use; the Pi does the heading
  maths instead of the chip.
- Wired it to the Pi over I2C without solder: it answers at the right
  addresses and reads flat, chip up, but the press-fit pins only make
  contact on and off, too flaky even on the desk. Soldering is next.
- Rewrote the gyro driver for the new chip: the Pi adds up the turn rate,
  re-zeroes it when the rover is still, and stops trusting the heading
  if readings drop out. Tested in simulation; real test after soldering.
- Odd noises from the phone during AnyDesk: it was streaming the webcam's
  microphone. Turned that microphone off on the Pi.
- Trash detector: decided to train our own small model rather than rely on
  the big zero-shot ones (15 s a frame on the Pi). First training set is
  BePLi, a public set of ~3700 labelled beach-plastic photos; training runs
  on the home PC's graphics card. Added a scorer that compares a model's
  boxes with hand labels, judged mostly by how well it counts items.

## 2026-11-30 — ~1 h
- SAM 3 access request still pending at Meta; ran an unofficial copy of
  it on the laptop instead. It finds the wrapper and paper on backyard
  frames and ignores twigs; boxes are messy and it is slow.

## 2026-11-28 — ~4 h
- Calibrated and glued the camera: 27 cm up, level, each photo covers
  37 x 21 cm at 0.19 mm per pixel. A 3 x 5 m plot is 10 lanes, ~6 min.
- First backyard drive (concrete, gravel) with the camera recording. Fixed
  washed-out photos (camera brightness lock, shorter exposure). Still to
  fix: sun/shade changes, blur from camera shake, slow drift to one side.
  Counted 5-7 trash items per 5.6 m run by eye.
- Wrote ground tracking from the camera alone (well under 1 mm on
  simulated sand) and encoder-only steering so surveys can run before the
  gyro arrives.
- Tried eight trash detectors on a test scene; YOLOE is the lead, thin
  black plastic fools them all, SAM 3 awaits access approval.
- Field setup: pre-run check, safe stop if the link drops.
- Big step on reaching the Pi remotely, so the field needs only a phone:
  SSH from the laptop set up again, both phone hotspots saved (SSH over
  the Pixel works), Wi-Fi power saving off. T3 Code runs on the Pi and is
  reachable from the phone through T3 Connect (the agent works on the Pi
  and pushes from there); the T3 app now opens at boot with no monitor,
  and AnyDesk on the phone shows the Pi's desktop. A cold boot connected
  from the phone; removed the keyring password prompt that blocked T3;
  sudo on the Pi no longer needs a password.
- Trimmed AGENTS.md to current state only; history stays in this log.

## 2026-11-27 — ~2 h
- Fitted the Pi 5 Active Cooler; the stress test now passes with no
  throttling (73-75 °C, was 84 °C).
- Found the mast twists because its base fitting rotates on the chassis.
- Hot glued the mast base fitting, the camera clip and other loose parts down.
- First look through the camera at the checkerboard: it sits ~26 cm up (not
  the ~45 cm assumed), so one frame sees ~37 x 21 cm, and it leaned ~5 deg.
- Added a live browser view of the camera with a tilt readout; used it to
  aim the camera level before gluing the clip.

<img src="images/2026-11-27-camera-aim-level.jpg" alt="Live camera view of the checkerboard reading height 262 mm, level both ways" width="420">

## 2026-11-26 — ~2 h
- Mast braced with a zip-tie triangle, off the Arduino; the mast joints and
  camera clip still twist, to be fixed with hot glue.
- Wrote the camera calibration tool and a printable checkerboard.
- Wrote the gyro code (heading-checked turns and straight lanes), tested in
  simulation; enabled the Pi's serial port for it.
- Wrote the survey program (lane planning, driving, saving photos with
  positions) and tested it on a simulated robot.

## 2026-11-25 — ~2.5 h

- Turn tests: skid turns vary ~10% run to run, so turning by encoder counts
  alone isn't accurate enough. Ordered a gyro (Adafruit BNO055).
- A lost stop command left the robot driving after a move; firmware now
  retries stops and keeps re-sending them while idle. Traced the cause to a
  loose SDA wire between the Arduino and the motor driver and rewired it.
- Ordered the Pi 5 Active Cooler for the overheating.
- Camera (Logitech C920): settings now lock for consistent photos; frames
  are saved with timestamps and track position.
- Added battery checks that will stop a survey before either battery runs low.

## 2026-11-24 — ~1.5 h

- Calibrated driving on hardwood: distance 5.36 counts/mm, straight and
  repeatable. First turn calibration.
- Right motor briefly lost power; came back after re-seating its plug.

## 2026-11-22 — ~8 h

- Installed the PiPower 5: Pi now runs and charges reliably under load.
  Cooling still inadequate (84 °C under stress).
- Replaced the camera with a better one; fixed the robot's battery issues.
- Switched laptop-to-Pi access to SSH.
- Found the encoder fault: one of the two signals is dead on each motor.
  Workaround: wired each motor's working signal to the Arduino, which now
  counts it (firmware v4). First encoder-measured drive hit its target.
- Next: floor calibration (distance and turn), Pi cooling.

## 2026-11-21 — ~6 h

- Refocused the project on v2 (beach trash-density survey rover); deleted v1.
- Set the plan: roadmap, survey decisions, `AGENTS.md` as shared context.
- Wrote new motor firmware and Pi control software; linked the Pi for remote work.
- Mapped the motors; found the encoders read zero, so switched to timed driving.
- Pi kept browning out: ordered the SunFounder PiPower 5 battery HAT.
