"""Prepare the "distance" fire timing (belt_timing.py) and show what changes. Nothing is written without --apply.

    python3 tools/migrate_timing.py                 # table only: old delay against new delay, per ejector
    python3 tools/migrate_timing.py --apply         # write the timing block into pneumatic_config.json (CLOSE THE PROGRAM first:
                                                    # closing it saves its own settings again and would overwrite this)
    options: --late-ms N  --measured-1 PX_MS --measured-2 PX_MS  --valve-response MS  --config FILE

What it does (owner, 2026-12-08):
  * offset_mm = 0 for every ejector (pure geometry from the vernier distances), valve_response_ms = 0
  * reference speed per ROI = the speed that the hand-tuned delay of the farthest ejector (A20 / A40) implies:
        distance / (delay + pulse / 2 + late)
  * late = median capture-to-fire-call time: the newest logs/fire_timing_*.csv (needs 100 fires, column late_ms), else the old
    cashew log (decision logged minus line crossing, same quantity, a few ms more); --late-ms overrides
  * measured reference = rolling median of the last 50 decided cashews per ROI: newest logs/belt_speed_runs.csv lines with n >= 50,
    else the newest logs/cashews_*.csv with enough fires
  * timing.mode is NOT changed: the Pneumatic page switches it. delays_ms and distances_mm stay as they are (the backup).
"""
import argparse
import csv
import datetime
import io
import json
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app_paths
import belt_timing


def read_csv(path):
    text = Path(path).read_text(encoding="utf-8", errors="replace").replace("\x00", "")
    return list(csv.DictReader(io.StringIO(text)))


def percentiles(values):
    values = sorted(values)
    n = len(values)
    return {"n": n, "p10": values[int(0.1 * n)], "median": statistics.median(values), "p90": values[min(n - 1, int(0.9 * n))]}


def late_from_fire_timing(logs):
    values = []
    for path in sorted(logs.glob("fire_timing_*.csv")):
        if "_old_" in path.name:
            continue
        for row in read_csv(path):
            try:
                if row["result"] == "SENT" and row.get("late_from") == "cross":
                    values.append(float(row["late_ms"]))
            except (KeyError, ValueError):
                pass
    return (percentiles(values), "fire_timing csv") if len(values) >= 100 else (None, "")


def late_from_old_logs(logs):
    """Decision logged (frames log time) minus the line crossing (cashews csv t_cross_ms) of the newest day with data."""
    for path in sorted(logs.glob("frames_*.jsonl"), reverse=True):
        day = path.stem.split("_")[1]
        csv_path = logs / f"cashews_{day}.csv"
        if not csv_path.exists():
            continue
        rows = {r["id"]: r for r in read_csv(csv_path)}
        values = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
                r = rows.get(d["id"])
                if r and r["fire"] == "SCHEDULED" and r["t_cross_ms"]:
                    values.append(datetime.datetime.fromisoformat(d["time"]).timestamp() * 1000.0 - float(r["t_cross_ms"]))
            except (ValueError, KeyError):
                continue
        if len(values) >= 100:
            return percentiles(values), f"old cashew log {day}"
    return None, ""


def measured_from_runs(logs):
    out = {}
    path = logs / "belt_speed_runs.csv"
    if path.exists():
        for row in read_csv(path):
            try:
                if int(row["n"]) >= 50:
                    out[int(row["roi"])] = (float(row["speed_px_ms"]), f"belt_speed_runs.csv {row['date']} {row['time']} ({row['when']}, n={row['n']})")
            except (KeyError, ValueError):
                pass
    return out


