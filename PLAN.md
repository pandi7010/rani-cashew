# PLAN v3: GSN_V21 cashew grader

Date: 2026-10-09
Status: steps (a), (b), (c1) done. **Waiting for approval of step (e) (section 7), which now comes before (c2).**
Source: `FINAL_PROMPT.txt` (copied into this folder). It replaces every earlier prompt.
`PLAN_TAMIL.md` (plan v2) is kept unchanged for history; where the two differ, this file wins.

---

## 0. Current state (checked 2026-10-09, after the power cut)

| Check | Result |
|---|---|
| `git fsck` | clean, no errors |
| Working tree | clean; only `samples/` was untracked |
| `12792a7` baseline, `b980fb7` step (a) | committed |
| Step (b) | committed as `8ff570d` (Aravis backend, reconnect, file source, recorder, FFC, `relay_output.py`). `b910963` was the first, wrong attempt (cv2.VideoCapture) and is superseded. |
| `.py` files | all pass the `ast` syntax check |
| `.json` files | `pneumatic_config.json`, `cashew_class_mapping.json`, `inovance_config.json` all parse |
| Unit tests | 38 pass |
| `samples/rolling_example/frame1..4.jpg` | present, identical to the zip in Downloads |

Steps (a) and (b) are not redone. Already done from section 1 of the prompt: Aravis + file source, no webcam
backend, auto reconnect, exposure / gain / FPS in the UI, FFC white calibration, recorder with replay at
recorded timing, Bayer check (on rollers only, see question 14).

---

## 1. Data per class

Image counts. "Old" = `/home/phoenix/Documents/CNN_final/CNN/dataset` (read only). "Project" = `dataset/` here.

| Class (prompt) | Old | Project | In the CNN checkpoint | In the YOLO model | Verdict |
|---|---|---|---|---|---|
| GOOD | 515 | 105 | yes (GOOD_CASHEW) | yes | ok |
| TESTA | 249 | 17 | yes | yes | ok |
| TESTA SMALL | 244 | 12 | yes | yes | ok |
| UPW | 244 | 0 | yes | yes | ok |
| PKW2 | 226 | 0 | yes | yes | ok |
| PKW1 | 206 | 0 | yes | yes | ok |
| BROWN | 117 | 0 | yes | yes | low |
| REJECTION | 93 | 0 | **no** | yes | low, and the CNN cannot output it |
| DW2 | 41 | 0 | yes | yes | **too few** |
| WHITE_DW | 21 | 0 | yes | yes | **too few** |
| OIL | 0 (1 in `dataset_disabled`) | 0 | yes | **no** | **no images** |
| DW1 | 0 | 0 | **no** | yes | **no images**, the CNN cannot output it |
| SW | 0 (15 in `dataset_disabled`, 15 in `dataset_backup_old`) | 0 | yes | yes | not needed if colour decides SW/WW |
| DOUBLE_KERNELS | 52 | 0 | no | no | too few for a class; fine for tuning box limits |
| BACK_CUT_OIL / OIL_BACKCUT | 56 | 13 | no | no | not in the prompt's class list (question 9) |
| EDGECUT | 0 | 2 | no | no | not in the prompt's class list (question 9) |

Other findings:

- The CNN in use (`cashew_color_cnn_new.pth`) has 11 classes. It has **no REJECTION and no DW1**. Today those
  can only come from the YOLO class when the CNN is unsure. "REJECTION is always REJECTION" cannot be
  guaranteed until the CNN is retrained with REJECTION (question 8).
- `dataset/Class_1` and one more folder hold full camera frames (2448 x 2048), not crops. The training script
  will skip anything that is not a crop and list it.
- Rough guide I will use in the training report: under 100 images = low, under 50 = too few. Classes that
  matter and are short: **OIL, DW1, DW2, WHITE_DW, REJECTION, BROWN**. More images are needed before step (f);
  the auto-capture of step (d) plus the labeler is the intended way to collect them.
- No view labels (TOP / BACK / NECK) exist anywhere yet.
- No recording with cashews exists yet (`recordings/` is empty). Steps (c1) and (c3) need one (question 15).

---

## 2. What the four sample frames say (measured, not guessed)

Blue-background removal worked on all four frames and on 1,300+ old crops (only 14 very dark REJECTION crops
failed, because a black cashew looks like the dark belt gaps; handled in 3.1).

| Frame | View (owner) | Aspect ratio | Solidity | Deepest defect / width | L* | b* |
|---|---|---|---|---|---|---|
| frame1 | TOP | 1.52 | 0.85 | 0.35 | 63.5 | 19 |
| frame2 | BACK | 2.05 | 0.96 | 0.11 | 51.8 | 13 |
| frame3 | inner curve + TESTA | 1.52 | 0.84 | 0.32 | 63.5 | 17 |
| frame4 | NECK + TESTA | 1.84 | 0.95 | 0.11 | 53.7 | 13 |

Two things follow, both from four images only, so they must be confirmed on a recording:

1. **The outline alone separates two groups, not four views.** TOP and "inner curve" look the same from the
   outline (kidney shape); BACK and NECK look the same (narrow, convex). Aspect ratio, solidity and
   convexity-defect depth **cannot tell NECK from BACK**. The difference is inside the mask: the NECK view
   shows a hollow (darker / pinker region with a strong edge), the BACK view shows a thin centre line.
   So for stage (a) I add interior features to the outline features (see 3.3).
2. **Colour changes with the view.** The same cashew measures b* 13 in the narrow views and 17-19 in the
   kidney views (L* 52 against 64). SW/WW must therefore use the median over the track, and I will show
   b* per view so we can decide whether to use only one view type for colour.

---

## 3. Step (c1): tracking + views + voting + grading rules

New files: `segmentation.py`, `lane_tracker.py`, `view_features.py`, `decision.py`, `cashew_log.py`, tests.
All pure Python without GUI, so they are unit-tested without camera or PLC.

### 3.1 Segmentation (blue-background removal)

- Mask = not blue (HSV hue band of the belt) and not belt-gap dark, largest blob, small holes closed.
  The blue band is taught from an empty-belt frame (button "TEACH BELT COLOUR"), not hard-coded.
- Very dark cashews: if the colour mask is empty or tiny inside a YOLO box, fall back to "differs from the
  taught empty belt" so black REJECTION pieces still get a mask.
- Everything downstream (centroid, view, colour, size, dark / skin measurement) uses only this mask.
- Detections whose box touches the ROI or frame edge (margin in px, UI) are tracked for identity but do not
  vote, are not measured and are not captured.

### 3.2 Tracker (one per ROI)

Problems in the current tracker: greedy nearest-box matching, box centre as position, speed in px per frame,
accepts backward moves, one ID list for both ROIs, track dies after 3 missed frames and comes back as a new ID.

Proposal: improved own tracker.

- IDs `R1-000123`, `R2-000045`.
- Position = mask centroid (box centre jumps when the cashew rolls).
- Motion prediction in px/ms along the belt direction only; a new track starts with the lane's recent speed.
- Global assignment (Hungarian, `scipy`), cost = distance from the predicted position.
- Gates: no backward move, maximum forward step from speed x time, sideways limit (same roller channel).
- A missed track is kept by time and continues with the **same ID** when it reappears at the predicted place.
- A track that has been decided never matches a new cashew behind the line.

Against ultralytics ByteTrack / BoT-SORT: their Kalman state includes box aspect ratio and height and they
match on IoU, which is weak exactly when the box changes shape every frame; belt rules (one direction, lane,
known speed) cannot be put inside them; BoT-SORT's camera-motion compensation and ReID are cost without use on
a fixed camera. **Recommendation: own tracker.** This is a judgement, not a measurement. In (c1) I run both on
a recording and report: number of IDs against the real cashew count, tracks born or lost in the middle of the
ROI, track length distribution. The final choice follows the numbers.

### 3.3 View per frame: TOP / BACK / NECK / OTHER

Stage (a), now, values shown live on each cashew and on a "View tuning" panel:

- Outline: aspect ratio, solidity, deepest convexity defect / width.
- Interior (new, because of finding 2.1): dark / pink area fraction inside the mask, its position relative to
  the long axis, edge strength inside the mask, left-right symmetry about the long axis.
- Rules with thresholds in the UI. **I set no thresholds.** At first every frame shows its numbers and the
  view is OTHER until the owner sets the limits (or loads the ones I propose from a labelled recording).
- Honest limit: interior features may confuse a NECK hollow with a large dark defect. If stage (a) is not
  reliable on the recording, I say so with numbers and we go to stage (b) earlier.

Stage (b), step (f): a small view classifier trained on crops, and a view-labelling mode in the auto-labeler.

### 3.4 Voting and grading rules (`decision.py`)

One decision per ID, when the centroid crosses that ROI's Decision line. Starting values from the prompt:
defect = confidence >= 0.50 in at least 2 frames; GOOD = at least 3 frames at >= 0.80; NECK needed in M = 1
frames. All in the UI.

A class is "seen" when it has enough qualifying frames. Then, in this order:

