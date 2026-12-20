import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from fake_neuracontrol_server import FakeServer
from neuracontrol import configuration as cfg
from neuracontrol import storage as stor
from neuracontrol.cloud_client import CloudClient


def touch(path, n, ext=".jpg"):
    path.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (path / f"{i}{ext}").write_bytes(b"x")


class StorageScan(unittest.TestCase):
    def test_counts_per_grade(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            prog = base / "programs" / "Default"
            touch(base / "detects" / "UPW" / "20261219", 6)
            touch(base / "detects" / "UPW" / "20261220", 4)
            touch(base / "detects" / "W240" / "20261220", 3)
            touch(base / "detects" / "W240" / "20261220", 2, ".json")          # not pictures
            (base / "detects" / "EMPTY").mkdir(parents=True)
            touch(prog / "dataset" / "OIL", 5)
            touch(prog / "testset" / "OIL", 1, ".PNG")
            touch(prog / "inbox" / "20261220", 7)
            touch(base / "captures" / "undefined" / "20261220", 2)
            r = stor.scan(base, prog, 20.0)
            self.assertEqual(r["images"]["detects"], {"UPW": 10, "W240": 3})
            self.assertEqual(r["images"]["dataset"], {"OIL": 5})
            self.assertEqual(r["images"]["testset"], {"OIL": 1})
            self.assertEqual(r["images"]["inbox"], 7)
            self.assertEqual(r["totals"]["detects"], 13)
            self.assertEqual(r["images"]["captures"], {"undefined": 2})
            self.assertGreater(r["disk"]["total_gb"], 0)
            self.assertEqual(r["disk"]["min_free_gb"], 20.0)

    def test_missing_folders(self):
        with tempfile.TemporaryDirectory() as root:
            r = stor.scan(Path(root), Path(root) / "nope")
            self.assertEqual(r["totals"], {"detects": 0, "dataset": 0, "testset": 0, "captures": 0, "inbox": 0})

    def test_many_classes_are_capped(self):
        with tempfile.TemporaryDirectory() as root:
            for i in range(stor.MAX_CLASSES + 5):
                touch(Path(root) / f"C{i:03d}", 1)
            out = stor.per_class(root)
            self.assertEqual(len(out), stor.MAX_CLASSES + 1)
            self.assertEqual(out["OTHER"], 5)

    def test_sent_to_supabase(self):
        server = FakeServer(anon="anon")
        try:
            s = cfg.Settings(url=server.url, machine_id="NC-TEST", api_key="testkey", anon_key="anon")
            status, _ = CloudClient(s, allow_http=True).storage({"machine_id": "NC-TEST", "images": {"detects": {"UPW": 1}}})
            self.assertEqual(status, 200)
            self.assertEqual(server.storage[0]["images"]["detects"], {"UPW": 1})
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
