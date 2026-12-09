# GSN_V21 Cashew Grader: complete application description (for recreation)

Written 2026-12-09 from the code and the project documents (`PLAN.md`, `REPORT.md`, `CLAUDE.md`, `FINAL_PROMPT.txt`).
Purpose: someone who has this file and the machine facts can rebuild the application. Where a value belongs to the owner
(machine values) the file says so and gives no number of its own. Start values that the owner gave are quoted as such.

---

## 1. What the application is

A Linux desktop program (Python 3, Tkinter) that sits on a cashew sorting machine and, for every cashew on the belt:

1. takes pictures with an industrial camera,
2. finds each cashew (YOLO), cuts it out and classifies it (CNN),
3. follows it as ONE identity while it rolls along the belt (tracker),
4. collects the votes of all its frames and makes ONE decision when it crosses the Decision line,
5. measures colour (SW / WW) and size (mm) for good cashews and picks a size grade,
6. fires the air valve (ejector) mapped to that class or grade, at the right moment, through a PLC,
7. logs everything and saves pictures for later teaching and retraining.

It also contains the whole teaching workflow: unlabelled picture inbox, labelling, dataset building, CNN training with
reports, model selection, and a self-test that runs the whole program without the machine.

Look and layout come from the owner's earlier 5-track project ("CASHEW X AI"); the UI theme is ported from it.

---

## 2. Machine and hardware facts

