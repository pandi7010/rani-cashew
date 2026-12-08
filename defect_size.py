"""Length of the largest skin patch on a cashew, from colour alone (no model knows where a defect is: YOLO boxes the
whole cashew). Skin = redder, darker-and-redder, or greyer (less yellow) than the kernel around it. The outer 8 px of the
cashew are left out (belt blue, shadow), so skin lying only on the rim is missed. Pits and deep shadow can count too."""
import cv2
import numpy as np

import segmentation

_RIM = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
_OPEN = np.ones((5, 5), np.uint8)


def measure_px(crop_bgr, params=None):
    """Long side of the largest skin patch in pixels; None when nothing could be measured."""
    seg = segmentation.segment(crop_bgr, params)
    if seg is None:
        return None
    inside = cv2.erode(seg.mask, _RIM, borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
    if inside.sum() < 200:
        return None
    lab = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    L, a, b = lab[..., 0] / 2.55, lab[..., 1] - 128.0, lab[..., 2] - 128.0
    mL, ma, mb = (float(np.median(x[inside])) for x in (L, a, b))
    skin = ((a > ma + 7) | ((L < mL - 15) & (a > ma + 2)) | (b < mb - 13)) & inside
    skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, _OPEN)
    contours, _ = cv2.findContours(skin, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    _, (w, h), _ = cv2.minAreaRect(max(contours, key=cv2.contourArea))
    return float(max(w, h)) or None
