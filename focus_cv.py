"""OpenCV face & eye attention analyzer for the Concept IQ AI Virtual Classroom."""

from __future__ import annotations

import base64
import os
from typing import Any

import cv2
import numpy as np

_FACE_CASCADE_PATH = os.path.join(
    cv2.data.haarcascades, "haarcascade_frontalface_default.xml"
)
_EYE_CASCADE_PATH = os.path.join(cv2.data.haarcascades, "haarcascade_eye.xml")

_FACE_CASCADE = cv2.CascadeClassifier(_FACE_CASCADE_PATH)
_EYE_CASCADE = cv2.CascadeClassifier(_EYE_CASCADE_PATH)

# Keep OpenCV single-threaded per Gunicorn worker to avoid thread contention on cloud servers
try:
    cv2.setNumThreads(1)
except Exception:
    pass


def analyze_focus_frame(image_bytes: bytes) -> dict[str, Any]:
    """Run OpenCV Haar-cascade face and eye detection to score user classroom focus."""
    if not image_bytes:
        return _empty_focus_result("Empty frame")
    if _FACE_CASCADE.empty():
        return _empty_focus_result("OpenCV face cascade unavailable")

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        return _empty_focus_result("Invalid image frame")

    img_h, img_w = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)

    faces = _FACE_CASCADE.detectMultiScale(
        gray,
        scaleFactor=1.12,
        minNeighbors=4,
        minSize=(44, 44),
    )

    if len(faces) == 0:
        return {
            "face_detected": False,
            "eyes_detected": 0,
            "focus_score": 15,
            "focus_state": "No Face Detected",
            "guidance": "Center your face in front of the camera to stay locked in class.",
            "bbox": None,
            "eyes": [],
            "img_w": img_w,
            "img_h": img_h,
        }

    # Pick the largest detected face (closest to camera)
    x, y, w, h = max(faces, key=lambda rect: int(rect[2]) * int(rect[3]))
    x_i, y_i, w_i, h_i = int(x), int(y), int(w), int(h)

    # Check eyes inside upper 60% of the face region
    roi_gray = gray[y_i : y_i + int(h_i * 0.65), x_i : x_i + w_i]
    raw_eyes = _EYE_CASCADE.detectMultiScale(
        roi_gray,
        scaleFactor=1.1,
        minNeighbors=3,
        minSize=(12, 12),
    )
    eye_boxes = [
        {
            "x": x_i + int(ex),
            "y": y_i + int(ey),
            "w": int(ew),
            "h": int(eh),
        }
        for (ex, ey, ew, eh) in raw_eyes[:2]
    ]

    # Compute centering score (0..1) relative to horizontal/vertical center
    face_cx = x_i + w_i / 2.0
    face_cy = y_i + h_i / 2.0
    dx = abs(face_cx - img_w / 2.0) / max(1.0, img_w / 2.0)
    dy = abs(face_cy - img_h / 2.0) / max(1.0, img_h / 2.0)
    centering = max(0.0, 1.0 - (0.65 * dx + 0.35 * dy))

    # Face size presence score
    area_ratio = (w_i * h_i) / float(max(1, img_w * img_h))
    size_bonus = 1.0 if area_ratio >= 0.04 else max(0.4, area_ratio / 0.04)

    eyes_count = len(eye_boxes)
    eye_bonus = 24 if eyes_count >= 2 else (14 if eyes_count == 1 else 4)

    raw_score = int(round(46 * centering + 30 * size_bonus + eye_bonus))
    focus_score = max(0, min(100, raw_score))

    if focus_score >= 76:
        focus_state = "Deep Focus"
        guidance = "Great eye contact! Staying locked onto the classroom."
    elif focus_score >= 52:
        focus_state = "Focused"
        guidance = "Good attention — keep looking toward the chalkboard."
    else:
        focus_state = "Slightly Distracted"
        guidance = "Center your face toward the screen to boost your focus score."

    return {
        "face_detected": True,
        "eyes_detected": eyes_count,
        "focus_score": focus_score,
        "focus_state": focus_state,
        "guidance": guidance,
        "bbox": {"x": x_i, "y": y_i, "w": w_i, "h": h_i},
        "eyes": eye_boxes,
        "img_w": img_w,
        "img_h": img_h,
    }


def decode_data_url_image(data_url: str) -> bytes:
    """Decode a base64 image data URL (e.g. 'data:image/jpeg;base64,...') into bytes."""
    if not data_url:
        return b""
    if "," in data_url:
        _, b64_part = data_url.split(",", 1)
    else:
        b64_part = data_url
    try:
        return base64.b64decode(b64_part, validate=False)
    except ValueError:
        return b""


def _empty_focus_result(reason: str) -> dict[str, Any]:
    return {
        "face_detected": False,
        "eyes_detected": 0,
        "focus_score": 0,
        "focus_state": "Camera Idle",
        "guidance": reason,
        "bbox": None,
        "eyes": [],
        "img_w": 0,
        "img_h": 0,
    }