| Item | Fact |
|---|---|
| Camera | HIFLY MV518UC-O2C, USB3 Vision, 2448 x 2048, BayerGB8, about 70 fps free running. Driven through **Aravis** (`gi`), not `cv2.VideoCapture`; it is not a `/dev/video*` device. It cannot be opened by two programs at once. |
| Bayer | converted with `cv2.COLOR_BayerGR2BGR` (OpenCV's names are shifted by one) |
| PLC | Inovance EC320, Modbus TCP `192.168.1.88:502`, **coils**. Relay r -> coil address `100 + (r - 1)` (M100 ...). |
| Ejectors | relays 1-40. ROI1 = 1-20, ROI2 = 21-40. **Relay 1 and relay 21 are the reject relays.** Conveyor = M140 (relay 41), feeder = M141 (relay 42): the grader never drives them from grading. |
| Belt | blue belt with dark gaps between the rollers; two lanes (ROI1, ROI2); the cashew rolls. About 4.4 m from the Decision line to relay 20 / 40. |
| Timing | "time mode" (belt speed) now; an encoder will be added later (designed as a clock interface, not built). |
| Screen | 1920 px class, 14+ classes on screen. |
| Models | YOLO detector (ultralytics `.pt`, in `saved_models/`), CNN classifier (MobileNetV2, 224 x 224 checkpoint `.pth` + `.json` with class names), optional `FastSAM-s.pt`. |

Python libraries used: tkinter, Pillow, numpy, opencv, torch / torchvision, ultralytics, scipy, pymodbus-style Modbus code
inside `innovance_plc.py`, gi (Aravis), matplotlib (training reports).

---

## 3. Program structure and data flow

```
 camera thread (camera_backends.CameraThread, Aravis / file / folder source, auto reconnect, FFC white calibration, recorder)
      |  frames (BGR, capture timestamp)
      v
 processing thread (cashew_cnn_grader.py, "grading loop")
      for each frame, for each ROI (lane):
        YOLO detect -> mask by blue-background removal (segmentation.py)
        -> crop (preprocess.py: tight box, square pad, 224 x 224)  -> CNN class + confidence
        -> view features / view (view_features.py)  -> colour LAB + size (colour_size.py, defect_size.py)
        -> lane tracker (lane_tracker.py): one ID per cashew, fragments merged, noise dropped
      when the centroid crosses the ROI's Decision line:
        decision.decide(votes) -> class / GOOD / UNDEFINED / reject reasons
        GOOD -> colour (SW/WW) -> size grade (size table) -> ejector from the mapping
        fire time = fire_timing / belt_timing  -> relay_image_output.fire(relay, delay, pulse)
      logging: cashew_log (CSV + frame JSONL), fire_timing_log, detect_capture, undefined_capture, production_capture
      |
      v
 relay output thread (relay_image_output.py): coil image, sends ONE frame to the PLC; no timing path waits for Modbus
      |
      v
 Inovance EC320 (innovance_plc.py, Modbus TCP) -> valves

 Tk main thread (cashew_cnn_grader.App): pages, status pills, alarms, START / STOP, tools windows; refreshes 15 pictures per second
```

Shared state: `SharedState` (in `cashew_cnn_grader.py`) holds the phase (`READY` = STOPPED, `RUNNING`, drawing phases), ROIs, lines,
mapping, grading settings, size config, counters. Reads and writes go under `shared_state.lock`; the config is saved to
`pneumatic_config.json` by `save_to_config`.

Entry point: `cashew_cnn_grader.py` (run from anywhere; all paths via `app_paths.py`). The program always opens **STOPPED**.
EXIT stops and saves, then ends the process directly (`App.HARD_EXIT`).

---

## 4. Files and what each does

### Core
| File | Role |
|---|---|
| `cashew_cnn_grader.py` | SharedState, camera/processing threads, the grading loop, the whole UI (all pages), START/STOP, autosave of Colour Size |
| `app_paths.py` | every folder / file location relative to the program folder |
| `camera_backends.py` | Aravis backend, file/folder backend, reconnect, exposure / gain / fps limit, FFC (white calibration), recorder with replay at recorded timing |
| `segmentation.py` | cashew mask by blue-background removal; belt colour taught from an empty belt; fallback "differs from empty belt" for very dark cashews |
| `preprocess.py` | the ONE way a crop is prepared for the CNN (live, labeler, training): tight box, padded square, 224 x 224 |
| `lane_tracker.py` | one tracker per ROI: IDs `R1-000123` / `R2-000045`, mask centroid, global assignment (Hungarian), no backward moves, time-based hold, fragments MERGED, tiny boxes NOISE, never-moving detections BACKGROUND |
| `flow_geometry.py` | Decision line (vertical or horizontal) and flow direction (4 directions), crossing test |
| `view_features.py` | per-frame numbers (aspect, solidity, bay depth, hollow, hollow offset, symmetry, edge) and the view TOP / BACK / NECK / OTHER by owner-set limits (none built in) |
| `decision.py` | the voting and decision rules (section 6) |
| `grading_config.py` | the `grading` block: defaults, merge with stored values, defaults version migration |
| `engines.py` | inspection engines (View, Shape, Colour, SW/WW, Size) with OFF / SHADOW / ACTIVE; shape and double-kernel rules |
| `colour_size.py` | colour metric, SW / WW split, size table, grades W180...W450, SW180...SW450, BUDDS, SW_BUDDS |
| `size_teach.py` | "TEACH FROM CAMERA": limits = mean +- k x std |
| `defect_size.py` | length of the largest skin patch from colour alone |
| `second_ejector.py` | second ejector "W320 (1)" for the W320 grade: LENGTH SPLIT, BUSY or ALTERNATE |
| `relay_mapping.py` | class / grade -> ejector mapping rules, validation |
| `plc_mapping.py` | ejector -> PLC coil table and its change log |
| `fire_timing.py`, `belt_timing.py`, `belt_speed.py` | delay formulas, distance mode, rolling median of the measured belt speed |
| `relay_output.py` | the only door to ejectors (legacy engine, also holds the rules and result texts) |
| `relay_image_output.py` | default engine: coil image, keep-alive, ONE frame per send |
| `ejector_check.py`, `ejector_check_ui.py` | automatic ejector check with coil read-back |
| `innovance_plc.py` | PLC driver and its own diagnostic GUI. **Do not change without asking.** |
| `plc_diag_ui.py` | PLC DIAGNOSTICS window (ejector -> coil table, pulse button per ejector, SAVE MAPPING with supervisor password) |
| `alarms.py` | alarm texts and the SAFETY pill (camera, PLC, conveyor stopped with pending rejects, disk space) |
| `supervisor.py`, `auto_learning.py` | passwords for protected actions (supervisor, admin); AUTO LEARNING switch (default OFF) |

### Logging and capture
`cashew_log.py` (history of every cashew), `fire_timing_log.py` (measurement of every fire), `detect_capture.py` (one picture of every
fired cashew), `undefined_capture.py` (every Undefined / lost / double cashew), `production_capture.py` (automatic inbox pictures for teaching),
`perf.py` (time per stage of the grading loop), `ui_debug.py` (photographs the window).

### Teaching and training (ported from the 5-track project, kept close to the original)
`ui_theme.py`, `teach_ui.py`, `dataset_ops.py`, `production_capture.py`, `training.py`, `training_ui.py`, `model_ui.py`, `class_registry.py`,
`dataset_import.py`, `training_report.py`, `ai_auto_labeler.py`.
Additions that are NOT in the 5-track files (marked `GSN_V21`): CONFUSION folder (never trained), trash (never emptied by the program),
multi-step undo (`dataset_ops.Changes`, `logs/dataset_changes.log`), training report graphs next to the model.

### Folders
`saved_models/` (YOLO / CNN files, `active_models.json`), `programs/<name>/{dataset,testset,inbox,confusion,trash}` (not in git), `logs/`,
`captures/`, `detects/`, `samples/`, `design/pages` (screenshots), `external_tools/` (unmodified copies of the TCM tools, do not edit),
`tests/`, `tools/`, `proposals/` (patches not applied), `reports/`, `docs/`.

### Config files
`pneumatic_config.json` (main settings, below), `inovance_config.json` (PLC address, ejector -> coil table), `machine_config.json` (supervisor
password hash; never written to logs), `cashew_class_mapping.json`, `saved_models/active_models.json`.

---

## 5. Settings (`pneumatic_config.json`)

Top-level keys: `conveyor_speed_mm_s`, `distances_mm` (per ejector, from the vernier spacings), `delays_ms`, `common_pulse_ms`, `pulses_ms` (per ejector),
`relay_engine` ("image" default or "legacy"), `relay_keepalive_ms`, `timing` (`mode` "delays_ms" or "distance", `reference` speed per ROI,
`valve_response_ms`, `offset_mm` per ejector), `mapping` (class -> ejector per ROI), `priority_rules` (combination rules), `size_config`
(px per mm per ROI, `roi_length_mm`, size table `grades`, `colour` {metric, threshold, sw_above, enabled}, `size_ready`, `second_ejector`, teach values),
`opencv_filter` (old dark-spot filter, default OFF), `class_confs`, `yolo_model_path`, `yolo_conf`, `roi1`, `roi2`, line positions (`line_x_full`,
`line_y_full`, `line2_*`, `link_lines`), `flow_direction`, `production_capture`, `no_fire`, `camera_source`, `camera` (colour gains), `capture_classes`,
and the `grading` block (voting, priority, good / skin / reject classes, views, segmentation, tracker, frame_log, per_class, allowance_mode, engines,
shape, double, rules, avg_cashew_weight_g, defaults_version).

---

## 6. The decision logic (`decision.py`)

One decision per tracked cashew, when its mask centroid crosses its ROI's Decision line (crossing time interpolated between frames).

**Votes.** Each usable frame gives a vote: CNN class + confidence, YOLO class + confidence, view. A cut-off crop at the ROI edge is tracked but does not vote.
A class is "seen" when enough frames reach its confidence limit.

**Start values (owner, 2026-10-09; tuned since):** defect confidence 0.50 in at least 2 frames; GOOD confidence 0.80 (currently 0.5) in at least 3 frames;
REJECTION 0.50 in at least 2 frames; NECK needed in M frames (0 = rule on hold); a TESTA / TESTA SMALL vote from a NECK frame counts as 2 frames;
"one defect frame blocks GOOD" = OFF. Per-class rows (`per_class`: confidence, min frames, size allowance in mm) override the global values;
critical classes (UPW, OIL, PKW1, PKW2, TESTA) never get an allowance. TESTA SMALL starts with a 2.0 mm allowance (SHADOW).

**Order of rules:**
1. Always-reject reasons: APPEARED_AFTER_LINE, STUCK, DOUBLE_OR_TOUCHING; a cashew lost before its line is decision LOST (counted, never fired).
2. Double kernel (`engines.is_double`: detection longer than `max_single_length_mm` in enough frames) -> DOUBLE KERNEL -> reject ejector.
3. REJECTION seen (YOLO class, or CNN when retrained) -> REJECTION -> reject ejector. Checked before every other class.
4. Owner's combination rules (`priority_rules`).
5. UPW seen, or skin (TESTA / TESTA SMALL) together with another defect -> UPW. Next to skin, ONE piece frame (PKW1 / PKW2) is enough -> PKW.
6. Highest class of the priority list that was seen: UPW, PKW2, PKW1, OIL, BROWN, DW2, DW1, TESTA, TESTA SMALL, WHITE_DW (editable).
7. No defect, enough GOOD votes, NECK seen (or rule on hold) -> GOOD -> colour -> size grade.
8. No defect, enough GOOD votes, NECK not seen -> UNDEFINED `not_rolled`.
9. Anything else -> UNDEFINED (too few frames, low confidence, class not mapped, no clear vote, size outside every grade, SIZE_NOT_READY).

Class names are normalised (`CLASS_ALIASES`: BACK_CUT_OIL = OIL, "double kernels" = DOUBLE). PASS classes (`grading.good_classes`, e.g. Pneumatic chips)
are treated like GOOD and go to the size grade ejector; REJECTION, DOUBLE, Undefined and the reject classes can never be PASS.
EDGECUT is a reject class (always the reject ejector under its own name).

**GOOD -> colour -> size.** Colour: one number per cashew = median over its frames of LAB b* (or a*, L*) inside the eroded mask. A threshold splits SW from WW;
`sw_above` says on which side scorched cashews lie; the COLOUR SPLIT switch (`colour.enabled`) turns the split on (off = every GOOD cashew uses the W grades).
Size: `minAreaRect` length (median over frames), width, area, converted with px per mm from the Vision ROI calibration. Size table: MIN / MAX length
per grade (`min <= length < max`, empty = no limit). Owner's start lengths (mm): W180 30+, W210 28-30, W240 26-28, W320 24.5-26, W450 18-24.5, BUDDS below 18.
SIZE GRADES READY off = SHADOW: the grade is only logged and GOOD goes to the reject ejector. All three (table, colour split, size ready) are the owner's;
code never changes them. Second ejector "W320 (1)": same W320 limits, mapped to another ejector, LENGTH SPLIT / BUSY / ALTERNATE.

**Inspection engines** (View, Shape, Colour, SW/WW, Size): OFF = not measured, SHADOW = logged as "would reject" and never fires, ACTIVE = may turn GOOD into a reject.
An engine can never accept a reject. Shape defaults: solidity 0.75, area 100 mm2, length 16 mm, L/W 1.15.

---

## 7. Firing

**Mapping.** Class / grade -> ejector comes ONLY from the mapping (`relay_mapping.py`): no class name is tied to an ejector number in code. Several classes per ejector
are allowed; a class is on one ejector per ROI; no mapping -> reject ejector 1 / 21. Relay 1 and 21 are reject only. ROI1 uses relays 2-20, ROI2 22-40 for classes and grades.

**Delay.**
`delay_ms = (distance_mm + offset_mm) / (speed_used / 1000) - pulse_ms / 2 - late_ms - valve_response_ms`
The cashew must be in front of the nozzle in the middle of the pulse. In `timing.mode = "delays_ms"` the stored hand-tuned delay is used; in `"distance"` mode
the formula uses the measured belt speed (rolling median of N = 50, minimum 20 samples, clamped to +-10 % of the reference speed; clamps are logged and shown red
until SET SPEED REFERENCE). Fire time already passed -> no fire, logged LATE.

**Output engine (`relay_image_output.py`, default).** A pulse = coil written ON, written ON again every keep-alive (50-100 ms) while it lasts, then OFF.
All ejector bits live in an image; ONE frame per send; the timing path never waits for Modbus; a pulse is never fired late after a link outage (dropped and logged);
ALL-OFF at STOP, exit and reconnect. The legacy engine (`relay_output.py`) writes each coil itself. A proposed PLC-side pulse (PLAN section 13.2) is NOT built.

**START / STOP (the only control).**
- RUNNING = grading fires the valves. STOPPED = nothing fires from grading, waiting pulses are cancelled, the manual buttons work.
- START: single click; needs ROI1, ROI2 and the Decision line(s) set; refused while the ejector check or a training runs.
- STOP: **hold the button 1 second** (owner's decision; a shorter press is ignored and logged "STOP press ignored"). STOP cancels waiting pulses and switches off coils that are ON.
- DRY-RUN and MASTER EJECTOR were removed on purpose and must not come back.

**Manual fire** (row lightning buttons, TEST FIRE, FIRE ALL, SEQUENCE ALL, ejector check, mapping window): real PLC, only when STOPPED, logged in
`logs/manual_fire_*.csv`. FIRE ALL, SEQUENCE ALL and the ejector check ask "Make sure nobody is at the nozzles" first; one pulse fires at once.
ALL RELAYS OFF NOW is always allowed (ejectors 1-40 only, never conveyor or feeder, never the PLC's `fire_all` / `sequence_all` / `all_off`).

---

## 8. The user interface

Menu pages: **Home, Pneumatic, Sorting Logic, Colour Size, Vision ROI, Teaching CNN, Dataset Capture, Teaching YOLO, AI Model Select, Test Console, Network, Info.**
Status pills (top): camera, PLC, conveyor, machine state / SAFETY. Dark theme from `ui_theme.py` (EngineButton, FlatButton, Segmented, ToggleSwitch, Histogram ...).

| Page | What it has |
|---|---|
| **Home** | START / STOP engine button (green ring = running, red = stopped), RUNNING / STOPPED text, CONVEYOR and FEEDER buttons, live picture (ROI crops with boxes, IDs, class), KPI tiles (counts, kg/hr), recent results history with CLEAR HISTORY, alarm box with ACKNOWLEDGE, camera and AI fps, golden-capture tool |
| **Pneumatic** | per ejector: distance, delay, pulse, OPENS time, LINE distance, mapped classes (chips, PASS / FIRE toggle), fires per ejector, last fire, engine switches OFF / SHADOW / ACTIVE with counts, SET SPEED REFERENCE, RECALCULATE DELAYS, manual tools (TEST FIRE, FIRE ALL, SEQUENCE ALL, ALL RELAYS OFF NOW, RUN EJECTOR CHECK 1-40, OPEN PLC DIAGNOSTICS), ejector picker (class -> ejector), SAVE PNEUMATICS |
| **Sorting Logic** | voting values, per-class rules (confidence, frames, allowance), priority list and combination rules (ADD RULE), view tuning with live numbers, segmentation / tracker values, TEACH BELT COLOUR, RESET COUNTERS, TEACH FROM CAMERA, SAVE SORTING LOGIC / CONFIG |
| **Colour Size** | size table (MIN / MAX per grade, ejector per grade), COPY WW -> SW, colour metric / threshold / side, TEACH WW / TEACH SW with histograms and APPLY SUGGESTION, COLOUR SPLIT and SIZE GRADES READY switches, shape limits and double rule, second ejector W320 (1), live last-cashew values, **autosave (see section 9)**, SAVE COLOUR & SIZE |
| **Vision ROI** | draw ROI1 / ROI2, set Decision line (linked or per ROI), flow direction, calibration (ROI length mm -> px per mm), camera source (Aravis / test file / folder), exposure, gain, fps limit, colour gains, white calibration (TEACH WHITE), recorder, MEASURE OBJECT, SAVE VISION SETTINGS |
| **Teaching CNN** | inbox, labelling, confirm into dataset, CONFUSION, trash, undo, check confusion, START TRAINING, label-mismatch review |
| **Dataset Capture** | capture images to class folders (CAPTURE IMAGE TO FOLDER) |
| **Teaching YOLO** | annotate boxes, rename / delete labels, START YOLO TRAINING, activate a model |
| **AI Model Select** | model cards, class-change confirmation before activating (only while STOPPED) |
| **Test Console** | test tools |
| **Network** | PLC connection (IP, port, unit, register type, base register; SAVE & CONNECT PLC), camera status, PLC diagnostics |
| **Info** | settings summary (models, engines, tracking, logs, mode) |

Windows: PLC DIAGNOSTICS / ejector mapping, EJECTOR CHECK, ejector picker, training windows, save-summary dialog.

---

## 9. Live changes and autosave (2026-12-09)

- Value changes do not ask to stop the machine. Removed refusals: PASS / FIRE, PLC connection, flow direction, SAVE VISION SETTINGS, Colour Size
  (COLOUR SPLIT, SIZE GRADES READY, APPLY SUGGESTION).
- **Colour Size autosave:** 0.8 s after the last key the page validates, applies to the running grader (the next decision uses the new values), writes the file,
  logs `AUTOSAVE COLOUR & SIZE` old -> new in `logs/settings_changes.log`, and shows a green "Autosaved HH:MM:SS" in the bar of the page. A wrong value is not applied;
  a red "NOT autosaved: reason" is shown. No pop-up.
- **Still "Stop first" on purpose** (they change the machine itself): DRAW ROI / SET LINE, camera source change (reopen), TEACH WHITE, training and confusion check
  (same graphics card), manual fire, ejector check, model activation.
- **Not done yet:** autosave and notice for Pneumatic, Sorting Logic, class -> ejector mapping and Vision pages (PLAN section 14).

---

## 10. Logs and data written

| File | Content |
|---|---|
| `logs/grader.log` | everything (STATE changes, STOP press ignored, clamps, errors) |
| `logs/cashews_YYYYMMDD.csv` | one row per cashew: time, ID, ROI, frames, votes, views, final class, reason, colour, SW/WW, size, grade, relay, fire, `defect_mm` ... |
| `logs/frames_YYYYMMDD.jsonl` | per-frame votes and features (kept `keep_days`, default 7) |
| `logs/fire_timing_YYYYMMDD.csv` | per fire: due, image, frame sent, reply, late, clamp event, raw ratio |
| `logs/manual_fire_*.csv` | every manual pulse |
| `logs/settings_changes.log` | every change of size table, colour, switches, PASS / FIRE, autosaves (old -> new) |
| `logs/dataset_changes.log` | teaching dataset changes (undo) |
| `detects/<class or grade>/<date>/<time>_<id>_A<ejector>.jpg` | picture of every fired cashew |
| `captures/undefined/<date>/...` | Undefined / lost / double cashews (full frame + crop) |
| `programs/<name>/inbox` | automatic capture for later labelling |
| `saved_models/*_curves.png, _classes.png, _confusion.png` | training reports next to the model |

---

## 11. Teaching and training

- Training data: `programs/Default/{dataset,testset,inbox}`, built by `dataset_import.py` (copies from older folders, never moves or deletes originals). One folder per FINAL class name.
- CNN: MobileNetV2, 224 x 224, every image through `preprocess.py` exactly as in live grading; augmentation (random resized crop, flips); training report with curves, per-class bars, confusion matrix.
- Rough guide in the reports: under 100 images per class = low, under 50 = too few.
- REJECTION comes from the YOLO class until the CNN is retrained with it.
- AI auto-labeler proposes labels for the inbox; production capture fills the inbox automatically (shares for uncertain / reject / good, daily limit, free-disk guard, working hours).
- Protected actions (clear inbox, save relay mapping) need the supervisor password; AUTO LEARNING needs the admin password and is OFF by default. No password is in the code, config or logs.

---

## 12. Testing

- Unit tests: `python3 -m unittest discover -s tests` (303 tests; no camera or PLC needed). Key ones: `test_tracking_replay.py` (must stay green), `test_decision.py`, `test_relay_output.py`, `test_relay_image_output.py`, `test_colour_size.py`, `test_start_stop.py`.
- Whole-program self-test with a **fake PLC**: `python3 tools/ui_selftest.py design/pages [tools/selftest_teaching.py | selftest_flow.py | selftest_pages.py | selftest_autosave.py]` (simulated belt from `samples/rolling_example`, temporary settings, window off screen, photographs every page).
- UI checks off screen: start with `GSN_UI_OFFSCREEN=1`, photograph with `ui_debug.py`.
- `tools/replay_tracks.py` replays real runs; `tools/profile_grader.py` times the loop; `tools/migrate_timing.py` shows / applies the distance-mode timing table.
- **My own tests never contact the real PLC.** Real valves, cashews and timing can only be checked on the machine.

---

## 13. Rules for whoever changes the code

- Reply and write documents in English (the owner's terminal cannot render Tamil). Big change: write the plan, commit it, wait for approval. One commit per finished step; syntax check (`ast`), run tests, say what changed and how to test it, then stop.
- Never guess machine values: relay mapping, voting N and thresholds, valve delay, belt speed, SW/WW threshold, size grade limits, double-kernel sizes, what the "top side" looks like. Ask.
- Do not change `innovance_plc.py` without asking. Do not modify the external reference projects or `external_tools/`.
- All ejector driving goes through `relay_output.py` / `relay_image_output.py`: relays 1-40 only, never M140 / M141.
- One cashew = one ID = one decision = at most one fire.

---

## 14. Build order to recreate it

1. `app_paths`, camera backends (Aravis + file source, reconnect), FFC, recorder.
2. `relay_output` + PLC controller wrapper (relays 1-40 only), fake PLC for tests; then the coil-image engine.
3. `segmentation`, `preprocess`, YOLO + CNN inference, `lane_tracker`, `flow_geometry`, `view_features`.
4. `decision`, `grading_config`, `engines`, `cashew_log`; tests with recorded replays.
5. UI theme and pages: Home, Vision ROI (ROI, line, calibration), then Pneumatic and Sorting Logic.
6. `colour_size`, size table, colour teach, `second_ejector`; mapping (`relay_mapping`) and mapping UI.
7. Timing: `fire_timing`, `belt_speed`, `belt_timing`, fire timing log, speed reference.
8. Captures (`detect_capture`, `undefined_capture`, `production_capture`), alarms, supervisor.
9. Teaching pages, dataset ops, training, reports, model select.
10. Ejector check, PLC diagnostics window, self-test, live autosave.

---

## 15. Open items (2026-12-09)

- Autosave and the "Autosaved" notice for Pneumatic, Sorting Logic, mapping and Vision pages.
- Second W320 ejector: A14 / A34 delays not checked on real cashews; the W320 split value belongs to the owner.
- `proposals/p9_grade_by_area.patch` still has the `area_mm2` CSV fault; p11 (ROI length offset) and the PLC-side pulse (PLAN 13.2) are not applied / built.
- Encoder clock: designed, not built. Steps (c3), (d), (f) of PLAN.md.
