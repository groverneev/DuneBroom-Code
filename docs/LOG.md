# DuneBroom logbook

One short entry per day, newest at the top: approximate hours, then a few
high-level bullets on what was done, found and decided. Details live in
commits and `AGENTS.md`.

## 2026-11-28 — ~2 h
- Calibrated the camera: 27 cm up, level, each photo covers 37 x 21 cm of
  ground at 0.19 mm per pixel. Tilting the paper board didn't work (it bent),
  so the lens fit uses flat photos plus a tape-measured height instead.
- A 3 x 5 m plot is now 10 lanes, about 6 minutes of driving.
- Hot glued the camera in place; a recheck afterwards matched the calibration.
- Set up SSH from the laptop to the Pi again, and saved both phone hotspots
  on the Pi; SSH works over the Pixel hotspot.
- First backyard test: drove 2, 10 and 20 s on concrete and gravel with the
  camera recording. The first photos came out white because the camera
  reports a wrong brightness setting on auto; fixed how it locks brightness
  and shortened the exposure, after which shade photos look right.
- Counted trash by eye in the photos: 5-7 items per 5.6 m run (paper
  scraps, zip ties, a lemon half, a wrapper).
- Found what's next: photos wash out going from shade into sun, are blurred
  by camera shake while driving, and the robot drifts slowly to one side
  (and turned when it hit the lemon).
- Started phone-only control: T3 on the Pi now runs as a service that starts
  at boot. After the reboot the Pi didn't show up in T3 on the phone yet;
  still to sort out.
- Wrote ground tracking from the camera alone: it measures how far the
  ground slid and turned between photos. Accurate to well under 1 mm on
  simulated sand; still to check by pushing the robot a measured distance.
- Got ready for a first survey on sand without the gyro: encoder-only
  steering, a pre-run check, safe stop if the laptop link drops, Wi-Fi power
  saving off.
- First trash-detector try on the Pi with a test scene: OWLv2 found the ball
  and leaves but mistook zip ties for twigs; YOLO-World found nothing;
  Grounding DINO spotted the zip ties as trash but weakly. SAM 3 waits on
  access approval.
- Tried five more detectors; YOLOE gave the cleanest result and is the
  lead for now. Thin black plastic is the hard case for all of them.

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
