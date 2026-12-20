"""Disk space and the number of cashew pictures on the machine PC, per grade, for the TCM Vision app.

Counted (files ending .jpg / .jpeg / .png, nothing is opened, moved or deleted):
- detects/<grade or class>/<date>/...      one picture of every fired cashew, by what it was sorted as (detect_capture.py)
- programs/<name>/dataset/<class>/...      the training dataset, by class
- programs/<name>/testset/<class>/...      the test set, by class
- programs/<name>/inbox/...                production capture waiting for review (total only: it is not sorted by class)
- captures/<kind>/...                      undefined / double captures (by kind)

A full count walks every folder, so it runs in its own thread every SCAN_EVERY_S and never in the grading or UI thread.
Disk space (cheap) is read for every heartbeat.
"""
import os
import shutil
import time

IMAGE_TYPES = (".jpg", ".jpeg", ".png")
SCAN_EVERY_S = 600
MAX_CLASSES = 80


def disk(folder, min_free_gb=20.0):
    """{"total_gb", "free_gb", "used_pct", "min_free_gb"} of the disk holding `folder`, or {} when it cannot be read."""
    try:
        u = shutil.disk_usage(str(folder))
    except OSError:
        return {}
    return {"total_gb": round(u.total / 1e9, 1), "free_gb": round(u.free / 1e9, 1),
            "used_pct": round(100.0 * (u.total - u.free) / u.total, 1) if u.total else None, "min_free_gb": float(min_free_gb)}


def count_images(folder):
    """Image files below `folder` (any depth). Unreadable folders count as 0."""
    n, stack = 0, [str(folder)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.name.lower().endswith(IMAGE_TYPES):
                            n += 1
                    except OSError:
                        pass
        except OSError:
            pass
    return n


def per_class(folder):
    """{subfolder name: image count} for the subfolders of `folder` (largest first, at most MAX_CLASSES; the rest as OTHER)."""
    out = {}
    try:
        with os.scandir(str(folder)) as it:
            subs = [e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return {}
    for e in subs:
        n = count_images(e.path)
        if n:
            out[e.name[:60]] = n
    ranked = sorted(out.items(), key=lambda kv: -kv[1])
    if len(ranked) > MAX_CLASSES:
        rest = sum(n for _, n in ranked[MAX_CLASSES:])
        ranked = ranked[:MAX_CLASSES] + [("OTHER", rest)]
    return dict(ranked)


def scan(base_dir, program_dir, min_free_gb=20.0, clock=time.monotonic):
    """One full count. Never raises."""
    t0 = clock()
    detects = per_class(os.path.join(str(base_dir), "detects"))
    dataset = per_class(os.path.join(str(program_dir), "dataset"))
    testset = per_class(os.path.join(str(program_dir), "testset"))
    captures = per_class(os.path.join(str(base_dir), "captures"))
    inbox = count_images(os.path.join(str(program_dir), "inbox"))
    return {
        "disk": disk(base_dir, min_free_gb),
        "images": {"detects": detects, "dataset": dataset, "testset": testset, "captures": captures, "inbox": inbox},
        "totals": {"detects": sum(detects.values()), "dataset": sum(dataset.values()), "testset": sum(testset.values()),
                   "captures": sum(captures.values()), "inbox": inbox},
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "scan_seconds": round(clock() - t0, 2),
    }