def measured_from_cashews(logs, roi):
    for path in sorted(logs.glob("cashews_2*.csv"), reverse=True):
        if "_old_" in path.name:
            continue
        values = []
        for row in read_csv(path):
            try:
                if int(row["roi"]) == roi and row["fire"] == "SCHEDULED" and row["speed_px_ms"] and int(row["frames"]) >= 8:
                    values.append(float(row["speed_px_ms"]))
            except (KeyError, ValueError):
                pass
        if len(values) >= 50:
            return statistics.median(values[-50:]), f"{path.name}, last 50 fires of ROI {roi}"
    return None, ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(app_paths.CFG_PATH))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--force", action="store_true", help="overwrite an existing timing block (offsets, valve response, reference)")
    ap.add_argument("--late-ms", type=float)
    ap.add_argument("--measured-1", type=float)
    ap.add_argument("--measured-2", type=float)
    ap.add_argument("--valve-response", type=float, default=0.0)
    args = ap.parse_args()
    logs = app_paths.LOGS_DIR
    cfg = json.load(open(args.config))
    pulse = float(cfg["common_pulse_ms"])
    spacing = {int(k): float(v) for k, v in cfg["distances_mm"].items()}
    old = {int(k): float(v) for k, v in cfg["delays_ms"].items()}

    late_stats, late_src = (None, "")
    if args.late_ms is None:
        late_stats, late_src = late_from_fire_timing(logs)
        if late_stats is None:
            late_stats, late_src = late_from_old_logs(logs)
        if late_stats is None:
            sys.exit("No late_ms measurement found (needs 100 fires in logs/fire_timing_*.csv): give --late-ms.")
        late = late_stats["median"]
        print(f"late_ms = {late:.1f}   from {late_src}: n={late_stats['n']}  p10 {late_stats['p10']:.1f}  median {late_stats['median']:.1f}  p90 {late_stats['p90']:.1f}")
    else:
        late = args.late_ms
        print(f"late_ms = {late:.1f}   (given on the command line)")

    distances = belt_timing.line_distances(spacing)
    reference, measured = {}, measured_from_runs(logs)
    for roi, far in ((1, 20), (2, 40)):
        speed = belt_timing.implied_speed(distances[far], old[far], pulse, late)
        given = args.measured_1 if roi == 1 else args.measured_2
        px_ms, src = (given, "command line") if given else measured.get(roi) or measured_from_cashews(logs, roi)
        if not px_ms:
            sys.exit(f"No measured belt speed for ROI {roi}: give --measured-{roi} (px/ms) or run production with the new build.")
        reference[roi] = {"speed_mm_s": round(speed, 2), "measured_px_ms": round(px_ms, 4)}
        print(f"ROI {roi}: reference speed {speed:.1f} mm/s (implied by A{far:02d}: {distances[far]:.1f} mm, delay {old[far]:.0f} ms, pulse {pulse:.0f}, late {late:.1f}); "
              f"measured reference {px_ms:.4f} px/ms from {src}")

    rows = belt_timing.migration_rows(spacing, old, pulse, late, {r: v["speed_mm_s"] for r, v in reference.items()}, args.valve_response)
    print(f"\npulse {pulse:.0f} ms, valve_response {args.valve_response:.0f} ms, all offsets 0, belt at the reference speed (ratio 1)")
    print("new delay = distance / speed - pulse/2 - late - valve_response;   diff = new - old;   mm = diff x speed (+ = the air comes later)\n")
    print(" EJ   from line mm   old delay ms   new delay ms     diff ms     diff mm")
    for r in rows:
        print(f" A{r['relay']:02d}   {r['distance_mm']:11.1f}   {r['old_ms']:12.0f}   {r['new_ms']:12.0f}   {r['diff_ms']:+9.0f}   {r['diff_mm']:+9.1f}")
    for lo, hi in ((1, 20), (21, 40)):
        part = [r["diff_mm"] for r in rows if lo <= r["relay"] <= hi]
        print(f"ROI {1 if lo == 1 else 2}: difference {min(part):+.0f} .. {max(part):+.0f} mm, largest change {max(part, key=abs):+.0f} mm")

    if not args.apply:
        print("\nNothing written (add --apply with the program closed).")
        return
    if cfg.get("timing") and not args.force:
        sys.exit("\nThe config already has a timing block: use --force to replace it (offsets and valve response go back to 0).")
    backup = Path(args.config).with_name(Path(args.config).stem + ".before_timing.json")
    shutil.copy2(args.config, backup)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    cfg["timing"] = {"mode": cfg.get("timing", {}).get("mode", belt_timing.MODE_DELAYS) if args.force else belt_timing.MODE_DELAYS,
                     "valve_response_ms": args.valve_response, "offset_mm": {str(i): 0.0 for i in range(1, 41)},
                     "reference": {str(r): {**v, "saved": stamp, "samples": 50} for r, v in reference.items()}}
    tmp = args.config + ".tmp"
    json.dump(cfg, open(tmp, "w"), indent=2)
    Path(tmp).replace(args.config)
    print(f"\nWritten: {args.config}  (copy of the old file: {backup.name}). timing.mode is '{cfg['timing']['mode']}': switch it on the Pneumatic page.")


if __name__ == "__main__":
    main()
