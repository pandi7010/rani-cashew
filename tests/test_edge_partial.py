import types
import unittest
from unittest import mock

import cv2
import numpy as np

import cashew_cnn_grader as g
import segmentation
import view_features

BLUE = (200, 90, 20)
ROI = (0, 0, 600, 300)


def contact(cy, box_x=(220, 380), flow="right_to_left"):
    """A 160 x 100 px cashew-sized ellipse centred at height cy; the ROI's lower side is at y = 300."""
    img = np.full((300, 600, 3), BLUE, np.uint8)
    cv2.ellipse(img, (300, cy), (80, 50), 0, 0, 360, (150, 200, 230), -1)
    seg = segmentation.segment(img)
    box = (box_x[0], cy - 50, box_x[1], min(300, cy + 50))
    return segmentation.side_edge_contact(seg, (0, 0), box, ROI, 2, flow)


class SideEdgeContact(unittest.TestCase):
    def test_how_much_may_be_cut(self):
        limit = segmentation.DEFAULTS["edge_max_contact"]
        self.assertLessEqual(contact(255), limit)           # about 2 % hidden
        self.assertLessEqual(contact(263), limit)           # about 7 % hidden
        self.assertGreater(contact(275), limit)             # about 20 % hidden
        self.assertGreater(contact(300), limit)             # half hidden

    def test_entry_and_exit_ends_stay_cut(self):
        self.assertIsNone(contact(255, box_x=(0, 160)))
        self.assertIsNone(contact(255, flow="top_to_bottom"))

    def test_box_not_at_an_edge(self):
        self.assertIsNone(contact(150))


class PartialFrames(unittest.TestCase):
    """ProcessingThread._locate_detection: ROI = the whole 600 x 300 picture, belt right to left."""

    def locate(self, cy, box_bottom):
        img = np.full((300, 600, 3), BLUE, np.uint8)
        cv2.ellipse(img, (300, cy), (80, 50), 0, 0, 360, (150, 200, 230), -1)
        me = mock.MagicMock(cnn_model=None)
        state = {"grading": {}, "flow": "right_to_left"}
        data = g.ProcessingThread._locate_detection(me, img, [220, cy - 50, 380, box_bottom], 0, 0.9, ROI, state, 0.0).data
        return data["edge_cut"], data.get("partial", False)

    def test_inside(self):
        self.assertEqual(self.locate(150, 200), (False, False))

    def test_slightly_over_the_side(self):
        self.assertEqual(self.locate(255, 300), (False, True))

    def test_far_over_the_side(self):
        self.assertEqual(self.locate(285, 300), (True, False))

    def test_box_stops_short_but_the_cashew_runs_off(self):
        self.assertEqual(self.locate(263, 292), (False, True))


class SizeFromFullFramesOnly(unittest.TestCase):
    """ProcessingThread._decide_track on made-up frames (no camera, no PLC, nothing written)."""

    def row(self, frames):
        """frames: (length_px, partial) per frame. Returns the cashew log row of the decision."""
        me = mock.MagicMock()
        me._belt_px_ms.return_value = 4.5
        me._fire_plan.return_value = (700.0, {})
        me._speed_columns.return_value = {}
        me.shared_state.get_timing.return_value = (700, 150)
        me.trackers[1].params = {"min_travel_px": 150}
        img = np.full((200, 300, 3), BLUE, np.uint8)
        cv2.ellipse(img, (150, 100), (80, 50), 0, 0, 360, (150, 200, 230), -1)
        feat = view_features.measure(img, segmentation.segment(img))
        data = [{"t": 1000.0 + 15 * i, "yolo": "GOOD_CASHEW", "yolo_conf": 0.9, "cnn": "GOOD_CASHEW", "cnn_conf": 0.9, "view": "OTHER",
                 "edge_cut": False, "partial": partial, "box": [0, 0, 10, 10], "feat": {**feat, "length_px": float(length)}}
                for i, (length, partial) in enumerate(frames)]
        trk = types.SimpleNamespace(id="R1-000001", frames=data, path=[(f["t"], 900.0 - 65 * i, 300.0) for i, f in enumerate(data)],
                                    cx=200.0, cy=300.0, hits=len(data), stuck=False, max_gap_ms=0.0, born_ms=1000.0, v=4.5,
                                    info={}, box=[0, 0, 10, 10], decided=False)
        state = g.SharedState(["GOOD_CASHEW"]).get_processing_state()
        g.ProcessingThread._decide_track(me, trk, 1, 250, state, data[-1]["t"])
        return me.cashew_log.write.call_args[0][0]

    def test_partial_frames_do_not_change_the_length(self):
        row = self.row([(240, False)] * 3 + [(150, True)] * 5)
        self.assertAlmostEqual(float(row["length_px"]), 240.0, delta=0.5)
        self.assertNotIn("SIZE_FROM_PARTIAL", row["shadow"])

    def test_only_partial_frames_are_flagged(self):
        row = self.row([(230, True)] * 6)
        self.assertAlmostEqual(float(row["length_px"]), 230.0, delta=0.5)
        self.assertIn("SIZE_FROM_PARTIAL", row["shadow"])


if __name__ == "__main__":
    unittest.main()
