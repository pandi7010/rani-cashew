"""Health of the machine PC for the heartbeat: CPU %, memory %, CPU temperature, uptime. Linux /proc and /sys only, no extra package.

Every value is None when it cannot be read (other OS, no sensor). Reading never raises and takes well under a millisecond.
CPU % is measured between two calls (the first call returns None), so the worker's heartbeat every 20 s gives the 20 s average.
"""
import glob
import os


class SysInfo:
    def __init__(self, root="/"):
        self.root = root
        self._last_cpu = None

    def _read(self, path):
        with open(os.path.join(self.root, path.lstrip("/")), encoding="utf-8") as f:
            return f.read()

    def cpu_pct(self):
        try:
            fields = [int(x) for x in self._read("/proc/stat").splitlines()[0].split()[1:]]
        except (OSError, ValueError, IndexError):
            return None
        idle, total = fields[3] + (fields[4] if len(fields) > 4 else 0), sum(fields[:8])
        last, self._last_cpu = self._last_cpu, (idle, total)
        if last is None or total <= last[1]:
            return None
        return round(100.0 * (1.0 - (idle - last[0]) / (total - last[1])), 1)

    def memory_pct(self):
        try:
            info = {line.split(":")[0]: int(line.split()[1]) for line in self._read("/proc/meminfo").splitlines() if ":" in line}
            total, available = info["MemTotal"], info.get("MemAvailable", info.get("MemFree"))
            return round(100.0 * (total - available) / total, 1) if total else None
        except (OSError, ValueError, KeyError, IndexError):
            return None

    def temperature_c(self):
        """Hottest CPU-like thermal zone (x86_pkg_temp, coretemp, k10temp, acpitz, cpu ...), else the hottest zone."""
        best, any_zone = None, None
        for zone in sorted(glob.glob(os.path.join(self.root, "sys/class/thermal/thermal_zone*"))):
            try:
                with open(os.path.join(zone, "type"), encoding="utf-8") as f:
                    kind = f.read().strip().lower()
                with open(os.path.join(zone, "temp"), encoding="utf-8") as f:
                    value = int(f.read().strip()) / 1000.0
            except (OSError, ValueError):
                continue
            if not -50 <= value <= 150:
                continue
            any_zone = value if any_zone is None else max(any_zone, value)
            if any(k in kind for k in ("pkg", "core", "k10", "cpu", "soc", "acpitz")):
                best = value if best is None else max(best, value)
        value = best if best is not None else any_zone
        return None if value is None else round(value, 1)

    def uptime_s(self):
        try:
            return round(float(self._read("/proc/uptime").split()[0]))
        except (OSError, ValueError, IndexError):
            return None

    def snapshot(self):
        return {"cpu_usage_pct": self.cpu_pct(), "memory_usage_pct": self.memory_pct(), "temperature_c": self.temperature_c(),
                "uptime_seconds": self.uptime_s()}
