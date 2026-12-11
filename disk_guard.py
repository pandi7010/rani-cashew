"""One shared "is there room to save pictures / big logs?" check (owner, 2026-12-11).

Image and big-log writers that are not essential for grading ask `has_room(folder)` first and skip the save when the disk has less than
MIN_FREE_GB free. Same limit as the alarm (alarms.MIN_FREE_GB) and the other capture modules (min_free_gb 20). The answer is cached for a few
seconds, never raises, and a disk that cannot be read counts as "room" (grading must never be disturbed by this check). Nothing is deleted.
detect_capture / undefined_capture / production_capture have their own copy of the same rule and are not changed."""
import shutil
import time

MIN_FREE_GB = 20.0
CHECK_EVERY_S = 5.0
_cache = {}


def free_gb(folder):
    try:
        return shutil.disk_usage(str(folder)).free / 1e9
    except OSError:
        return None


def has_room(folder, min_free_gb=MIN_FREE_GB, clock=time.monotonic):
    now = clock()
    hit = _cache.get(str(folder))
    if hit is None or now - hit[0] >= CHECK_EVERY_S:
        hit = _cache[str(folder)] = (now, free_gb(folder))
    return hit[1] is None or hit[1] >= float(min_free_gb)
