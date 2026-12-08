import unittest

import relay_mapping
import second_ejector as se


class SecondEjector(unittest.TestCase):
    def test_busy(self):
        c = se.Chooser()
        self.assertFalse(c.use_second({"mode": se.BUSY}, 1, 24.0, 1000, 200))
        c.scheduled(1, False, 1000)
        self.assertTrue(c.use_second({"mode": se.BUSY}, 1, 24.0, 1249, 200))
        self.assertFalse(c.use_second({"mode": se.BUSY}, 1, 24.0, 1250, 200))
        self.assertFalse(c.use_second({"mode": se.BUSY}, 2, 24.0, 1001, 200))      # the other lane is free
        c.scheduled(1, True, 1100)                                    # a second-ejector pulse does not keep the first busy
        self.assertFalse(c.use_second({"mode": se.BUSY}, 1, 24.0, 1260, 200))

    def test_alternate_per_lane(self):
        c, got = se.Chooser(), []
        for i in range(4):
            use = c.use_second({"mode": se.ALTERNATE}, 1, 24.0, i * 1000, 200)
            c.scheduled(1, use, i * 1000)
            got.append(use)
        self.assertEqual(got, [False, True, False, True])
        self.assertFalse(c.use_second({"mode": se.ALTERNATE}, 2, 24.0, 0, 200))

    def test_length_split(self):
        c, cfg = se.Chooser(), {"mode": se.SPLIT, "split_mm": 24.6}
        self.assertFalse(c.use_second(cfg, 1, 24.5, 0, 200))
        self.assertTrue(c.use_second(cfg, 1, 24.6, 0, 200))

    def test_own_name_and_warning(self):
        table = relay_mapping.lookup({12: ["W320"], 14: [se.NAME]})[1]
        self.assertEqual((relay_mapping.resolve(table, ["W320"]), relay_mapping.resolve(table, [se.NAME])), (12, 14))
        self.assertEqual(se.warnings(relay_mapping.clean({14: [se.NAME]})), [])
        self.assertIn("SW320", se.warnings(relay_mapping.clean({14: ["SW320", se.NAME]}))[0])

    def test_default_and_split_warning(self):
        self.assertTrue(se.Chooser().use_second(None, 1, 24.7, 0, 200))
        self.assertFalse(se.Chooser().use_second(None, 1, 24.6, 0, 200))
        grades = {"W320": {"l_min": 20.0, "l_max": 24.0}}
        self.assertIn("NOTHING", se.split_warning(None, grades))
        self.assertIn("EVERY", se.split_warning({"split_mm": 19.0}, grades))
        self.assertEqual(se.split_warning({"split_mm": 22.8}, grades), "")
        self.assertEqual(se.sw_names(["SW", "SW320", "W320", se.NAME]), ["SW", "SW320"])


if __name__ == "__main__":
    unittest.main()
