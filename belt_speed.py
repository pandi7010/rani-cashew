"""Measured belt speed per lane, for logging (measurement only; nothing here changes when a valve fires).

One sample = the speed of one decided cashew over its whole track (px/ms along the flow, lane_tracker.track_speed).
The rolling median of the last SAMPLES samples of a lane is the number that is logged in every fire_timing row and in
logs/belt_speed_runs.csv (one line per lane 5 minutes after every START, and one when the run is stopped).
"""
import csv
import logging
import os
import statistics
import threading
import time
from collections import deque
from pathlib import Path

log = logging.getLogger("belt_speed")

SAMPLES = 50                # rolling window per lane (about 100 s at 30 cashews per minute per lane)
RUN_LINE_AFTER_S = 300.0    # the "startup + 5 min" line of belt_speed_runs.csv
MIN_RUN_S = 60.0            # a run shorter than this writes no line when it is stopped
RUNS_FIELDS = ["date", "time", "when", "run_s", "roi", "vfd_note", "speed_px_ms", "speed_mm_s", "px_per_mm", "n", "p10_mm_s", "p90_mm_s"]


class BeltSpeedMeter:
    def __init__(self, samples=SAMPLES):
        self._samples = {1: deque(maxlen=samples), 2: deque(maxlen=samples)}
        self._all = {1: [], 2: []}              # every sample since clear(): the run statistics (p10 / p90 of the whole run)
        self._lock = threading.Lock()           # the processing thread adds, the Pneumatic page and the fire path read

    def clear(self):
        with self._lock:
            for roi in self._samples:
                self._samples[roi].clear()
                self._all[roi] = []

    def add(self, roi, px_ms):
        if roi in self._samples and px_ms is not None and px_ms > 0:
            with self._lock:
                self._samples[roi].append(float(px_ms))
                self._all[roi].append(float(px_ms))

    def rolling(self, roi):
        """(median px/ms of the last SAMPLES, how many samples are in the window); (None, 0) when empty."""
        with self._lock:
            window = list(self._samples.get(roi) or [])
        return (statistics.median(window), len(window)) if window else (None, 0)

    def run_stats(self, roi):
        """(median, p10, p90, n) in px/ms over the whole run, or None."""
        with self._lock:
            values = sorted(self._all.get(roi) or [])
        if not values:
            return None
        n = len(values)
        return statistics.median(values), values[int(0.1 * n)], values[min(n - 1, int(0.9 * n))], n


def read_vfd_note(folder):
    """The owner's free-text note about the drive (e.g. "VFD 42.0 Hz") from logs/vfd_note.txt, '' when there is none."""
    try:
        with open(Path(folder) / "vfd_note.txt", encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return ""


def write_run_lines(folder, when, run_s, meter, px_per_mm_of_roi, now=None):
    """Append one line per lane that has samples to logs/belt_speed_runs.csv (never raises)."""
    try:
        now = now or time.time()
        path = Path(folder) / "belt_speed_runs.csv"
        new = not path.exists()
        note = read_vfd_note(folder)
        rows = []
        for roi in (1, 2):
            stats = meter.run_stats(roi)
            if stats is None:
                continue
            med, p10, p90, n = stats
            ppm = float(px_per_mm_of_roi(roi))
            rows.append({"date": time.strftime("%Y-%m-%d", time.localtime(now)), "time": time.strftime("%H:%M:%S", time.localtime(now)),
                         "when": when, "run_s": f"{run_s:.0f}", "roi": roi, "vfd_note": note, "speed_px_ms": f"{med:.3f}",
                         "speed_mm_s": f"{med / ppm * 1000.0:.1f}", "px_per_mm": f"{ppm:.3f}", "n": n,
                         "p10_mm_s": f"{p10 / ppm * 1000.0:.1f}", "p90_mm_s": f"{p90 / ppm * 1000.0:.1f}"})
        if not rows:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if not new:
            with open(path, "r", encoding="utf-8") as f:
                if f.readline().strip() != ",".join(RUNS_FIELDS):      # columns of an older version: keep that file
                    os.replace(path, path.with_name(f"belt_speed_runs_old_{time.strftime('%Y%m%d_%H%M%S')}.csv"))
                    new = True
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=RUNS_FIELDS)
            if new:
                writer.writeheader()
            writer.writerows(rows)
    except Exception:
        log.exception("Could not write belt_speed_runs.csv")
