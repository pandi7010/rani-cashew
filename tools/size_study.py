"""Which measurement separates the size grades? Reads the logs of weighed reference samples; changes nothing.

    python3 tools/size_study.py --date 20261209 --window W450=10:00:00-10:04:00 --window W320=10:06:00-10:10:00 \
                                --grams W450=1.07 --grams W320=1.46

One window per grade, only that grade on the belt in it. --grams (optional) = mean weight of ONE kernel of that sample
(sample weight / pieces). Size comes only from frames with the whole cashew clear of the lane sides.
The per-frame log is deleted after 7 days: run this within a week of the samples.
"""
import argparse
import csv
import glob
import json
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["BUDDS", "W450", "W320", "W240", "W210", "W180"]
FEATURES = {"length": ["L"], "width": ["W"], "area": ["A"], "length+width": ["L", "W"], "area+length": ["A", "L"],
            "area+width": ["A", "W"], "all three": ["L", "W", "A"]}
UNITS = {"L": "mm", "W": "mm", "A": "mm2"}
NOT_A_CASHEW = ("NOISE", "MERGED", "BACKGROUND", "LOST", "DOUBLE KERNEL")


def load(date, windows, config):
    """{grade: [{"L", "W", "A", "roi"}]} of the cashews inside each window."""
    size = config["size_config"]
    ppm = {1: size["px_per_mm"], 2: size.get("px_per_mm_2") or size["px_per_mm"]}
    along_x = config.get("flow_direction", "right_to_left") in ("right_to_left", "left_to_right")
    rows = {}
    for path in glob.glob(str(ROOT / "logs" / f"cashews_{date}*.csv")):
        for r in csv.DictReader(open(path)):
            grade = next((g for g, (a, b) in windows.items() if a <= r["time"][:8] <= b), None)
            if grade and r["result"] not in NOT_A_CASHEW:
                rows[(r["time"], r["id"])] = (grade, int(r["roi"]))
    out = {g: [] for g in windows}
    with open(ROOT / "logs" / f"frames_{date}.jsonl") as f:
        for line in f:
            t = json.loads(line)
            found = rows.get((t["time"][11:23], t["id"]))
            if not found:
                continue
            grade, roi = found
            box = config[f"roi{roi}"]
            low, high = (1, 3) if along_x else (0, 2)
            full = [x["feat"] for x in t["frames"] if x.get("feat") and not x.get("edge_cut") and not x.get("partial")
                    and x["box"][low] > box[low] + 6 and x["box"][high] < box[high] - 6]
            if not full:
                continue
            p = ppm[roi]
            med = lambda key: statistics.median(v[key] for v in full)
            out[grade].append({"L": med("length_px") / p, "W": med("width_px") / p, "A": med("area_px") / p ** 2, "roi": roi})
    return out


def error(small, big, keys):
    """Share of cashews put in the wrong one of two grades (mean of both grades), judged on cashews that were not used
    to set the limit (two halves, each tested with the limit of the other). Several features: linear discriminant."""
    def fit(a, b):
        ma, mb = a.mean(0), b.mean(0)
        cov = np.atleast_2d(((a - ma).T @ (a - ma) + (b - mb).T @ (b - mb)) / (len(a) + len(b) - 2))
        w = np.linalg.solve(cov + 1e-9 * np.eye(len(ma)), mb - ma)
        values = np.concatenate([a @ w, b @ w])
        cuts = np.quantile(values, np.linspace(0, 1, 401))
        wrong = [(np.mean(a @ w >= c) + np.mean(b @ w < c)) / 2 for c in cuts]
        return w, cuts[int(np.argmin(wrong))]
    a, b = (np.array([[d[k] for k in keys] for d in group], float) for group in (small, big))
    wrong = []
    for half in (0, 1):
        w, cut = fit(a[half::2], b[half::2])
        wrong.append((np.mean(a[1 - half::2] @ w >= cut) + np.mean(b[1 - half::2] @ w < cut)) / 2)
    w, cut = fit(a, b)
    return 100.0 * float(np.mean(wrong)), w, float(cut)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", required=True, help="YYYYMMDD")
    parser.add_argument("--window", action="append", required=True, metavar="GRADE=HH:MM:SS-HH:MM:SS")
    parser.add_argument("--grams", action="append", default=[], metavar="GRADE=g", help="mean weight of one kernel")
    args = parser.parse_args()
    windows = {g: tuple(span.split("-")) for g, span in (w.split("=") for w in args.window)}
    grams = {g: float(v) for g, v in (x.split("=") for x in args.grams)}
    data = load(args.date, windows, json.load(open(ROOT / "pneumatic_config.json")))
    grades = sorted((g for g in data if len(data[g]) >= 10), key=lambda g: ORDER.index(g) if g in ORDER else 99)
    for g in data:
        if g not in grades:
            print(f"{g}: only {len(data[g])} cashews in the window, left out")
    if not grades:
        sys.exit("No sample has 10 or more cashews.")

    print("\ngrade       n   (ROI1/ROI2)   length mm p5/med/p95    width mm p5/med/p95    area mm2 p5/med/p95")
    for g in grades:
        d = data[g]
        cols = []
        for key in "LWA":
            p5, p50, p95 = np.percentile([x[key] for x in d], [5, 50, 95])
            cols.append(f"{p5:6.1f} {p50:6.1f} {p95:6.1f}")
        print(f"{g:7}{len(d):6}   ({sum(x['roi'] == 1 for x in d)}/{sum(x['roi'] == 2 for x in d)})".ljust(32) + "    ".join(cols))
        if len(d) < 100:
            print(f"        fewer than 100 cashews: the limits of {g} are rough")

    totals = {name: [] for name in FEATURES}
    for small, big in zip(grades, grades[1:]):
        print(f"\n{small} | {big}: expected wrong (equal numbers of both)")
        results = {name: error(data[small], data[big], keys) for name, keys in FEATURES.items()}
        for name, (pct, w, cut) in sorted(results.items(), key=lambda kv: kv[1][0]):
            keys = FEATURES[name]
            limit = f"limit {cut / w[0]:.1f} {UNITS[keys[0]]}" if len(keys) == 1 else ""
            print(f"   {name:13} {pct:5.1f} %   {limit}")
            totals[name].append(pct)
    if len(grades) > 1:
        print("\nmean over all neighbours:", "   ".join(f"{n} {np.mean(v):.1f} %" for n, v in sorted(totals.items(), key=lambda kv: np.mean(kv[1]))))

    known = [g for g in grades if g in grams]
    if len(known) >= 2:     # volume grows with area to the power 1.5: one constant, fitted to the weighed samples
        areas = np.array([np.mean([x["A"] ** 1.5 for x in data[g]]) for g in known])
        weights = np.array([grams[g] for g in known])
        c = float(areas @ weights / (areas @ areas))
        print(f"\nweight from area: g = {c:.3e} x area^1.5")
        for g, a, w in zip(known, areas, weights):
            print(f"   {g}: weighed {w:.2f} g, from area {c * a:.2f} g ({100 * (c * a / w - 1):+.1f} %)")
        for small, big in zip(known, known[1:]):
            half = (grams[small] + grams[big]) / 2
            print(f"   {small} | {big}: {half:.2f} g per kernel = area {(half / c) ** (2 / 3):.0f} mm2")


if __name__ == "__main__":
    main()
