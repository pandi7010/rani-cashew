import unittest

import decision
import grading_config

GOOD = ["GOOD_CASHEW"]


def frames(*pairs):
    return [decision.FrameVote(i, name, conf) for i, (name, conf) in enumerate(pairs)]


class PerClassRules(unittest.TestCase):
    def run_decide(self, votes, per_class, good=GOOD):
        return decision.decide(votes, good_classes=good, per_class=per_class, view_engine=decision.OFF).result

    def test_class_confidence_and_frames(self):
        votes = frames(("TESTA SMALL", 0.65), ("TESTA SMALL", 0.65), *[("GOOD_CASHEW", 0.9)] * 3)
        self.assertEqual(self.run_decide(votes, None), "TESTA SMALL")
        self.assertEqual(self.run_decide(votes, {"TESTA SMALL": {"conf": 0.7}}), decision.GOOD)
        self.assertEqual(self.run_decide(votes, {"TESTA SMALL": {"min_frames": 3}}), decision.GOOD)

    def test_critical_classes_keep_global_values(self):
        votes = frames(("TESTA", 0.6), ("TESTA", 0.6))
        self.assertEqual(self.run_decide(votes, {"TESTA": {"conf": 0.9, "min_frames": 5, "allow_mm": 9}}), "TESTA")
        self.assertEqual(decision.class_rule({"UPW": {"allow_mm": 5}}, "UPW"), {})

    def test_allowed_class_goes_on_to_size_grading(self):
        votes = frames(*[("TESTA SMALL", 0.9)] * 3)
        self.assertEqual(self.run_decide(votes, None, GOOD + ["TESTA SMALL"]), decision.GOOD)

    def test_upgrade_keeps_the_old_confidences(self):
        table = grading_config.carried_per_class(decision.PRIORITY_DEFAULT, {"testa small": 90, "white_dw": 50})
        self.assertEqual(table["TESTA SMALL"], {"conf": 0.9, "allow_mm": 2.0})
        self.assertEqual(table["WHITE_DW"], {"conf": 0.5})
        self.assertNotIn("TESTA", table)
        self.assertNotIn("UPW", table)
        self.assertEqual(decision.frame_floor("TESTA SMALL", None, table), 0.9)
        self.assertEqual(decision.frame_floor("UPW", None, table), 0.5)
        self.assertEqual(grading_config.defaults()["allowance_mode"], "SHADOW")


if __name__ == "__main__":
    unittest.main()