| # | Condition | Result | Relay |
|---|---|---|---|
| 1 | Double kernel (step d, default OFF) | DOUBLE KERNEL | reject |
| 2 | REJECTION seen (from the YOLO REJECTION class, see below) | REJECTION | reject |
| 3 | UPW seen, or skin (TESTA / TESTA SMALL) seen together with any other defect | UPW | mapped |
| 4 | PKW2 seen | PKW2 | mapped |
| 5 | PKW1 seen | PKW1 | mapped |
| 6 | OIL, BROWN, DW2, DW1 seen (in this order) | that class | mapped |
| 7 | TESTA seen, then TESTA SMALL seen | that class | mapped |
| 8 | WHITE_DW seen | WHITE_DW | mapped |
| 9 | No defect, GOOD votes enough, NECK seen >= M | GOOD -> colour -> size (step c2) | grade relay |
| 10 | No defect, GOOD votes enough, NECK not seen | Undefined (`not_rolled`) | reject |
| 11 | Anything else: too few frames, low confidence, class not mapped, no clear vote, size outside every grade | Undefined | reject |

- **REJECTION comes from YOLO until the CNN is retrained (owner's decision, 2026-10-09).** The CNN in use has
  no REJECTION class; the YOLO model has. Every frame keeps both results: the YOLO class and the CNN class.
  A frame in which YOLO says REJECTION is a REJECTION vote whatever the CNN says for that frame (today the
  CNN result overwrites the YOLO class; that stops). REJECTION is "seen" with the defect rule (>= 0.50 in at
  least 2 frames), as its own pair of values in the UI. It is checked before every other class, so no other
  vote can override it. The measured dark area % is logged beside it but does not decide yet. When a
  retrained CNN has REJECTION, its votes are added to the same rule.
- The order of rows 3-8 is the priority list, editable in the UI and stored in `priority_rules` (#22).
- NECK weight: a TESTA / TESTA SMALL vote from a NECK frame counts as W frames (UI). Start value: question 6.
- Skin %, dark % and spot count come from CNN votes for now (TESTA SMALL / TESTA / UPW, REJECTION, PKW1 / PKW2).
- CNN classes `SW` and `GOOD_CASHEW` both count as "no defect" votes; SW/WW is decided by colour (question 7).
- The old `opencv_filter` dark-spot filter stays in the code, default OFF.

### 3.5 Would image processing be more reliable than CNN votes for skin %, dark %, spot count?

- **Dark area %: yes.** Dark pixels inside the mask / mask area is a simple, stable measurement once the
  exposure is fixed. I recommend it for the "above 30 % dark" REJECTION rule, also because the CNN has no
  REJECTION class today. Data needed: 30-50 crops each of clearly rejected and clearly acceptable dark pieces.
- **Skin %: likely yes, to be proven.** Testa is red-brown, the kernel is cream, so a colour band in LAB
  inside the mask gives an area. Per ID the **maximum over frames** is used (skin hides under the neck). The
  measured value is % of the visible side, not of the whole surface; the 1 / 5 / 30 % limits would need
  re-tuning against the owner's judgement. Risk: confusion with BROWN and with the shadow in the neck hollow.
  Data needed: about 50 crops each of TESTA SMALL, TESTA, UPW, plus 50 clean NECK views, with the owner's label.
- **Spot count: frame count yes, across the rotation only approximately.** Counting dark blobs in one frame
  is easy. Not counting the same spot twice across frames needs the spot's position on a rolling body; I can
  only approximate it (position along the long axis + continuity between neighbouring frames). I would use
  "largest number of spots seen in one frame" plus "spots at clearly different positions along the length".
  Data needed: recordings of 20+ PKW1 and 20+ PKW2 cashews with the true spot count.
- Proposal: in (c1) these three values are measured and **logged and shown only**; the decision stays on CNN
  votes. After comparing them with the owner's labels we switch each rule separately.

### 3.6 Log and history

- `logs/cashews_YYYYMMDD.csv`: one row per ID: time, ID, ROI, frames, votes per class, views seen, final
  class, reason, colour value, SW/WW, size mm, grade, relay, fire time, dry-run / fired / LATE.
- `logs/frames_YYYYMMDD.jsonl`: per frame: class, confidence, view, features. Kept 7 days (UI).
- Click a history row to see the frame-by-frame detail.

---

## 4. Step (c2): colour SW/WW + size + px_per_mm

File: `colour_size.py`.

- Colour metric proposal: **median CIE LAB b\*** inside the eroded mask, after colour gain and FFC, glare and
  very dark pixels excluded; per ID the median over frames. b\* is the yellow-blue axis and is less tied to
  brightness than HSV saturation, which is unstable near white. L\*, a\* and HSV S are shown beside it.
- UI: SW/WW threshold slider with the live value; **teach helper**: run known WW, press "WW sample", run known
  SW, press "SW sample"; it shows both histograms and suggests the midpoint. The owner sets the final value.
- Warning from the old dataset: GOOD crops spread from b\* 13 to 46. That is far wider than one cashew type,
  so those crops were taken under different light or gain. The threshold only holds while exposure, gain,
  white balance, the software B gain (now 1.4) and the lamp stay fixed. White calibration first, then teach.
- Size: `minAreaRect` length and width, contour area, converted with px_per_mm. Per ID: length = median,
  width = max, area = max (proposal). Which one the grades use: question 2.
- px_per_mm calibration: click two ends of a ruler on the live image, type the mm. One value per ROI.
- Grade tables: one for SW, one for WW. Row = grade name, min, max, ROI1 relay, ROI2 relay. Overlap warning.
  Size outside every grade -> Undefined -> reject relay.

---

## 5. Step (c3): relay mapping + speed + match + centre fire + LATE

Files: `fire_timing.py`, `speed_sources.py`; `relay_output.py` stays the only path to a relay.

- **Relays 1 and 21 are reject only** (owner's decision, 2026-10-09): Double, Undefined, not rolled and
  REJECTION, nothing else. UPW was removed from relays 1 and 21 in `pneumatic_config.json`. The mapping page
  shows them as "REJECT - FIXED" and no class can be assigned to them.
- Class -> relay mapping page: ROI1 relays 2-20, ROI2 relays 22-40. The owner gives the full list later.
  Until then UPW has no relay; a class without a relay is Undefined -> reject relay (rule 11 in 3.4).
- Relay distance from its Decision line per relay (mm), "fill from first distance + spacing" button.
- **Three speed sources, shown side by side:**
  1. ENCODER: interface `ConveyorClock` -> `EncoderClock` (position counter from the PLC, mm/pulse). Designed
     now, shown as NOT AVAILABLE; implemented when the hardware details arrive (question 5). Reading the
     counter needs a read call on the PLC; if that means changing `innovance_plc.py`, I ask first.
  2. VISION: per-cashew speed = centroid travel in mm / frame-timestamp difference, fitted over the whole
     track; lane speed = smoothed median of recent cashews.
  3. MANUAL: belt speed from the UI (300 mm/s), fallback.
- MATCH: vision against encoder, continuously; warning and log line above X % (start 5 %). Until the encoder
  exists, the same check runs vision against manual. Calibration helper: from the comparison it suggests
  mm/pulse (trusting px_per_mm) or px_per_mm (trusting mm/pulse); the owner accepts or not.
- Scheduling: position-based with the encoder; otherwise time-based from the vision lane speed, manual speed
  if vision has too few cashews.
- Centre fire:
  `t_cross` interpolated between the last frame before and the first frame after the line (capture
  timestamps); `start = t_cross + (relay distance + offset mm) / speed - pulse/2 - valve delay + offset ms`.
  Pulse fixed (50 ms) or from cashew length and speed with min / max. Valve delay starts at 10 ms.
- Fire time already passed: **no fire**, logged LATE, LATE counter.
- Honest limit: at relay 20 / 40 (about 4.4 m) a 1 % speed error is about 44 mm. Without the encoder the far
  relays will not be centred reliably.

---

## 6. Step (d): double kernel + auto capture

- Double kernel: contour length, aspect ratio, area and two-box overlap shown live in px and mm; each test has
  its own ON/OFF and limit; **all OFF by default**. For reference only, the 52 old DOUBLE_KERNELS crops have a
  median aspect ratio of 2.39 against 1.74 for GOOD, with heavy overlap, so aspect ratio alone will not do it.
- Auto capture (own thread): `captures/<undefined|double|not_rolled|low_conf>/<date>/`, crop + full frame,
  file name `time_ID_ROI_class_conf_view`, saved after colour gain, 500 per category per day (UI), stops with
  "LIMIT REACHED", nothing is deleted automatically.

## 7. Step (e): UI rebuild from the 5-track project (CASHEW X AI)

**Order changed by the owner (2026-10-09): step (e) comes right after (c1), before (c2) and (c3).**
New order: (c1) done -> **(e)** -> (c2) -> (c3) -> (d) -> (f). Pages whose logic comes later are built in the
new look with what exists now; controls that do not work yet are shown greyed as `NOT AVAILABLE` (5-track rule:
never fake a feature).

### 7.1 Which copy is the real 5-track UI

Both folders on the external drive are the **same project** (same git history):

| Folder | Last commit | What it is |
|---|---|---|
| `TCM_CASHEWXAI_2026-10-06/source/` | `e1522f0`, 2026-10-07 00:54 | The backup, git tag `TCM_CASHEWXAI_v1.0`, with its documents, venv, wheels, drivers. |
| `CNN/CNN/app/` | `f78c172`, 2026-10-07 11:27 | The same project **11 commits later** (the working folder after the backup). |

The 11 later commits: Home clock + date box and pills that always fit, CLEAR HISTORY without password, bigger
customer logo (131 x 74), FIRE ALL / SEQUENCE ALL without popup, **relay mapping in the ejector test window**
(firmware 2.1.0, `machine_config.py`), user manual (EN / TA / HI), restore notes. Nothing was removed.
The theme module `home_ui.py` has the same colours, fonts and sizes in both; pages are the same.

So: `CNN/CNN/app/` is the **newest**; `TCM_CASHEWXAI_2026-10-06` is the documented backup one half-day older.
Both are the real 5-track UI. **I use `TCM_CASHEWXAI_2026-10-06` as the reference, as you said, and take the
later improvements from `CNN/CNN/app/` where they apply here** (clock/date box, pills that fit, relay mapping
view). Tell me if you want strictly the backup version only. Both stay read only.

### 7.2 Look to copy (from `home_ui.py`)

- Colours: background `#0E1420`, panel `#161E2E`, border `#263044`, text `#E6EAF2`, muted `#8A94A8`, accent cyan
  `#22B8CF`, good `#2FBF71`, warning `#F2A93B`, bad `#E5484D`, idle `#3A4558`, input field `#0B111B`.
- Four text sizes (13 / 16 / 22 / 34 px), 8 px grid. Font: Segoe UI there; not installed here, **Roboto** is.
- Layout: top bar 64 px (customer logo, PROGRAM box, status pills, clock + date, EXIT, SHUTDOWN), left menu
  176 px with drawn icons and the product logo at the bottom, camera in the centre, right column 696 px.
- Drawn widgets (Pillow, no image files): round chrome MACHINE START / STOP button with red / green glow,
  EXIT / SHUTDOWN buttons, LEDs, status pills, KPI tiles, flat outlined buttons, toggle switch, PASS / FIRE
  chips, OFF / SHADOW / ACTIVE segmented switch, sliders, histograms, progress bar, line chart.
- I port `home_ui.py` into this project as `ui_theme.py` (a copy adapted for Linux fonts; the source stays
  untouched) and rebuild every page with it. Design work does not change grading, tracking or relay logic.

### 7.3 5-track pages and features against this grader (today, after step c1)

| 5-track page / feature | GSN_V21 now | Plan for step (e) |
|---|---|---|
| **Look**: dark blue theme, drawn widgets, 176 px menu with icons, 64 px top bar | different (older slate theme, plain ttk buttons, PNG icons, 220 px menu) | rebuild all pages with the 5-track theme |
| **Top bar**: customer logo | missing | text only until you give the logo / name (question 16) |
| Top bar: PROGRAM box, NEW / COPY / DELETE (recipes: config + dataset per program) | missing | include (programs = full settings sets); question E1 |
| Top bar pills: TCM VISION, TCM32, SAFETY, CONVEYOR (mm/s), STATE, MODE, EJECTOR CHECK | different (camera + PLC health text, state badge) | pills: CAMERA, PLC, MASTER EJECTOR, MODE (LIVE / DRY-RUN), CONVEYOR (speed), STATE; question E2 |
| Top bar: clock + date, EXIT, SHUTDOWN buttons | clock only | include (SHUTDOWN asks for confirmation) |
| Welcome screen with startup ejector check (fires every lane) | missing | **not copied as it is**: firing 40 valves at start breaks "never fire at start". Offer a manual, DRY-RUN-aware check instead; question E3 |
| **Home**: camera with lane ROIs, rulers, decision line, flow arrows, CAM / AI fps | have (2 ROIs, line per ROI, IDs, view values) | same, new style |
| Home: lane LED strip under the camera | missing | LED per ROI (last result); per-relay strip on the Relay page |
| Home: round MACHINE START / STOP, state text | different (plain button) | include |
| Home: KPI tiles TOTAL, GOOD, BAD, REJECT %, THROUGHPUT kg/hr + pcs/min, RESET COUNTERS (password) | different (detected count only; counters on Sorting Logic) | tiles: TOTAL, GOOD, UNDEFINED, REJECTION, DOUBLE, NOT ROLLED, LATE, throughput; counts per grade and per relay; question E4 |
| Home: RECENT RESULTS (time, ID, lane, result / class, ejector result), alarms | have (ID, result, frames, relay; double click = frame detail) | same, new style, add SW/WW, size, grade columns when c2 is done |
| **Pneumatic**: lane table (relay, delay, pulse, TEST, status, fires today) | different (40-relay table with class mapping, distance, delay; single-relay test picker) | **Relay Mapping** page: 2 x 20 relay table in the same style (class / grade, distance, offset, pulse, TEST, status, count), relay 1 / 21 "REJECT - FIXED" |
| Pneumatic: REJECT CLASSES chips PASS / FIRE (one valve per lane) | different by design (class -> relay, many relays) | class -> relay chips per ROI replace PASS / FIRE |
| Pneumatic: MASTER EJECTOR switch, FIRE ALL, SEQUENCE ALL, SAVE | have (plus DRY-RUN; 1-40 only) | same, new style; DRY-RUN switch beside MASTER EJECTOR |
| Pneumatic: INSPECTION ENGINES (colour, shape, size, hybrid) OFF / SHADOW / ACTIVE, decision mode AI / COLOR ONLY, TEST ENGINES ON DATASET | missing (only the old dark-spot filter, default OFF) | engine rows shown: dark %, skin %, spots as SHADOW (logged only, as now); AI / COLOR ONLY mode `NOT AVAILABLE`; question E5 |
| Pneumatic: RECENT EJECTOR EVENTS (time, lane, source, delay, pulse, result) | partly (result line of the last test) | include, from `relay_output` events (DRY-RUN shown as such) |
| Pneumatic: AVG CASHEW WEIGHT for kg/hr | missing | include |
| **Ejector hardware test window**: connection, diagnostic counters, relay mapping, ALL RELAYS OFF NOW | partly (relay test on the Pneumatic page) | PLC test window: connection, counters (sent / dry-run / offline / refused), relay 1-40 test, sequence; ALL OFF for relays 1-40 only (never conveyor / feeder) |
| **Colour Size**: colour engine sliders, live preview with outline and spots, HOLD | missing (old threshold sliders) | page built; colour part filled by c2 (SW/WW b* slider, teach, live value) |
| Colour Size: size grades table (L / W / AREA min-max), TEACH from camera with histograms, shape limits, LAST CASHEWS | different (old L / W numbers, auto teach) | grade tables for SW and WW with relay columns; teach with histograms; filled by c2 |
| **Vision ROI**: lane ROIs DRAW / RESET, decision line SET / shift / orientation, RESET ALL | have (2 ROIs, line per ROI or linked, flow direction) | same, new style |
| Vision ROI: calibration (ROI length mm -> px per mm) | missing (px_per_mm typed) | include; two-point ruler calibration comes with c2 |
| Vision ROI: camera rotation 0 / 90 / 180 / 270 | missing | question E6 (do you need it here?) |
| Vision ROI: gain, exposure, colour gain R / G / B, TEST IMAGE CAPTURE, FFC `NOT AVAILABLE` | have, and more (FPS limit, FFC works, recorder, test source) | same, new style |
| **Teaching CNN**: CAPTURE / LABEL / TRAIN steps, image grid, classes with target counts, dataset warnings, inbox review, loss / accuracy charts, ACTIVATE A MODEL | partly (older page, external labeler, training without validation charts) | new layout now; working training with validation = step (f); `NOT AVAILABLE` until then where it does not work |
| Production capture into an inbox (quotas, never deletes) | missing | this is step (d) auto capture; inbox view added then |
| **Dataset Capture**: 20 class slots with counts, CAPTURE / VIEW, auto capture (crop / full / both) | have (older look) | same, new style |
| **Teaching YOLO**: annotate folder, class list, dataset numbers, training, one-class option | have (older look; TCM Studio copy) | same, new style |
| **AI Model Select**: YOLO and CNN cards with classes and accuracy, SET ACTIVE, class-change popup | partly (model list + upload) | include cards; accuracy shown only when recorded |
| **Network**: AnyDesk, camera network, this PC and ports, connection check table | different (PLC network settings) | PLC (Modbus IP / port, state), camera (USB3, model, serial), connection check; AnyDesk block; question E7 |
| **Info**: product, versions, hardware, software, today's numbers | missing | include, only facts the software knows |
| Hardware lock to one PC | missing | not copied unless you ask |
| Self-screenshot hook for checking pages without clicking | missing | include (`ui_debug.py` idea); I use it to show you each page |
| Daily summary CSV | missing (per-cashew CSV exists) | include with the Home counters |
| User manual, .exe build | missing | not in step (e) |
| -- **Only this machine** -- | | |
| Sorting Logic: voting limits, priority, view limits, live values, belt colour, tracker | have (plain look) | new style |
| Speed panel: encoder / vision / manual side by side, mismatch warning | missing (lane speed number only) | page built in (e) with vision + manual; encoder `NOT AVAILABLE`; logic in c3 |
| DRY-RUN, single-relay test fire | have | new style |
| Recording and replay (test source) | have | new style |
| Test Console page | have | kept, new style |

### 7.4 How step (e) is done (several commits, stop after each)

Feature reference for (e2)-(e4): the 5-track user manual v4.2, `docs/CASHEW_X_AI_Manual_English.pdf` (copied
from `CNN/CNN/app/manual/` on the drive; not committed, 15 MB), adapted to this machine: Inovance PLC instead
of the TCM32 board, 2 ROIs, 40 relays. Each sub-step: syntax check, tests, real screenshots taken by the
program itself, stop for the owner's OK.

| Sub-step | Content |
|---|---|
| (e1) **done** | `ui_theme.py`, top bar, pills, clock, EXIT / SHUTDOWN, left menu, **Home** |
| (e2a) **done** | **Logic behind the Pneumatic and Home pages** (no new page yet): delay formula `delay = distance / speed - pulse / 2` and the delay-table bug; always-reject reasons of manual B14 (LOST > 300 ms, APPEARED_AFTER_LINE, STUCK, DOUBLE longer than 45 mm); inspection engines OFF / SHADOW / ACTIVE with "would reject" logging (view rule and shape start in SHADOW); Home **ALARMS** box, **SAFETY** pill, ACKNOWLEDGE; AVG CASHEW WEIGHT (1.8 g) and kg/hr; fires today per relay |
| (e2b) | **Branding** (owner, 2026-10-09): `assets/cashew_x_ai_logo_clean.png` at the bottom of the left menu, scaled to the menu width, "GSN V21" and the software commit under it; top-left text and window title "TCM CASHEW X AI"; no Gulf logo. **Pneumatic page** in the manual's layout: relay table 2 x 20 (relay -> M coil, class / grade, distance, delay, pulse, TEST, status, fires today); class chips PASS / FIRE; engine rows OFF / SHADOW / ACTIVE with "would reject today"; RECENT EJECTOR EVENTS; AVG CASHEW WEIGHT; MASTER EJECTOR; DRY-RUN; FIRE 1-40 / SEQUENCE 1-40; SAVE PNEUMATICS. **PLC diagnostics window** like the Ejector Hardware Test: connection, counters (reconnects, write timeouts, lost, blocked, dry-run, refused), relay mapping with SAVE MAPPING (password), `logs/mapping_changes.log`, COPY DIAGNOSTICS, ALL EJECTORS OFF NOW (relays 1-40 only) |
| (e3) | **Vision ROI**: ROIs, line per ROI, **ROI length in mm -> px per mm**, gain / exposure / colour gain R G B, FFC, recorder. **Colour Size**: colour engine limits (dark spot level 0.43, min spot 0.2 mm2, biggest spot 0.7 mm2, max count 8, max dark area 4 %, views needed 2), live preview, **histogram TEACH** (mean +- k x std, k = 3), shape limits (solidity 0.75, area 100 mm2, length 16 mm, length / width 1.15), SW/WW and grade tables as shells until (c2). Sorting Logic is **done** (full width, SAVE bar, 2026-10-09). **Speed** shell. **Programs** (NEW / COPY / DELETE) |
| (e4) | Teaching CNN is **done** (2026-10-09, ported from the 5-track project, clean dataset in `programs/Default/`, production capture). Was: **Teaching CNN**: CAPTURE / LABEL / TRAIN, **INBOX** production capture (60 % uncertain / 30 % reject / 10 % good, 5,000 per day, never deletes), dataset warnings, validation accuracy, test set (every 10th image). **AI Model Select**: SET ACTIVE with test-set comparison and PASS / FIRE popup. **Info**, Network, Dataset Capture, Teaching YOLO, Test Console. Daily summary CSV |

How the manual's one-valve ideas are adapted to 40 relays:

- **PASS / FIRE chips.** PASS = the class counts as "no defect" (today: GOOD_CASHEW, GOOD, SW). FIRE = the class
  is a defect; the chip shows where it goes: its relay (`R03`), or `REJECT` when it has no relay. REJECTION and
  DOUBLE KERNEL are fixed chips to the reject relay.
- **Inspection engines.** OFF = not measured; SHADOW = measured, "would reject" written to the log and shown,
  **never fires**; ACTIVE = can turn a GOOD into a reject (never the other way). Engines: View (NECK seen),
  Shape, Colour (dark spots / area), SW/WW colour, Size. All new rules start in SHADOW.
  **Consequence for the NECK rule:** with View in SHADOW a clean cashew is GOOD again and "not rolled" is only
  logged; it rejects only after you switch View to ACTIVE.
- **Relay mapping in the diagnostics window** = relay number -> PLC coil (M address), the table of
  `inovance_config.json`. M140 / M141 (conveyor, feeder) can never be given to an ejector relay. Saving goes
  through the PLC controller's own `update_config()`; `innovance_plc.py` is not changed.
- **Startup ejector check** stays a button (RUN RELAY CHECK, obeys DRY-RUN), not automatic (E3).
- **Password.** The 5-track code has its supervisor password written in the source. I do not copy a password
  into this code. The first time a protected action is used, the program asks you to set the supervisor
  password; only a salted hash is stored in `machine_config.json` (not committed).

### 7.4a Current relay mapping against the grading rules (checked 2026-10-09)

Kept as it is (A02 REJECTION ... A17 BUDDS, A22-A37 the same; relays 1 and 21 reject only). Conflicts:

| Mapping | Conflict | What happens today |
|---|---|---|
| A02 / A22 = REJECTION | The rules send REJECTION to the reject relay 1 / 21. | A02 / A22 never fire. Tell me if REJECTION should go to A02 / A22 instead. |
| UPW has no relay | UPW is the highest defect in the priority list. | UPW goes to the reject relay as "UNDEF no relay (UPW)". |
| A11 / A31 = SW | CNN `SW` is a "no defect" vote; SW or WW is decided by colour in (c2). | A11 / A31 fire only for a GOOD cashew with mostly SW votes whose size name has no relay. In practice: never. |
| A12-A16 = "SW180, W180" ... | One relay for the SW and the WW grade of a size. | SW and WW of one size go to the same relay; separate SW / WW tables come in (c2). |
| A10 / A30 = DW1 + DW2 | none (two classes may share a relay) | works; DW1 can only come from YOLO until retraining. |
| `size_config` T1/T2 relay numbers are all 1 / 21 | Old size table pointed every grade at relay 1 / 21. | Ignored: the class -> relay mapping (A12-A17) is used. |
| EDGECUT, DOUBLE KERNEL have no relay | intended | reject relay. |

### 7.5 Questions for step (e)

| # | Question | My proposal |
|---|---|---|
| E1 | Programs (recipes) in the top bar: wanted here? | Yes, as full settings sets (`programs/<name>/`), start with one program "Default" made from today's config. |
| E2 | Pill names: the 5-track screen says TCM VISION / TCM32. Here? | CAMERA and PLC until you give the branding. |
| E3 | Startup ejector check: it fires every valve at start. | No automatic firing. A "RUN RELAY CHECK" button that obeys DRY-RUN. |
| E4 | Home KPI tiles: which numbers do you want biggest? | TOTAL, GOOD, UNDEFINED, REJECTION, throughput; the rest smaller. Average cashew weight for kg/hr: you give it. |
| E5 | Inspection engines and COLOR ONLY mode from the 5-track machine: wanted here? | Not now: show measured values as SHADOW only. |
| E6 | Camera rotation control: needed? | No (the camera is fixed and the flow direction is already settable). |
| E7 | AnyDesk block on the Network page: wanted? Screen resolution of this machine's monitor? | Yes if AnyDesk is installed. I read the resolution from the running program. |

## 8. Step (f): training

`train_cnn.py`: reads the dataset folders, skips empty folders and non-crops, splits train / val / test so
that frames of one cashew stay on one side, same `preprocess.py` as inference, class weights, best-val
checkpoint, accuracy + confusion matrix saved. A new model is never activated automatically.
View classifier (TOP / BACK / NECK / OTHER) trained the same way from the labeler's view mode.

### Dataset for the retraining (owner, 2026-10-09)

The owner retrains the CNN with all classes. Step (f) delivers **one clean dataset folder per final class
name**, with exactly the names the grading rules use: GOOD, SW (only if still wanted), UPW, PKW2, PKW1, OIL
(including BACK_CUT_OIL / OIL_BACKCUT), BROWN, DW2, DW1, TESTA, TESTA SMALL, WHITE_DW, REJECTION, EDGECUT,
DOUBLE KERNEL (if it becomes a class). Built by **copying** from the old and the project datasets (nothing is
moved or deleted; full frames and duplicates are left out and listed). With it comes a table: images per
class now, and how many each class still needs.

## 9. Testing

Each step: `ast` check, unit tests, replay of a recording through the file backend in DRY-RUN.
Only testable on the machine: valve timing, centre-fire accuracy, real voting / colour / size values,
cable-pull reconnect, AI FPS under load. MASTER EJECTOR OFF and DRY-RUN ON at every start; no real relay is
fired in any test.

How to record (already works): Vision ROI page, RECORD button with the duration in seconds, frames go to
`recordings/<date_time>/` as JPEG with the capture time in the file name. Replay: choose "Test source", pick
that folder, APPLY.

---

## 10. Open questions

Answered by the final prompt and no longer open: view definitions, voting start values, priority order,
LATE = no fire, capture limit 500, frame logs 7 days, old dark-spot filter kept OFF, valve delay 10 ms,
SW/WW by colour with teach helper, double kernel OFF with live values.

| # | Question | Needed before |
|---|---|---|
| 1 | **Class -> relay mapping** for relays 2-20 (relays 1 / 21 are now reject only, UPW removed, REJECTION goes to 1 / 21). The config still has 2 = REJECTION, 3 = TESTA, 4 = TESTA SMALL, 5 = PKW2, 6 = PKW1, 7 = OIL, 8 = BROWN, 9 = WHITE_DW, 10 = DW1 + DW2, 11 = SW, 12-16 = size grades, 17 = BUDDS (ROI2 the same + 20). The owner will give the full list later. | c3 |
| 2 | **Grade tables** for SW and for WW: grade names, min / max, relay. Limits in length, width or area? The config has length limits W180 30, W210 28, W240 26, W320 24.5, W450 18, BUDDS 16 mm: is that the starting table, and are SW and WW limits the same? | c2 |
| 3 | **Relay distances.** Distance from the Decision line to relay 1 and to relay 21? Spacing 220 mm for all? The config has 393.7 mm then about 195 mm each: from which machine? | c3 |
| 4 | `px_per_mm` in the config is 10.0. Real or placeholder? (It will be calibrated in c2 either way.) | c2 |
| 5 | **Encoder:** pulses per revolution, mm per pulse, which PLC input / which register holds the count, counter size and reset behaviour. | when available |
| 6 | NECK weight for TESTA / TESTA SMALL: start value W (my proposal: a NECK frame counts as 2 frames)? | c1 |
| 7 | CNN says `SW` with no defect: treat it as a "no defect" vote like GOOD (my proposal), so colour alone decides SW/WW? | c1 |
| 8 | **Answered 2026-10-09:** REJECTION is triggered by the YOLO REJECTION class until the CNN is retrained (section 3.4). Still open: should the measured dark area above 30 % also trigger it later, after you have seen the logged values? | later |
| 9 | BACK_CUT_OIL / OIL_BACKCUT (69 images) and EDGECUT: which of your classes do they belong to (OIL? their own class? drop)? Also: does WHITE_DW count as "another defect" for the "skin + any other defect = UPW" rule? | c1 / f |
| 10 | "GOOD >= 3 views at >= 0.80": 3 frames, or 3 different view types? I assume 3 frames. | c1 |
| 11 | One Decision line per ROI: independent positions, or an option to link them (my proposal: both, linked by default as now)? | c1 |
| 12 | Pulse: fixed 50 ms as the start, with "from cashew length" as an option? | c3 |
| 13 | Double kernel as a CNN class too (52 images exist), or box measurements only? | d |
| 14 | Bayer check needs a frame with white cashews on the blue belt (so far only rollers). Were the four sample frames taken by this camera through this program? If yes, the colours are confirmed natural. | c2 |
| 15 | **A recording with cashews** (10-20 s, both lanes, known cashew count) is needed for the tracker comparison and view tuning. | c1 |
| 16 | Branding name and logo. | e |

---

### Answers received 2026-10-09

| # | Answer |
|---|---|
| 6 | NECK weight 2 (a TESTA / TESTA SMALL vote from a NECK frame counts as 2 frames). |
| 7 | CNN `SW` with no defect is a "no defect" vote like GOOD; colour alone decides SW / WW. |
| 8 | REJECTION from the YOLO class, confidence >= 0.50 in at least 2 frames. Dark area % is only logged. |
| 9a | BACK_CUT_OIL / OIL_BACKCUT = **OIL** (merged for grading and training). **EDGECUT** = broken-edge cashew, its own class, reject relay until the relay list is given; only 2 images, more to be collected. |
| 9b | WHITE_DW counts as "another defect": skin + WHITE_DW = UPW. |
| 10 | GOOD needs 3 frames at >= 0.80 (frames, not view types). |
| 11 | One Decision line per ROI with a "one line for both" switch, ON at start. |

## 11. Approval

Steps (c1) and (e1) are done. (e2a) is done. Next: (e2b), the Pneumatic page and the PLC diagnostics window. Questions E1-E7 have proposals; without answers I follow the proposals.
The recording (question 15) is still needed for tracker tuning and view limits.


---

## 12. Fire timing from distance and measured belt speed (PROPOSAL, 2026-12-08: not built, waiting for approval)

Owner (2026-12-08): the hand-tuned `delays_ms` stop matching after every restart; delays must never be tuned in ms again. The
approved direction is option C. Measurements first (steps B, commits 7f85eac and 1d66c6a); this section is the design for the change.

### 12.1 Why the hand-tuned delays stop matching (from the logs, not a guess)

* Nothing in the code rewrites `delays_ms` at start: `load_from_config` (`cashew_cnn_grader.py:741-748`) reads them as stored. They are
  overwritten only by editing a DIST field (`_on_distance_changed`, `:5527-5545`: `prev delay + dist / speed`, no pulse term),
  by RECALCULATE (`:5557-5562`) and by SAVE PNEUMATICS (`:5585-5600`). Closing the program saves the whole in-memory config again
  (`:7396`), so a hand edit of `pneumatic_config.json` while the program is open is lost at EXIT (this already happened once, commit 01f985d).
* The belt speed differs between sessions. Measured with the tracker (px/ms of decided cashews, `logs/cashews_*.csv`): within one
  run +-0.7 % minute to minute; between runs of one day about +-2 % (2026-10-20: 250-255 mm/s at 9.688 px/mm); between days up to 6-7 %
  (2026-11-02 241, 2026-11-05 242 -> 225 mm/s within 2.5 h). 6 % of an 8 s delay = 480 ms = 230 mm of belt, and the air window is only +-47 mm.
* The stored table is a patchwork of sessions: the speed implied by `distance / (delay + pulse/2 + 63 ms)` is 437-493 mm/s depending
  on the ejector, with a jump between A16 and A17 (6860 -> 6961 ms for 195 mm; physically about +400 ms) in both ROIs.

### 12.2 Rolling median of the belt speed

Sample = track speed of a decided cashew over its whole track (`lane_tracker.track_speed`), tracks seen >= 8 times, not stuck, travelled
>= 150 px (`belt_speed.py`, built in step B). On the longest run of 2026-12-08 (574 cashews, 63 per minute for both lanes):
error of the rolling median against the run median: N=10 p95 1.2 %, N=20 0.9 %, N=30 0.8 %, **N=50 0.55 %**, N=100 0.43 %.
Recommendation: **N = 50 per lane, at least 20 samples before it is used** (about 100 s of production per lane). 0.55 % of the
farthest ejector (4089 mm) is 22 mm, inside the air window. It follows a real speed change within about 2 minutes.

### 12.3 Design

New module `belt_timing.py` (pure functions, no hardware, the only place that knows the formula):

```python
CLAMP = 0.10            # speed ratio limited to 1 +- 10 % of the reference (a warning when it is outside)
MIN_SAMPLES = 20        # fewer measured cashews than this in the lane: the reference speed is used

@dataclass
class SpeedUsed:
    speed_mm_s: float   # what firing uses
    ratio: float        # measured / reference measured (after the clamp)
    raw_ratio: float    # before the clamp
    source: str         # "measured" | "reference (n=12)" | "CLAMPED"

def belt_speed(roi, meter, reference) -> SpeedUsed:
    """THE one function that says how fast the belt runs for firing. An encoder replaces only this body.
    ratio = rolling median now / rolling median saved with the reference, so the px/mm calibration cancels."""
    ref = reference[roi]                                   # {"speed_mm_s": 491.0, "measured_px_ms": 4.607}
    median, n = meter.rolling(roi)
    if median is None or n < MIN_SAMPLES:
        return SpeedUsed(ref["speed_mm_s"], 1.0, 1.0, f"reference (n={n})")
    raw = median / ref["measured_px_ms"]
    ratio = min(1 + CLAMP, max(1 - CLAMP, raw))
    return SpeedUsed(ref["speed_mm_s"] * ratio, ratio, raw, "measured" if ratio == raw else "CLAMPED")

def delay_ms(distance_mm, offset_mm, speed_mm_s, pulse_ms, late_ms):
    """Delay handed to RelayOutput.fire (counted from NOW): the valve opens pulse/2 before the cashew centre reaches the
    nozzle centre, and the time already used since the line crossing is taken off."""
    return max(0.0, (distance_mm + offset_mm) / (speed_mm_s / 1000.0) - pulse_ms / 2.0 - late_ms)
```

* `late_ms` = Fix A: `time.time() * 1000 - t_cross` (crossing time interpolated on the frame clock; it contains the camera and AI
  latency and the overshoot past the line). When the cashew was first seen after the line: `past_px / belt + (now - frame time)`.
* Pulse change: the pulse term is in the formula, so a new pulse needs no re-tune. VFD change: the ratio follows after about 2 minutes
  (until then the speed before the change is used; the page shows `settling`).
* Config (`pneumatic_config.json`), `delays_ms` and `distances_mm` stay untouched as a backup:

```json
"timing": {
  "mode": "distance",                      // "delays_ms" = the old mode (switch on the Pneumatic page, only STOPPED)
  "reference": {"1": {"speed_mm_s": 491.0, "measured_px_ms": 4.607, "saved": "2026-12-08 16:10", "samples": 50}, "2": {...}},
  "line_distance_mm": {"1": 393.7, "2": 588.7, ...},      // line -> nozzle centre, per ejector 1-40
  "offset_mm": {"1": 48.2, "2": 6.9, ...},                // fine tuning, + = fires later
  "migrated_late_ms": 63.0
}
```

* `reference.speed_mm_s` is only the scale of the mm numbers. Any value gives the same delays at the reference speed; I use the
  slope fitted through the stored delays (491 / 490 mm/s), close to your "about 497".
* **Set speed reference** button (Pneumatic page, STOPPED or RUNNING with at least 50 samples): per lane it saves
  `measured_px_ms = rolling median now` and `speed_mm_s = speed_used now`. Saving the speed used (not the old value) keeps every delay
  exactly where it is at the moment of the click; the mm offsets then mean "at the new reference speed" (a change below 10 %).
* Pneumatic page in distance mode: per lane the live measured speed (mm/s, n), speed used, ratio, status; columns A, DIST (line to
  nozzle, mm), OFFSET (mm, editable, + = later), DELAY (computed, read only, ms, live), PULSE, FIRE... The ms DELAY field is read only;
  RECALCULATE and the cascade of `_on_distance_changed` are off in this mode. Distances are the cumulative line-to-nozzle values.
* `fire_timing_*.csv` gets: `timing_mode`, `speed_used_mm_s`, `ratio`, `raw_ratio`, `speed_source`, `distance_mm`, `offset_mm`, `computed_delay_ms`.
* Safety rules unchanged: all firing still goes through `relay_output.py`; the tests use the fake PLC.

### 12.4 Migration (today's behaviour kept at today's speed and pulse)

Today the air centre arrives at `t_cross + L + delay + pulse/2` (L = capture-to-fire-call time, about 63 ms median, measured in step B).
With Fix A the fire is exactly at `t_cross + (D + offset) / v - pulse/2`. Equal centre: **offset = v_ref * (delay + pulse/2 + L) - D**.
`tools/migrate_timing.py` computes this, prints the table, and writes the config only with `--apply` (program closed, a copy of the old
config is kept as `pneumatic_config.before_timing.json`). It takes L from the mean `late_ms` of the newest `fire_timing_*.csv` (needs
>= 100 fires) and `measured_px_ms` from the newest `belt_speed_runs.csv` lines (n >= 50). The table below uses L = 63 ms (estimate)
and today's stored delays, pulse 200 ms; it is recomputed when the script runs.

Reference: ROI 1 v_ref 491 mm/s, measured 4.607 px/ms (475 mm/s at 9.688). ROI 2 v_ref 490 mm/s, measured 4.548 px/ms (469 mm/s).

ROI 1

| ejector | DIST mm (line to nozzle) | stored delay ms | offset mm |
|---|---|---|---|
| A01 | 393.7 | 737 | +48.2 |
| A02 | 588.7 | 1050 | +6.9 |
| A03 | 777.7 | 1505 | +41.3 |
| A04 | 972.7 | 1895 | +37.8 |
| A05 | 1169.7 | 2289 | +34.2 |
| A06 | 1363.7 | 2677 | +30.7 |
| A07 | 1558.7 | 3067 | +27.2 |
| A08 | 1752.7 | 3480 | +36.0 |
| A09 | 1947.7 | 3845 | +20.2 |
| A10 | 2143.7 | 4350 | +72.2 |
| A11 | 2335.7 | 4730 | +66.8 |
| A12 | 2531.7 | 5230 | +116.3 |
| A13 | 2726.7 | 5603 | +104.4 |
| A14 | 2920.7 | 5945 | +78.3 |
| A15 | 3114.7 | 6450 | +132.3 |
| A16 | 3310.7 | 6860 | +137.6 |
| A17 | 3505.7 | 6961 | -7.8 |
| A18 | 3699.7 | 7349 | -11.3 |
| A19 | 3894.7 | 7739 | -14.8 |
| A20 | 4088.7 | 8127 | -18.3 |

ROI 2

| ejector | DIST mm (line to nozzle) | stored delay ms | offset mm |
|---|---|---|---|
| A21 | 395.0 | 740 | +47.5 |
| A22 | 590.0 | 1050 | +4.4 |
| A23 | 783.0 | 1505 | +34.3 |
| A24 | 976.0 | 1895 | +32.4 |
| A25 | 1171.0 | 2289 | +30.5 |
| A26 | 1366.0 | 2677 | +25.6 |
| A27 | 1561.0 | 3100 | +37.9 |
| A28 | 1756.0 | 3510 | +43.8 |
| A29 | 1949.0 | 3945 | +63.9 |
| A30 | 2144.0 | 4400 | +91.9 |
| A31 | 2339.0 | 4820 | +102.7 |
| A32 | 2534.0 | 5230 | +108.6 |
| A33 | 2726.0 | 5643 | +118.9 |
| A34 | 2918.0 | 6000 | +101.9 |
| A35 | 3114.0 | 6500 | +150.9 |
| A36 | 3309.0 | 6910 | +156.8 |
| A37 | 3504.0 | 6958 | -14.7 |
| A38 | 3696.0 | 7342 | -18.6 |
| A39 | 3892.0 | 7734 | -22.5 |
| A40 | 4085.0 | 8120 | -26.3 |

**Reading the table:** a well-tuned table has small offsets (a few mm). Here A10-A16 are +66 to +138 mm, A17-A20 are -8 to -18 mm,
the same in ROI 2. That is the patchwork of 12.1: the delays of different ejectors were tuned on different days at different belt
speeds. The migration keeps this exactly (as you asked); the offsets are then the part to re-tune once, in mm, at one known speed.

### 12.5 Tests (all without hardware)

`delay_ms` formula and pulse invariance (air centre stays at the nozzle for pulse 100 / 200 / 300); ratio, fallback below 20 samples, clamp
and warning; speed x 1.05 gives delay / 1.05; migration reproduces today's firing time (air centre) to 1 ms at ratio 1; config round trip
and the `delays_ms` mode switch; `late_ms` for a normal cashew and one first seen after the line; the fire timing columns; Pneumatic page in the
self-test.

### 12.6 Questions for the owner

1. Migrate with L from the first real `fire_timing` run (recommended) or use 63 ms now?
2. Keep the A10-A16 / A17-A20 patchwork as offsets (exactly today's behaviour), or start from offset 0 (pure geometry at the reference speed) and tune?
3. Clamp 10 % and N = 50 / minimum 20 as proposed?
4. A deliberate big speed change (e.g. 300 -> 500 mm/s) is outside the clamp: use the clamp and show the red warning until **Set speed reference** is pressed. OK?


### 12.7 Owner's decisions (2026-12-08) and what was built

Decisions: (1) L measured, not estimated. (2) No patchwork: every offset starts at 0 (pure geometry from the vernier distances) and ONE
global `valve_response_ms` (starts at 0) is subtracted for all ejectors. (3) clamp +-10 %, N = 50, minimum 20 samples. (4) a clamp
is logged in every fire_timing row (`clamp_event`, `raw_ratio`) and once a minute in grader.log; a red warning on the page until SET SPEED REFERENCE.

    delay_ms = (distance_mm + offset_mm) / (speed_used / 1000) - pulse_ms / 2 - late_ms - valve_response_ms

Differences to 12.3: the stored distance stays `distances_mm` (the vernier spacings, one copy); the line-to-nozzle distance is added up from them
(shown as LINE). The Pneumatic page shows OPENS (= the formula without late_ms: ms from the line crossing to the valve opening). The reference
speed per ROI is the speed implied by the farthest hand-tuned delay (A20 / A40) with the measured late, so that ejector keeps its old firing time.
`tools/migrate_timing.py` shows the table (below) and, with `--apply` and the program closed, writes the `timing` block (mode stays "delays_ms").
`timing.mode` = "delays_ms" is the old behaviour exactly; `delays_ms` is never written in distance mode.

Table at today's speed (ratio 1), pulse 200 ms, valve_response 0, late 63.6 ms (median of 569 fires of the old build, p10 48.8, p90 80.8):

```
late_ms = 63.6   from old cashew log 20261208: n=569  p10 48.8  median 63.6  p90 80.8
ROI 1: reference speed 493.2 mm/s (implied by A20: 4088.7 mm, delay 8127 ms, pulse 200, late 63.6); measured reference 4.5955 px/ms from cashews_20261208.csv, last 50 fires of ROI 1
ROI 2: reference speed 493.1 mm/s (implied by A40: 4085.0 mm, delay 8120 ms, pulse 200, late 63.6); measured reference 4.5400 px/ms from cashews_20261208.csv, last 50 fires of ROI 2

pulse 200 ms, valve_response 0 ms, all offsets 0, belt at the reference speed (ratio 1)
new delay = distance / speed - pulse/2 - late - valve_response;   diff = new - old;   mm = diff x speed (+ = the air comes later)

 EJ   from line mm   old delay ms   new delay ms     diff ms     diff mm
 A01         393.7            737            635        -102       -50.5
 A02         588.7           1050           1030         -20        -9.8
 A03         777.7           1505           1413         -92       -45.2
 A04         972.7           1895           1809         -86       -42.5
 A05        1169.7           2289           2208         -81       -39.9
 A06        1363.7           2677           2602         -75       -37.2
 A07        1558.7           3067           2997         -70       -34.5
 A08        1752.7           3480           3390         -90       -44.2
 A09        1947.7           3845           3786         -59       -29.2
 A10        2143.7           4350           4183        -167       -82.3
 A11        2335.7           4730           4572        -158       -77.7
 A12        2531.7           5230           4970        -260      -128.3
 A13        2726.7           5603           5365        -238      -117.2
 A14        2920.7           5945           5759        -186       -91.9
 A15        3114.7           6450           6152        -298      -146.9
 A16        3310.7           6860           6549        -311      -153.1
 A17        3505.7           6961           6945         -16        -7.9
 A18        3699.7           7349           7338         -11        -5.3
 A19        3894.7           7739           7734          -5        -2.6
 A20        4088.7           8127           8127          +0        +0.0
 A21         395.0            740            637        -103       -50.6
 A22         590.0           1050           1033         -17        -8.5
 A23         783.0           1505           1424         -81       -39.9
 A24         976.0           1895           1816         -79       -39.2
 A25        1171.0           2289           2211         -78       -38.5
 A26        1366.0           2677           2606         -71       -34.8
 A27        1561.0           3100           3002         -98       -48.4
 A28        1756.0           3510           3397        -113       -55.6
 A29        1949.0           3945           3789        -156       -77.1
 A30        2144.0           4400           4184        -216      -106.5
 A31        2339.0           4820           4579        -241      -118.6
 A32        2534.0           5230           4975        -255      -125.8
 A33        2726.0           5643           5364        -279      -137.5
 A34        2918.0           6000           5754        -246      -121.5
 A35        3114.0           6500           6151        -349      -172.1
 A36        3309.0           6910           6546        -364      -179.3
 A37        3504.0           6958           6942         -16        -8.0
 A38        3696.0           7342           7331         -11        -5.3
 A39        3892.0           7734           7729          -5        -2.6
 A40        4085.0           8120           8120          +0        +0.0
ROI 1: difference -153 .. +0 mm, largest change -153 mm
ROI 2: difference -179 .. +0 mm, largest change -179 mm

Nothing written (add --apply with the program closed).
```


---

## 13. Ejector output: STEP 1 built (coil image), STEP 2 proposed (PLC-side pulse, NOT built, waiting for approval)

### 13.1 STEP 1, built (2026-12-08): `relay_image_output.py`, config `relay_engine` ("image" default, "legacy" = the old `relay_output.py`)

Facts from the code that made it necessary: Modbus TCP through pyModbusTCP (`innovance_plc.py:35, 46-60`, host 192.168.1.88:502, unit 1, client
timeout 0.5 s, one `driver.lock` for every request); Inovance EC320, coils M100-M139 = ejectors 1-40 (address 100 + relay - 1), M140 conveyor,
M141 feeder (`inovance_config.json`, coil mode "Coil (FC01/05/15)"). The old engine did ON + a refresh write every 50 ms + OFF, one blocking request each,
in ONE thread (5 requests per 200 ms pulse; with 8 pulses open at once about 160 refresh requests per second), and `RelayOutput.fire()` itself asked
the driver whether the PLC is connected (`relay_output.py` `_refusal` -> `driver.is_connected()` takes `driver.lock`, which a running write holds until
its reply or the 0.5 s timeout): the grading thread could wait for Modbus.

New engine: pulse engine (heap by DUE TIME, instant, sets / clears bits of an in-memory coil image) + ONE sender thread (latest state wins: whenever
the image differs from the last frame, one FC15 with the whole image; no queue; while a valve is ON the image is sent again every `relay_keepalive_ms`).
The pulse ends `pulse` ms after the frame that carried its ON was SENT; a bit is never cleared before its ON was sent. Overlapping pulses on one ejector
= one longer pulse, both reported. A link error: pulses that are ON or due are DROPPED (result `DROPPED`, never fired late), reconnect, the first frame
is ALL-OFF. ALL-OFF also at start, STOP (image cleared at once), ALL RELAYS OFF and exit. If the PLC refuses FC15 (exception 1) the sender falls back to
single coil writes of the changed bits. `fire()` never touches the driver: the link state is a flag set by the sender.

**Keep-alive (open question for the owner).** The old diagnostics tool says the PLC ladder has a timer that auto-resets the coils (`innovance_plc.py`
`_hold_alive_worker`: "overrides the Inovance PLC internal ladder timer auto-reset"); it refreshed every 120 ms, this program every 50 ms. How long the PLC
really holds a coil is NOT known. The default stays 50 ms (the proven rate), but as ONE frame instead of one request per open valve.
`tools/plc_hold_test.py --relay 20` (owner, machine STOPPED, program closed, nobody at the nozzles) measures it; use about half of the result as
`relay_keepalive_ms`. If the PLC holds a coil much longer than 250 ms, 250 is enough.

### 13.2 STEP 2, proposal: the PLC makes the pulse

Goal: the PC writes ONE trigger per fire; the PLC owns the pulse length and the OFF. Then nothing on the PC side can leave a valve open (link loss, a crash),
and the pulse length does not depend on Modbus timing. Addresses below are PROPOSALS: the owner confirms that they are free in the PLC program.

| What | Modbus | PLC | Who writes |
|---|---|---|---|
| Valve request (exists) | coil 100-139 | M100-M139, ejector n = M(99 + n) | PLC (ladder), was the PC |
| FIRE trigger, ejector n | coil 200-239 | M200-M239 | PC sets 1, PLC resets to 0 |
| Pulse length, ejector n (ms) | holding register 1000-1039 | D1000-D1039 | PC, once at start and when the pulse is changed |
| Longest allowed pulse (ms) | holding register 1100 | D1100 (500) | owner, in the PLC |
| Heartbeat | coil 250 | M250 | PC toggles every 100 ms |
| Heartbeat time-out (ms) | holding register 1101 | D1101 (500) | owner, in the PLC |
| ALL-OFF | coil 251 | M251 | PC sets 1, PLC resets |
| Pulse running (optional status) | coil 300-339 | M300-M339 | PLC |

Ladder logic (IEC 61131-3 ST, one block per ejector n = 0..39; adapt the syntax to the PLC software; the existing M100-M139 -> output mapping stays):

```
// once: heartbeat watchdog
WD(IN := NOT (M250 changed), PT := D1101 ms);     // restarted by every toggle of M250
PC_OK := NOT WD.Q;

FOR n := 0 TO 39 DO
    preset := LIMIT(5, D[1000 + n], D1100);                    // ms, never longer than D1100
    trig   := M[200 + n] AND PC_OK;
    IF M[200 + n] THEN M[200 + n] := FALSE; END_IF;            // the PLC consumes the trigger
    RUN[n] := (RUN[n] OR trig) AND NOT T[n].Q AND PC_OK AND NOT M251;
    T[n](IN := RUN[n] AND NOT trig, PT := preset ms);          // a trigger during a pulse: IN low for one scan = timer restarts = one longer pulse
    M[100 + n] := RUN[n];                                      // the valve request (existing mapping to the output)
    M[300 + n] := RUN[n];
END_FOR
M251 := FALSE;                                                 // reset after one scan
```

IMPORTANT: the existing ladder has a timer that auto-resets M100-M139 (see 13.1). It must be removed or moved behind this block, or it will cut
pulses longer than its own time. Please send me that part of the ladder before this is built.

PC-side change (new engine `plc_pulse`, a subclass of the image engine, same `fire()` / timing rows):

* at start and whenever a pulse length changes: one FC16 writes D1000-D1039 (from `pulses_ms`); START refuses to run if the read-back differs;
* when a pulse is due: its bit in the TRIGGER image (coil 200+) is set and sent in one FC15; the sender then reads the trigger block (one FC01) every
  10 ms while a trigger is pending: bit 0 = the PLC took it (`consumed_ms` in the log); still 1 after 100 ms = `TRIGGER_NOT_CONSUMED` (logged, bit cleared, counted);
* no refresh, no OFF write, no pulse timer on the PC; overlapping pulses are merged by the PLC;
* M250 toggled every 100 ms by the sender; ALL-OFF = M251 at STOP, exit and reconnect;
* `fire_timing_*.csv` keeps due, image, frame sent, reply, `consumed_ms`; `on_actual_ms` is no longer measurable on the PC (optional: read M300+ at 10 ms).

Risks: the PLC scan time adds to the start error (ask the PLC program for its scan time); the PC and PLC pulse registers must agree (read-back at START);
a PLC program change is needed and has to be tested with the valves disconnected first.

---

## 14. Live change and AUTOSAVE while RUNNING (PROPOSAL, 2026-12-09: not built, waiting for approval)

**Owner's wish:** changing a value in the UI (colour, size, ejector / pneumatic settings, ...) while RUNNING should take effect at once, be saved
automatically, and show a small "Autosaved" notice.

**Today:** these actions are refused while RUNNING with a "Stop first" message (`_save_colour_size`, COLOUR SPLIT, SIZE GRADES READY, colour threshold,
PASS / FIRE, `_save_vision_settings`, camera source, PLC connection, white calibration, flow / line). Saving is by a SAVE button (some with a confirm
list old -> new). The grading loop reads `size_config`, `grading` and the mapping from `shared_state` each cashew.

**Proposed build (in order, one commit each, tests after each):**
1. `autosave.py`: one small helper. A page calls `autosave.changed(section)` after a valid edit; it waits 600 ms (so typing is not saved per
   key), validates, swaps the new values into `shared_state` under `shared_state.lock` (one atomic swap, never half-written), writes the file
   (temp file + rename), logs old -> new in `logs/settings_changes.log`, and shows "Autosaved HH:MM:SS" as a small label that fades after 2 s.
   A value that fails validation is NOT applied or saved; the field turns red and the notice says "not saved: <reason>".
2. Pages in this first round (value fields only): Colour Size (size table, colour threshold, double length, shape limits), Pneumatic
   (pulse, distance, delay, speed), Sorting Logic / Grading rules (voting, confidences), class -> ejector mapping.
3. The "Stop first" guard is removed ONLY for those value fields. It stays for everything that changes hardware or camera state:
   camera source / reopen, PLC connection, white calibration, ROI / decision line / flow direction, training, model change, ejector check, manual fire.
4. An ejector pulse that is already waiting keeps the delay it was scheduled with (only new decisions use the new values). A cashew is graded
   with ONE consistent settings snapshot (taken when its decision is made), never half old / half new.
5. Tests with a fake PLC: change while RUNNING -> next decision uses the new value, the file holds it, the log line exists, an invalid value is
   rejected, a half-typed value is never applied. `tests/test_tracking_replay.py` stays green. Self-test extended.

**Questions for the owner (no guessing):**
- Q1. The three switches COLOUR SPLIT, SIZE GRADES READY and PASS / FIRE decide where cashews go. Should they also change live while RUNNING
  (proposal: yes, but with the usual confirm question; the confirm is shown even while RUNNING), or stay "Stop first"?
- Q2. The SAVE COLOUR & SIZE confirm list (old -> new): remove it for live fields (the change is in `settings_changes.log` anyway), or keep it?
- Q3. A mapping change (class -> ejector) while RUNNING: allow live (proposal: yes, new decisions only), or stay STOPPED-only?
- Q4. Where should the "Autosaved" notice be: bottom-right corner of the window (proposal), or next to the field that changed?
- Q5. Should the SAVE buttons stay (as a manual "save now") or disappear?

**Not testable without the machine:** the effect on real valves and timing while values change under load.

---

## 15. Machine start sequence: MANUAL / AUTO for 2 conveyor motors and 3 feeders (PROPOSAL, 2026-12-11: not built, waiting for approval)

**Owner's wish:** a MANUAL / AUTO toggle. Devices: conveyor motor 1, conveyor motor 2, feeder 1, feeder 2, feeder 3.
- **AUTO:** press the start button -> they switch ON one by one with a delay: motor 1 -> motor 2 -> feeder 1 -> feeder 2 -> feeder 3.
  If anything between motor 1 and feeder 3 does not work, feeder 3 must NOT switch on (the same for every later device).
- **MANUAL:** every device has its own ON / OFF button; any can be switched by hand.
- **Now only the UI.** The PLC integration code and the pins come later from the owner.

**Today:** START / STOP on Home only sets grading RUNNING / STOPPED (`_on_start_stop`); it drives no motor or feeder. M140 (conveyor) and
M141 (feeder) are protected addresses in `relay_output.py` / `plc_mapping.py`; no code writes them and none will in this step.

**Proposed build (one commit each, tests after each):**
1. `machine_sequence.py` (no tkinter, no PLC): the five devices, MANUAL / AUTO mode, and the sequence logic as a small state machine.
   Each device has a state: OFF, STARTING, ON, FAULT. A device goes ON only if the one before it is ON and its **feedback check** says OK.
   If a check fails (or times out), the sequence STOPS there: the later devices stay OFF, the failed one shows FAULT with the reason, and
   the screen says "Sequence stopped at <device>: <reason>". The devices that are already ON stay ON (proposal; see Q4).
   The hardware is behind one interface `MachineIO` with two methods per device (`switch(device, on)` and `feedback_ok(device)`).
   For now only a **FAKE** `MachineIO` exists (simulated, for the UI and the tests). Nothing writes to the real PLC.
2. UI: a MACHINE card on Home (next to START / STOP): toggle MANUAL | AUTO; five rows (name, state lamp, ON / OFF button in MANUAL);
   AUTO shows a button "START MACHINE" / "STOP MACHINE" and the step list with the current step lit. The mode and the delays are saved.
3. Self-test (fake IO): AUTO runs in order with the delays; a faked failure at feeder 1 -> feeder 2 and feeder 3 stay OFF, the message names
   feeder 1; MANUAL switches each device alone; stopping works in any state.
4. Later (owner gives the integration code and pins): a real `MachineIO` for the PLC, written through its own safe path; then we decide
   if the protected M140 / M141 rules change. **Not part of this step.**

**Questions for the owner (no guessing; machine values are yours):**
- Q1. Is "START MACHINE" a NEW button for the motors and feeders, separate from the grading START / STOP (proposal: yes, separate; grading START
  stays as it is and never starts a motor)? Or should the one START button do both?
- Q2. The delays between the steps: one value for all, or one per step? What numbers? (UI default placeholder 3 s; you change it.)
- Q3. "If it does not work": what tells us a device works? A feedback signal from the PLC (a "running" input per device), or a timeout without
  a fault input? (UI shows a field "feedback input" per device; the real signal comes with your integration code.)
- Q4. When a step fails: leave the earlier devices running (proposal), or switch them all OFF again?
- Q5. STOP MACHINE in AUTO: all OFF at once, or in the reverse order (feeder 3 first ... motor 1 last)? Same delay?
- Q6. In MANUAL mode, should the program refuse to switch a feeder ON while no conveyor motor is ON (proposal: warn only)?
- Q7. Should grading START be blocked until the machine sequence is complete (AUTO mode)?

**Not testable without the machine:** real motors, feeders, feedback signals and timing.

## 16. NeuraControl cloud reporting (PROPOSAL, 2026-12-12: not built, waiting for approval)

**Owner's wish:** send production reports, heartbeats and machine status to NeuraControl (`POST /api/v1/telemetry` every 60 s,
`POST /api/v1/heartbeat` every 20 s), keep records while the internet is down, never affect grading.

### What the program has today
- One row per cashew goes to `CashewLog` (`cashew_log.py`), which already has its own writer thread. `result` = GOOD, UNDEFINED,
  REJECTION, DOUBLE KERNEL, a defect class name, LOST, or MERGED / NOISE / BACKGROUND (not cashews); `grade` = size grade of GOOD.
- Decisions are made only while RUNNING.
- **No measured weight** (no scale): only the setting AVG CASHEW WEIGHT (g).
- Software version = git commit; model version = active CNN file and YOLO file; FPS = camera fps and AI fps.
- The machine uses the Inovance PLC (Modbus TCP). There is no ESP32 in this program.

### Rule: grading is not affected
- Counts are read **inside the CashewLog writer thread** (an optional listener), so the grading thread gets no new code at all.
- Phase, fps, camera and PLC state are only read. The cloud code never writes to `shared_state`, the PLC or the settings.
- Network work runs in its own threads with timeouts. Every error is caught; a cloud failure only turns the lamp red.
- Cloud Reporting is OFF until the owner enables it; OFF = no threads send anything.

### Files
New: `neuracontrol/` (`configuration.py`, `collector.py`, `offline_queue.py`, `cloud_client.py`, `worker.py`), `neuracontrol_ui.py`,
`tests/test_neuracontrol.py`, `tools/fake_neuracontrol_server.py`.
Changed: `cashew_log.py` (listener), `cashew_cnn_grader.py` (start / stop, card, lamp), `app_paths.py`, `.gitignore`.

### Design
- **Settings:** card on the Network page: URL (https only), Machine ID, API Key (shown masked), SAVE, TEST CONNECTION, ENABLE, DISABLE.
  Stored in `~/.config/gsn_v21/neuracontrol.json`, file mode 600, outside git. The key is never logged. Certificates are checked,
  redirects are not followed. Changing them asks the admin password.
- **Counts:** per interval (not lifetime), so RESET COUNTERS changes nothing. `grade_counts` = GOOD split by size grade, everything
  else by its result name; names come from the rows, none are written in the code. total = good + undefined + rejected always.
- **Time:** running / idle / downtime seconds from a monotonic clock. Never from PC uptime or program start.
- **Queue:** SQLite. Each closed interval gets one `event_id`, kept for every retry; deleted only after a 2xx answer. The open interval
  is saved every 5 s (a power cut loses at most 5 s of counts). Retry 5 s doubling to 5 min; backlog is sent oldest first.
  A wrong key keeps all records. A record the server refuses as invalid is set aside (not deleted) so it does not block the rest.
- **Lamp (top bar):** green = the server answered recently, yellow = uploading / reconnecting, red = failed. The card shows last upload,
  last heartbeat, pending records, enabled / disabled. A saved key alone never shows green.
- A closed program sends nothing; the website then shows the machine offline.

### Questions for the owner (proposal in brackets)
1. **Categories** [good = GOOD (with PASS); rejected = REJECTION, DOUBLE, defect classes; undefined = UNDEFINED + LOST].
   Note: while SIZE GRADES READY is off, good cashews are counted by the program as UNDEFINED, and are reported that way.
2. **Weight:** send count x AVG CASHEW WEIGHT marked `"weight_source": "estimated"`, or send null? You asked for no estimates [null].
3. **Status / time:** [running = RUNNING with camera connected; downtime = RUNNING but camera or model missing; idle = STOPPED;
   status Error = downtime, Running, Stopped]. When should the website show "Idle" instead of "Stopped" or "Running"?
4. **Server:** does it exist? Needed: how the API key is sent (e.g. `Authorization: Bearer`), the address for Test Connection, what a
   success answer looks like, and that it ignores a repeated `event_id` (without this a lost answer can count an interval twice).

### Steps (one commit each, tests after each)
1. Collector and queue, with tests. 2. Client, worker, fake server: offline, reconnect, duplicates, restart tests.
3. Network card and lamp, screenshot check, `ui_selftest.py`. 4. Frame rate with reporting off and on, `REPORT.md`, setup instructions.

**Not testable here:** the real server, the real machine, a long outage in production.

### 16a. Owner's answers (2026-12-12)
Good = GOOD, PASS; rejected = REJECTION, DOUBLE, all defect classes; undefined = UNDEFINED, LOST. Weight = null, never estimated.
Running / Idle (no cashew for 30 s, configurable) / Stopped / Error; Offline = no heartbeat for 90 s (server). Order: website first, then the
Python module, then one real machine. The actual API is in REPORT.md (45).
