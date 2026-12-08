"""A second ejector for one size grade. Same grade, same MIN / MAX length; only the ejector differs. Which ejector it
is comes from the mapping (the name "W320 (1)"), never from the code; without that name nothing changes."""

GRADE, NAME = "W320", "W320 (1)"
BUSY, ALTERNATE, SPLIT = "BUSY", "ALTERNATE", "LENGTH SPLIT"
MODES = (BUSY, ALTERNATE, SPLIT)
# Owner, 2026-12-08: LENGTH SPLIT; start value = median W320 length of that day with the W320 range 23.5 - 26 mm.
DEFAULTS = {"mode": SPLIT, "split_mm": 24.66}
BUSY_MARGIN_MS = 50.0


class Chooser:
    def __init__(self):
        self._first_start = {}      # lane -> planned start (ms) of the last pulse of the first ejector
        self._next_second = {}      # lane -> ALTERNATE: the next one goes to the second ejector

    def use_second(self, cfg, lane, length_mm, start_ms, pulse_ms) -> bool:
        """start_ms / pulse_ms: when the FIRST ejector would fire for this cashew, and how long."""
        cfg = {**DEFAULTS, **(cfg or {})}
        if cfg["mode"] == SPLIT:
            return bool(cfg["split_mm"]) and length_mm >= float(cfg["split_mm"])
        if cfg["mode"] == ALTERNATE:
            return self._next_second.get(lane, False)
        last = self._first_start.get(lane)
        return last is not None and abs(start_ms - last) < pulse_ms + BUSY_MARGIN_MS

    def scheduled(self, lane, used_second, start_ms):
        """Only for a pulse that was really scheduled."""
        self._next_second[lane] = not used_second
        if not used_second:
            self._first_start[lane] = start_ms


def sw_names(names) -> list:
    """The SW group and SW grade names in a list of mapping names."""
    from class_registry import normalize_name
    import relay_mapping
    sw = {normalize_name(n) for n in ["SW"] + relay_mapping.GRADES_SW}
    return [n for n in names if normalize_name(n) in sw]


def split_warning(cfg, grades) -> str:
    """LENGTH SPLIT only works with a split inside the length range of the grade."""
    cfg = {**DEFAULTS, **(cfg or {})}
    row = (grades or {}).get(GRADE) or {}
    low, high, split = row.get("l_min"), row.get("l_max"), cfg["split_mm"]
    if cfg["mode"] != SPLIT or not split:
        return ""
    if high is not None and split >= high:
        return f"Split {split:g} mm is not below {GRADE} MAX {high:g} mm: NOTHING goes to {NAME}."
    if low is not None and split <= low:
        return f"Split {split:g} mm is not above {GRADE} MIN {low:g} mm: EVERY {GRADE} goes to {NAME}."
    return ""


def warnings(mapping_clean) -> list:
    """Texts for the pages: the ejector of the second row must carry nothing else."""
    from class_registry import normalize_name
    out = []
    for relay, names in sorted(mapping_clean.items()):
        others = [n for n in names if normalize_name(n) != normalize_name(NAME)]
        if len(others) < len(names) and (others or relay in (1, 21)):
            out.append(f"A{relay:02d} takes {NAME} and also: {', '.join(others) or 'every reject'}. Remove one or the other.")
    return out
