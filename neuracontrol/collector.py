"""Counts and time of one reporting interval. Pure logic: no network, no tkinter, no grading code.

Rows come from `CashewLog` (its writer thread calls `on_row`), time comes from `tick()` (called about once a second by the worker).
Categories (owner, 2026-12-12): good = GOOD (PASS cashews are GOOD in the row); rejected = REJECTION, DOUBLE KERNEL and every defect
class; undefined = UNDEFINED and LOST. MERGED / NOISE / BACKGROUND are not cashews. total = good + undefined + rejected, always.
Grade names are taken from the rows, never written here: `grade` of a GOOD cashew (size grade), and the `result` itself for
everything else (REJECTION, DOUBLE KERNEL, OIL, UNDEFINED, LOST ...), so the app can show the defect and reject split too.
Each category's names add up to its count, as the server checks. Weight is never measured: it is always None.
Counts are per interval, so RESET COUNTERS in the program changes nothing here.
"""
import threading
import time
import uuid

GOOD, UNDEFINED, REJECTED = "good", "undefined", "rejected"
IGNORED = {"MERGED", "NOISE", "BACKGROUND"}
UNDEFINED_RESULTS = {"UNDEFINED", "LOST"}
NO_GRADE = "NO_GRADE"
RUNNING, IDLE, STOPPED, ERROR = "running", "idle", "stopped", "error"


def category_of(result):
    """good / undefined / rejected, or None when the row is not a cashew."""
    result = str(result or "").strip()
    if not result or result.upper() in IGNORED or result.upper().startswith("IGNORED"):
        return None
    if result.upper() == "GOOD":
        return GOOD
    if result.upper() in UNDEFINED_RESULTS:
        return UNDEFINED
    return REJECTED


def new_event_id():
    return "evt-" + uuid.uuid4().hex


class Collector:
    def __init__(self, idle_after_s=30, clock=time.monotonic, wall=time.time):
        self.idle_after_s = idle_after_s
        self._clock, self._wall = clock, wall
        self._lock = threading.Lock()
        self.last_cashew = None             # monotonic time of the newest cashew row
        self.fps = None
        self.status = STOPPED
        self._last_tick = None
        self._open()

    # ------------------------------------------------------------------ interval
    def _open(self, now=None):
        self.event_id = new_event_id()
        self.started_wall = self._wall()
        self.counts = {GOOD: 0, UNDEFINED: 0, REJECTED: 0}
        self.grades = {}                    # grade name -> count (GOOD cashews)
        self.grade_categories = {}
        self.seconds = {RUNNING: 0.0, IDLE: 0.0, ERROR: 0.0, STOPPED: 0.0}

    def on_row(self, when, row):
        """CashewLog writer thread: one finished cashew (or a non-cashew row)."""
        category = category_of(row.get("result"))
        if category is None:
            return
        with self._lock:
            self.counts[category] += 1
            self.last_cashew = self._clock()
            if category == GOOD:
                grade = str(row.get("grade") or "").strip() or NO_GRADE
            else:
                grade = str(row.get("result") or "").strip()[:60]
            self.grades[grade] = self.grades.get(grade, 0) + 1
            self.grade_categories[grade] = category

    def tick(self, phase_running, camera_ok, model_ok, fps=None):
        """About once a second: add the time since the last tick to the state the machine is in. Returns the state."""
        now = self._clock()
        with self._lock:
            if phase_running and not (camera_ok and model_ok):
                state = ERROR
            elif phase_running:
                recent = self.last_cashew is not None and now - self.last_cashew <= self.idle_after_s
                state = RUNNING if recent else IDLE
            else:
                state = STOPPED
            if self._last_tick is not None:
                self.seconds[self.status] += min(max(0.0, now - self._last_tick), 5.0)     # a long gap (suspend) is not counted
            self._last_tick, self.status = now, state
            if fps is not None:
                self.fps = float(fps)
            return state

    # ------------------------------------------------------------------ records
    def snapshot(self):
        """The open interval as a record (does not close it)."""
        with self._lock:
            c = self.counts
            return {"event_id": self.event_id, "started": self.started_wall, "counts": dict(c), "grades": dict(self.grades),
                    "grade_categories": dict(self.grade_categories), "seconds": dict(self.seconds), "fps": self.fps, "status": self.status}

    def close(self):
        """End the interval and start a new one. Returns the record (None when nothing happened and no time passed)."""
        with self._lock:
            record = {"event_id": self.event_id, "started": self.started_wall, "counts": dict(self.counts), "grades": dict(self.grades),
                      "grade_categories": dict(self.grade_categories), "seconds": dict(self.seconds), "fps": self.fps, "status": self.status}
            self._open()
        return record

    def restore(self, record):
        """After a restart: the interval that was open when the program ended becomes the open interval again."""
        with self._lock:
            self.event_id = record["event_id"]
            self.started_wall = record["started"]
            self.counts = {**{GOOD: 0, UNDEFINED: 0, REJECTED: 0}, **record["counts"]}
            self.grades = dict(record["grades"])
            self.grade_categories = dict(record.get("grade_categories", {}))
            self.seconds = {**{RUNNING: 0.0, IDLE: 0.0, ERROR: 0.0, STOPPED: 0.0}, **record["seconds"]}


def telemetry_payload(record, machine_id, interval_seconds=None, now_wall=None):
    """Body of POST /api/v1/telemetry for a closed interval. Weights are always null (no scale)."""
    c, s = record["counts"], record["seconds"]
    good, undefined, rejected = c[GOOD], c[UNDEFINED], c[REJECTED]
    seen = sum(s.values())
    return {
        "machine_id": machine_id, "event_id": record["event_id"],
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall or time.time())),
        "interval_seconds": int(round(interval_seconds if interval_seconds is not None else seen)),
        "running_seconds": int(round(s[RUNNING])), "idle_seconds": int(round(s[IDLE])), "downtime_seconds": int(round(s[ERROR])),
        "total_detected": good + undefined + rejected, "good_count": good, "undefined_count": undefined, "rejected_count": rejected,
        "grade_counts": dict(record["grades"]), "grade_categories": dict(record["grade_categories"]),
        "good_weight_kg": None, "undefined_weight_kg": None, "rejected_weight_kg": None, "total_weight_kg": None,
        "fps": record.get("fps"), "operating_status": record.get("status", STOPPED),
    }
