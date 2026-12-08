"""Fire delay from the distance and the measured belt speed (config timing.mode == "distance"). Pure functions, no hardware.

    delay_ms = (distance_mm + offset_mm) / (speed_used / 1000) - pulse_ms / 2 - late_ms - valve_response_ms

  distance_mm        line -> nozzle centre of the ejector (the owner's vernier measurements, added up per ROI)
  offset_mm          fine tuning of one ejector, + = fires later (starts at 0 for every ejector)
  speed_used         belt_speed(): reference speed x (measured median now / measured median saved with the reference)
  pulse_ms           the pulse of the ejector, so a new pulse needs no re-tuning (the valve opens pulse/2 before the centre)
  late_ms            time between the cashew centroid crossing the line and the fire call (camera + AI + overshoot)
  valve_response_ms  ONE value for all ejectors: solenoid opening time + air travel (owner tunes it with the slow-motion test)

The speed uses a RATIO of two tracker numbers, so the px/mm calibration error cancels. belt_speed() is the only place that
says how fast the belt runs for firing: an encoder later replaces only its body.
"""
from dataclasses import dataclass
from typing import Dict, Optional

import fire_timing

MODE_DISTANCE, MODE_DELAYS = "distance", "delays_ms"
CLAMP = 0.10                # the ratio is limited to 1 +- 10 % of the reference (a red warning outside)
MIN_SAMPLES = 20            # fewer measured cashews in the lane: the reference speed is used
SET_REFERENCE_SAMPLES = 50  # "Set speed reference" needs a full window


@dataclass(frozen=True)
class SpeedUsed:
    speed_mm_s: float       # what firing uses
    ratio: float            # after the clamp
    raw_ratio: float        # before the clamp
    source: str             # "measured" | "reference (n=12)" | "CLAMPED"
    n: int                  # samples in the rolling window
    measured_px_ms: Optional[float]     # rolling median now (None without samples)

    @property
    def clamped(self) -> bool:
        return self.source == "CLAMPED"


def belt_speed(roi, meter, reference) -> SpeedUsed:
    """Speed (mm/s) used for firing in this lane. `reference` = {"1": {"speed_mm_s": .., "measured_px_ms": ..}, "2": ..}."""
    ref = (reference or {}).get(str(roi))
    if not ref or float(ref.get("speed_mm_s", 0) or 0) <= 0 or float(ref.get("measured_px_ms", 0) or 0) <= 0:
        raise ValueError(f"no speed reference for ROI {roi}")
    speed, measured = float(ref["speed_mm_s"]), float(ref["measured_px_ms"])
    median, n = meter.rolling(roi)
    if median is None or n < MIN_SAMPLES:
        return SpeedUsed(speed, 1.0, 1.0, f"reference (n={n})", n, median)
    raw = median / measured
    ratio = min(1.0 + CLAMP, max(1.0 - CLAMP, raw))
    return SpeedUsed(speed * ratio, ratio, raw, "measured" if ratio == raw else "CLAMPED", n, median)


def raw_delay_ms(distance_mm, offset_mm, speed_mm_s, pulse_ms, late_ms, valve_response_ms=0.0) -> float:
    """The formula, not limited at 0 (a negative value means the fire is already late: it is logged as it is)."""
    if speed_mm_s <= 0:
        raise ValueError("belt speed must be above 0")
    return (distance_mm + offset_mm) / (speed_mm_s / 1000.0) - pulse_ms / 2.0 - late_ms - valve_response_ms


def delay_ms(*args, **kwargs) -> float:
    """Delay handed to RelayOutput.fire (counted from now): never below 0."""
    return max(0.0, raw_delay_ms(*args, **kwargs))


def line_distances(spacing_mm: Dict[int, float]) -> Dict[int, float]:
    """Line -> nozzle centre of every ejector 1-40 from the stored spacings (the first ejector of a ROI is measured from the line)."""
    out = {}
    for relays in fire_timing.ROI_RELAYS.values():
        out.update(fire_timing.cumulative_distances(spacing_mm, relays))
    return out


def implied_speed(distance_mm, delay_ms_, pulse_ms, late_ms) -> float:
    """Belt speed (mm/s) that the stored hand-tuned delay of one ejector implies: its cashew centre reaches the nozzle at
    late + delay + pulse/2 after the line crossing."""
    return distance_mm / ((delay_ms_ + pulse_ms / 2.0 + late_ms) / 1000.0)


def migration_rows(spacing_mm, old_delays, pulse_ms, late_ms, reference_speed, valve_response_ms=0.0):
    """Old against new delay of every ejector at the reference speed (ratio 1) and a late_ms like the measured one.
    reference_speed = {1: mm/s, 2: mm/s}. diff_mm = how far the air centre moves along the belt (+ = the new valve opens later)."""
    rows = []
    for relay, distance in sorted(line_distances(spacing_mm).items()):
        roi = 1 if relay <= 20 else 2
        speed = reference_speed[roi]
        new = raw_delay_ms(distance, 0.0, speed, pulse_ms, late_ms, valve_response_ms)
        old = float(old_delays.get(relay, 0))
        rows.append({"relay": relay, "distance_mm": distance, "old_ms": old, "new_ms": new, "diff_ms": new - old, "diff_mm": (new - old) * speed / 1000.0})
    return rows
