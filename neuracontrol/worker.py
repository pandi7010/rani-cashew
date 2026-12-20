"""Background thread of the cloud reporting. Reads the grader's state through `provider()` (read only), never writes to it.

Every second: collector.tick. Every `interval_s`: close the interval, queue it, try to send the backlog (oldest first).
Every `heartbeat_s`: heartbeat. Every 5 s: save the open interval. A failure only changes `status()`; grading never waits for this thread.
Retry: 5 s doubling to 5 min. 401 / 403 keep all records (wrong key); 400 sets the record aside; 2xx and 409 = delivered.
provider() -> dict(running: bool, camera_ok: bool, model_ok: bool, fps: float|None, software_version: str, ai_model_version: str)
"""
import logging
import threading
import time

from . import collector as col
from .sysinfo import SysInfo

log = logging.getLogger("neuracontrol")
SAVE_OPEN_S = 5.0
BACKOFF_START_S, BACKOFF_MAX_S = 5.0, 300.0
OFF, GREEN, YELLOW, RED = "off", "green", "yellow", "red"


class Worker:
    def __init__(self, settings, collector, queue, client, provider, clock=time.monotonic, wall=time.time, start_thread=True):
        self.settings, self.collector, self.queue, self.client, self.provider = settings, collector, queue, client, provider
        self._clock, self._wall = clock, wall
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.last_upload = self.last_heartbeat = None       # wall time of the last success
        self.last_ok = None                                  # monotonic time of the newest success of either kind
        self.error = ""
        self.key_rejected = False
        self._backoff, self._retry_at = BACKOFF_START_S, 0.0
        now = self._clock()
        self._next_interval = now + settings.interval_s
        self._next_heartbeat = now
        self._next_save = now + SAVE_OPEN_S
        self._thread = None
        self.sysinfo = SysInfo()
        self.sysinfo.snapshot()                              # first CPU reading: the first heartbeat then has a real CPU %
        saved = queue.load_open()
        if saved:                                            # an interval that was open when the program ended: keep its counts
            collector.restore(saved)
            self.collector.event_id = saved["event_id"]
        if start_thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="NeuraControl")
            self._thread.start()

    # ------------------------------------------------------------------ status for the UI
    def status(self):
        with self._lock:
            now = self._clock()
            pending = self.queue.count_pending()
            if self._stop.is_set():
                state = OFF
            elif self.key_rejected or (self.error and (self.last_ok is None or now - self.last_ok > 3 * self.settings.heartbeat_s)):
                state = RED
            elif self.last_ok is None or now - self.last_ok > 3 * self.settings.heartbeat_s:
                state = YELLOW
            elif pending > 1:
                state = YELLOW
            else:
                state = GREEN
            return {"state": state, "last_upload": self.last_upload, "last_heartbeat": self.last_heartbeat, "pending": pending,
                    "rejected": self.queue.count_rejected(), "error": self.error}

    def stop(self):
        self._stop.set()
        try:
            self.queue.save_open(self.collector.snapshot())       # at exit the open interval is kept for the next start
        except Exception:
            log.exception("Could not save the open interval")

    # ------------------------------------------------------------------ one round (a test calls step() itself)
    def step(self):
        now = self._clock()
        state = self.provider()
        self.collector.tick(state["running"], state["camera_ok"], state["model_ok"], state.get("fps"))
        if now >= self._next_save:
            self._next_save = now + SAVE_OPEN_S
            self.queue.save_open(self.collector.snapshot())
        if now >= self._next_interval:
            self._next_interval = now + self.settings.interval_s
            record = self.collector.close()
            self.queue.add(record)
            self.queue.clear_open()
        if now >= self._next_heartbeat:
            self._next_heartbeat = now + self.settings.heartbeat_s
            self._heartbeat(state)
        if now >= self._retry_at:
            self._send_backlog()

    def _heartbeat(self, state):
        payload = {"machine_id": self.settings.machine_id, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._wall())),
                   "operating_status": self.collector.status, "software_version": state.get("software_version", ""),
                   "ai_model_version": state.get("ai_model_version", ""), "fps": state.get("fps")}
        if isinstance(state.get("metadata"), dict):
            payload["metadata"] = state["metadata"]           # remote_control / remote_start_enabled / phase for the app
        try:
            payload.update(self.sysinfo.snapshot())          # CPU %, memory %, temperature, PC uptime (None when unknown)
        except Exception:
            pass
        status, text = self.client.heartbeat(payload)
        self._note(status, text, heartbeat=True)

    def _send_backlog(self):
        for event_id, record in self.queue.pending(limit=10):
            payload = col.telemetry_payload(record, self.settings.machine_id, now_wall=record.get("started"))
            payload["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._wall()))
            self.queue.attempted(event_id)
            status, text = self.client.telemetry(payload)
            if status is not None and (200 <= status < 300 or status == 409):
                self.queue.mark_done(event_id)
                self._note(status, text)
            elif status == 400 or status == 422:
                self.queue.mark_rejected(event_id, text)
                log.warning("[NEURACONTROL] record %s refused by the server (%s): set aside", event_id, status)
                self._note(status, text)
            else:
                self._note(status, text)
                self._retry_at = self._clock() + self._backoff
                self._backoff = min(self._backoff * 2, BACKOFF_MAX_S)
                return                                   # keep the order: nothing newer is sent before the older one
        self._backoff = BACKOFF_START_S

    def _note(self, status, text, heartbeat=False):
        with self._lock:
            if status is not None and 200 <= status < 300 or status == 409:
                self.error, self.key_rejected, self.last_ok = "", False, self._clock()
                if heartbeat:
                    self.last_heartbeat = self._wall()
                else:
                    self.last_upload = self._wall()
            elif status in (401, 403):
                self.key_rejected, self.error = True, f"server refused the key or machine ({status})"
            elif status is None:
                self.error = "no connection: " + str(text)[:100]
            else:
                self.error = f"server answered {status}"

    def _run(self):
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("NeuraControl worker round failed")
            self._stop.wait(1.0)
