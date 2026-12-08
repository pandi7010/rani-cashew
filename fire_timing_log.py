"""Measurement log of every graded fire: logs/fire_timing_YYYYMMDD.csv (one row per fire, kept).

Only measures; nothing here changes when a valve fires. All `*_ms` times below are time.monotonic() * 1000 on the
PC, so they can be subtracted from each other (the camera frame time, which is on the time.time() clock, is converted
once at the decision). Written by its own thread: the grading loop and the pulse engine never wait for the disk.

Columns
  time            wall clock when the row was written (pulse finished)
  id, roi, relay, label, result   cashew, lane, ejector, class / grade, SENT / CANCELLED / PLC_OFFLINE ...
  t_frame_ms      when the camera frame of the decision arrived at the PC
  t_cross_ms      when the cashew centroid crossed the Decision line (interpolated; empty = first seen after the line)
  t_decide_ms     when the decision asked for the fire (just before RelayOutput.fire)
  age_ms          t_decide - t_frame   camera + AI latency
  overshoot_ms    t_frame - t_cross    how long after the crossing the decision frame came
  late_ms         t_decide - t_cross   (or t_decide - t_frame when t_cross is empty, see late_from)  = what fix A would remove
  late_from       cross | frame
  comp_ms         what the program already takes off the delay today (only for cashews first seen after the line)
  delay_set_ms    delay of the ejector on the Pneumatic page
  delay_used_ms   delay handed to RelayOutput (delay_set - comp)
  pulse_set_ms    pulse length asked for
  due_ms          when the valve should open = t_decide + delay_used
  on_start_ms     when the PLC write ON started;  start_error_ms = on_start - due
  on_write_ms     how long the ON write took (Modbus round trip)
  off_start_ms    when the PLC write OFF started;  off_write_ms = how long it took
  on_actual_ms    off_start - on_start: how long the coil was ON
  refresh_max_ms  slowest "write ON again" while the pulse lasted
  merged          1 = another pulse of the same ejector was still ON (one longer pulse)
  pending         pulses waiting in the queue when this one was asked for
  progress_px     how far past the line the centroid was at the decision;  belt_px_ms = belt speed used by the program
  timing_mode     distance | delays_ms (old hand-tuned delay)  | "delays_ms (distance mode failed)"
  speed_used_mm_s, ratio, raw_ratio, speed_source   belt speed used for this fire (belt_timing.py); raw_ratio = before the +-10 % limit;
                  speed_source = measured | reference (n=..) | CLAMPED;  clamp_event = 1 when the limit was applied
  distance_mm, offset_mm, valve_response_ms, late_used_ms   the numbers of the formula; late_used_ms = late_ms (+ comp for a cashew first seen after the line)
  engine          image | legacy (relay_image_output.py / relay_output.py)
  image engine only: image_on_ms = the ON bit entered the coil image;  on_start_ms = the FC15 that carried it started (start_error_ms = on_start - due);
                  reply_on_ms = its reply came back;  on_write_ms = the FC15 round trip;  image_off_ms / off_start_ms / reply_off_ms / off_write_ms the same for OFF;
                  engine_late_ms = image_on - due (the pulse engine);  sender_wait_ms = on_start - image_on (waiting for the sender);
                  writes_per_s = FC15 frames sent in the second before the ON frame;  reconnects, dropped_total = counters at that moment;
                  result DROPPED = the PLC link was lost, the pulse had expired and was not fired late
  computed_delay_ms   the formula before it is limited at 0 (negative = the fire was already late);  delay_used_ms = what was handed over
  speed_med_px_ms rolling median of the last 50 measured cashews of this lane (belt_speed.py), speed_med_mm_s the same in mm/s,
                  speed_n how many samples are in it (fewer than 20 = not settled), px_per_mm = calibration used for the mm/s value
"""
import csv
import logging
import queue
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("fire_timing")

