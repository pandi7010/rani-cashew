import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from neuracontrol import configuration as cfg
from neuracontrol import keyfile
from neuracontrol.sysinfo import SysInfo

APP_FILE = {
    "product": "TCM Vision", "machine_id": "NC-MCH-1A2B3C4D", "machine_name": "Sorter 1", "factory_name": "Rani Cashew",
    "api_key": "nc_live_abcdefghijklmnopqrstuvwxyz0123456789", "heartbeat_interval_seconds": 20,
    "connection": "supabase",
    "supabase": {"url": "https://abcd.supabase.co", "anon_key": "eyJpublic", "heartbeat_rpc": "nc_machine_heartbeat",
                 "telemetry_rpc": "nc_machine_telemetry"},
    "endpoints": {"heartbeat": "https://abcd.supabase.co/rest/v1/rpc/nc_machine_heartbeat",
                  "telemetry": "https://abcd.supabase.co/rest/v1/rpc/nc_machine_telemetry"},
}


class KeyFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, data, name="k.json"):
        path = Path(self.tmp.name) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def test_app_file_gives_supabase_settings(self):
        s = keyfile.apply(cfg.Settings(interval_s=90), self.write(APP_FILE))
        self.assertEqual((s.url, s.machine_id, s.anon_key, s.factory_name), ("https://abcd.supabase.co", "NC-MCH-1A2B3C4D", "eyJpublic", "Rani Cashew"))
        self.assertTrue(s.uses_supabase())
        self.assertEqual(s.interval_s, 90)                 # untouched
        self.assertFalse(s.enabled)                        # loading never switches reporting on
        self.assertNotIn("nc_live", repr(s))
        self.assertNotIn("eyJ", repr(s))

    def test_old_website_file(self):
        data = {k: v for k, v in APP_FILE.items() if k not in ("supabase", "connection")}
        data["endpoints"] = {"heartbeat": "https://neuracontrol.onrender.com/api/v1/heartbeat"}
        s = keyfile.apply(cfg.Settings(), self.write(data))
        self.assertEqual(s.url, "https://neuracontrol.onrender.com")
        self.assertFalse(s.uses_supabase())

    def test_bad_files(self):
        for bad in ("not json", "[]", json.dumps({"machine_id": "x"}), json.dumps({**APP_FILE, "supabase": {}, "endpoints": {}})):
            with self.assertRaises(keyfile.KeyFileError):
                keyfile.apply(cfg.Settings(), self.write(bad))

    def test_supabase_address_needs_public_key(self):
        s = cfg.Settings(url="https://abcd.supabase.co", machine_id="m", api_key="k")
        self.assertTrue(any("public key" in p for p in s.problems()))
        s.anon_key = "eyJ"
        self.assertEqual(s.problems(), [])

    def test_saved_with_mode_600_and_loaded_back(self):
        s = keyfile.apply(cfg.Settings(), self.write(APP_FILE))
        path = Path(self.tmp.name) / "nc.json"
        cfg.save(s, path)
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        self.assertEqual(cfg.load(path).anon_key, "eyJpublic")


class SysInfoTests(unittest.TestCase):
    def test_reads_fake_proc(self):
        with tempfile.TemporaryDirectory() as root:
            r = Path(root)
            (r / "proc").mkdir()
            (r / "proc/meminfo").write_text("MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 250 kB\n")
            (r / "proc/uptime").write_text("3600.5 100.0\n")
            (r / "proc/stat").write_text("cpu 100 0 100 800 0 0 0 0 0 0\n")
            z = r / "sys/class/thermal/thermal_zone0"
            z.mkdir(parents=True)
            (z / "type").write_text("x86_pkg_temp\n")
            (z / "temp").write_text("61500\n")
            info = SysInfo(root)
            self.assertIsNone(info.cpu_pct())
            (r / "proc/stat").write_text("cpu 150 0 150 900 0 0 0 0 0 0\n")     # +100 busy, +100 idle
            self.assertEqual(info.cpu_pct(), 50.0)
            self.assertEqual((info.memory_pct(), info.uptime_s(), info.temperature_c()), (75.0, 3600, 61.5))

    def test_missing_files_give_none(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(SysInfo(root).snapshot(), {"cpu_usage_pct": None, "memory_usage_pct": None, "temperature_c": None, "uptime_seconds": None})


if __name__ == "__main__":
    unittest.main()
