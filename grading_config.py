"""The "grading" block of pneumatic_config.json: defaults and merging with what is stored."""
import copy

import decision
import engines
import lane_tracker
import segmentation
import view_features


# Raised when the owner changes a start value that must also reach a settings file written before the change.
# 2 (2026-10-09): NECK M = 0 and "one defect frame blocks GOOD" = OFF.
# 3 (2026-10-10): the view name and view numbers on the live picture are hidden until switched on (Sorting Logic).
DEFAULTS_VERSION = 3


def defaults() -> dict:
    return {
        "voting": dict(decision.VOTING_DEFAULTS),
        "priority": list(decision.PRIORITY_DEFAULT),
        "good_classes": list(decision.GOOD_CLASSES_DEFAULT),
        "skin_classes": list(decision.SKIN_CLASSES_DEFAULT),
        "reject_classes": list(decision.REJECT_CLASSES_DEFAULT),     # always the reject ejector, under their own name
        # View limits are the owner's: {"NECK": {"hollow": [min, max]}, ...}. Empty = every frame is OTHER.
        "views": {"rules": {view: {} for view in view_features.VIEWS}, "show_values": False},
        "segmentation": dict(segmentation.DEFAULTS),
        "tracker": dict(lane_tracker.DEFAULTS),
        "frame_log": {"enabled": True, "keep_days": 7},
        # {class: {"conf": 0-1, "min_frames": n, "allow_mm": mm}}, each optional. Empty = global values, no allowance.
        "per_class": {},
        "allowance_mode": "SHADOW",     # SHADOW: defect size measured and logged only. ACTIVE: it changes decisions.
        # Inspection engines (OFF / SHADOW / ACTIVE) and the fixed rules of the 5-track machine.
        "engines": dict(engines.ENGINE_DEFAULTS),
        "shape": dict(engines.SHAPE_DEFAULTS),
        "double": dict(engines.DOUBLE_DEFAULTS),
        "rules": dict(engines.RULE_DEFAULTS),
        "avg_cashew_weight_g": 1.8,         # for kg/hr only (5-track default); sorting is not affected
        "defaults_version": DEFAULTS_VERSION,
    }


# Owner, 2026-12-08: the start value of the size allowance. Every other class: off.
ALLOWANCE_START_MM = {"TESTA SMALL": 2.0}


def carried_per_class(priority, class_confs) -> dict:
    """The per-class table for a settings file written before it existed: the old per-class confidences (percent),
    so nothing changes on the upgrade. Critical classes and GOOD have no row."""
    skip = {decision.normalize_name(c) for c in decision.CRITICAL_CLASSES + ["GOOD", "GOOD_CASHEW"]}
    old = {decision.normalize_name(k): v for k, v in (class_confs or {}).items()}
    out = {}
    for name in priority:
        key = decision.normalize_name(name)
        if key not in skip:
            out[name] = {"conf": float(old.get(key, 50)) / 100.0}
            if name in ALLOWANCE_START_MM:
                out[name]["allow_mm"] = ALLOWANCE_START_MM[name]
    return out


def merged(stored) -> dict:
    """Defaults overlaid with the stored values (stored keys win; unknown keys are kept)."""
    out = defaults()
    for key, value in (stored or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **copy.deepcopy(value)}
        else:
            out[key] = copy.deepcopy(value)
    if int((stored or {}).get("defaults_version", 1)) < 2 and stored:
        out["voting"]["neck_min_frames"] = 0
        out["voting"]["single_defect_blocks_good"] = False
    if int((stored or {}).get("defaults_version", 1)) < 3 and stored:
        out["views"]["show_values"] = False
    out["defaults_version"] = DEFAULTS_VERSION
    rules = out["views"].setdefault("rules", {})
    for view in view_features.VIEWS:
        rules.setdefault(view, {})
    return out