CSV_FIELDS = ["time", "id", "roi", "relay", "label", "result", "t_frame_ms", "t_cross_ms", "t_decide_ms", "age_ms",
              "overshoot_ms", "late_ms", "late_from", "comp_ms", "delay_set_ms", "delay_used_ms", "pulse_set_ms",
              "due_ms", "on_start_ms", "start_error_ms", "on_write_ms", "off_start_ms", "off_write_ms", "on_actual_ms",
              "refresh_max_ms", "merged", "pending", "progress_px", "belt_px_ms", "speed_med_px_ms", "speed_med_mm_s", "speed_n", "px_per_mm",
              "timing_mode", "speed_used_mm_s", "ratio", "raw_ratio", "speed_source", "clamp_event", "distance_mm", "offset_mm",
              "valve_response_ms", "late_used_ms", "computed_delay_ms",
              "engine", "image_on_ms", "reply_on_ms", "image_off_ms", "reply_off_ms", "engine_late_ms", "sender_wait_ms", "writes_per_s",
              "reconnects", "dropped_total", "error"]


def decision_times(frame_wall_ms, cross_wall_ms, wall_now_s=None, mono_now_s=None):
    """Convert the frame time and the crossing time (time.time() clock, ms) to the monotonic clock and give the
    decision-side numbers. Returns a dict with t_frame_ms, t_cross_ms ('' when unknown), t_decide_ms, age_ms,
    overshoot_ms, late_ms, late_from."""
    wall_now = time.time() if wall_now_s is None else wall_now_s
    mono_now = time.monotonic() if mono_now_s is None else mono_now_s
    offset = mono_now * 1000.0 - wall_now * 1000.0          # monotonic = wall + offset
    t_decide = mono_now * 1000.0
    t_frame = frame_wall_ms + offset
    t_cross = cross_wall_ms + offset if cross_wall_ms is not None else None
    base = t_cross if t_cross is not None else t_frame
    return {"t_frame_ms": t_frame, "t_cross_ms": "" if t_cross is None else t_cross, "t_decide_ms": t_decide,
            "age_ms": t_decide - t_frame, "overshoot_ms": "" if t_cross is None else t_frame - t_cross,
            "late_ms": t_decide - base, "late_from": "cross" if t_cross is not None else "frame"}


class FireTimingLog:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._queue = queue.Queue(maxsize=2000)
        self._stop = threading.Event()
        self._thread = None
        self.dropped = 0

    def start(self):
        if self._thread is None:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._thread = threading.Thread(target=self._run, daemon=True, name="FireTimingLog")
            self._thread.start()
        return self

    def stop(self, timeout=2.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def write(self, row: dict):
        """Queue one fire (never blocks, never raises). `row` uses CSV_FIELDS; missing ones stay empty."""
        try:
            self._queue.put_nowait((datetime.now(), dict(row)))
        except queue.Full:
            self.dropped += 1

    def flush(self, timeout=2.0):
        end = time.time() + timeout
        while not self._queue.empty() and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.05)

    def _run(self):
        while not (self._stop.is_set() and self._queue.empty()):
            try:
                when, row = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._write_csv(self.folder / f"fire_timing_{when.strftime('%Y%m%d')}.csv", when, row)
            except Exception:
                log.exception("Could not write the fire timing log")

    @staticmethod
    def _write_csv(path, when, row):
        new = not path.exists()
        if not new:     # columns changed since this day's file was started: keep the old file, start a new one
            with open(path, "r", encoding="utf-8") as f:
                header = f.readline().strip()
            if header != ",".join(CSV_FIELDS):
                path.rename(path.with_name(f"{path.stem}_old_{when.strftime('%H%M%S')}.csv"))
                new = True
        out = {k: row.get(k, "") for k in CSV_FIELDS}
        out["time"] = when.strftime("%H:%M:%S.%f")[:-3]
        for key, value in out.items():
            if isinstance(value, float):
                out[key] = f"{value:.3f}" if key.endswith("_px_ms") or key == "px_per_mm" else f"{value:.1f}"
            elif value is None:
                out[key] = ""
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if new:
                writer.writeheader()
            writer.writerow(out)
