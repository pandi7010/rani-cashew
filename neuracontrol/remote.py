"""Start / Stop from the TCM Vision app (Supabase 007_remote_start_stop.sql). Only when reporting goes straight to Supabase.

A thread asks Supabase every POLL_S seconds for a waiting command (`nc_machine_poll_commands`), hands it to `executor`
(the grader's UI side decides and acts) and reports the result (`nc_machine_ack_command`). Nothing here touches the PLC,
shared_state or the settings; the grader's own START / STOP handler does the work, exactly as if the button had been pressed.

Safety (owner, 2026-12-20, "Start with safety lock"):
- STOP is always carried out.
- START only when REMOTE START is switched on at this PC (admin password), the program is STOPPED and ready, and after a
  10 s countdown on the screen that anyone at the machine can CANCEL. Supabase checks the same switch before it queues a Start.
- A command older than 60 s is never carried out (Supabase expires it; we check the age too).
"""
import logging
import threading
import time
from datetime import datetime, timezone

log = logging.getLogger("neuracontrol")
POLL_S = 3.0
MAX_AGE_S = 60.0
COUNTDOWN_S = 10
START, STOP = "start", "stop"
DONE, REFUSED, CANCELLED = "done", "refused", "cancelled"


def start_problem(phase, remote_start_allowed, ejector_busy=False, training=False, roi_ready=True):
    """Why a remote START must not run now, or "" when it may (the countdown still comes first)."""
    if not remote_start_allowed:
        return "REMOTE START is switched off at the machine."
    if phase == "RUNNING":
        return ""
    if phase != "READY":
        return f"The program is not ready (state {phase})."
    if ejector_busy:
        return "The ejector check is running at the machine."
    if training:
        return "A training is running at the machine."
    if not roi_ready:
        return "Vision Setup is incomplete (ROI or decision line missing)."
    return ""


def command_age_s(created_at, now=None):
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return ((now or datetime.now(timezone.utc)) - created).total_seconds()
    except (TypeError, ValueError):
        return 0.0


class RemoteControl:
    """executor(command: dict, finish(status, message)) is called in this thread and must return quickly (schedule UI work)."""

    def __init__(self, client, executor, poll_s=POLL_S, start_thread=True):
        self.client, self.executor, self.poll_s = client, executor, poll_s
        self._stop = threading.Event()
        self.last_error = ""
        self.last_command = None             # (command, status, message, wall time) for the card
        self._busy = threading.Lock()
        self._thread = None
        if start_thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="NeuraControlRemote")
            self._thread.start()

    def stop(self):
        self._stop.set()

    def poll_once(self):
        status, text, commands = self.client.poll_commands()
        if status != 200:
            self.last_error = "" if status is None and not text else f"command check: {status or text}"
            return 0
        self.last_error = ""
        for cmd in commands:
            self._handle(cmd)
        return len(commands)

    def _handle(self, cmd):
        cid, kind = cmd.get("id"), str(cmd.get("command") or "").lower()
        if kind not in (START, STOP):
            return self._finish(cid, kind, REFUSED, "Unknown command.")
        if command_age_s(cmd.get("created_at")) > MAX_AGE_S:
            return self._finish(cid, kind, REFUSED, "Too old (more than 60 s); not carried out.")
        log.warning("[NEURACONTROL] remote %s from %s", kind.upper(), cmd.get("requested_by", "?"))
        done = threading.Event()

        def finish(status, message=""):
            if not done.is_set():
                done.set()
                threading.Thread(target=self._finish, args=(cid, kind, status, message), daemon=True).start()
        try:
            self.executor(cmd, finish)
        except Exception as exc:                              # never leave the app waiting
            log.exception("Remote command failed")
            finish(REFUSED, f"Machine error: {type(exc).__name__}")

    def _finish(self, cid, kind, status, message):
        self.last_command = (kind, status, message, time.time())
        log.warning("[NEURACONTROL] remote %s -> %s %s", kind.upper(), status, message)
        for _ in range(3):
            code, _text = self.client.ack_command(cid, status, message)
            if code is not None and code < 500:
                return
            time.sleep(1.0)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception:
                log.exception("Remote command check failed")
            self._stop.wait(self.poll_s)
