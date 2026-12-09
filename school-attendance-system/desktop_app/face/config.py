"""
desktop_app/face/config.py — Centralized Configuration & Thresholds for Face Recognition.

NOTE: All thresholds below are initialized with safe defaults for modern 720p/1080p
webcams in standard indoor lighting. In real school deployment environments (varying
ambient light, backlight from doors/windows, inexpensive USB webcams), these values
MUST be tuned based on real physical testing on the target hardware.
"""

import os


class FaceConfig:
    # ── Model Filenames (located in desktop_app/face/models/) ─────────────────
    YUNET_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
    SFACE_MODEL_NAME = "face_recognition_sface_2021dec.onnx"

    # ── Frame Constraints & Quality Checks ───────────────────────────────────
    # Max dimensions accepted from client to prevent memory spikes in Flask
    MAX_FRAME_WIDTH = 1280
    MAX_FRAME_HEIGHT = 720

    # Minimum face bounding box dimensions (width and height in pixels).
    # Default: 75px. Prevents processing tiny, distant faces where recognition drops.
    MIN_FACE_WIDTH = 75
    MIN_FACE_HEIGHT = 75

    # Laplacian variance blur threshold.
    # Default: 6.0. Frames with variance < 6.0 are rejected as blurry/motion-smeared.
    # Tuned for indoor webcams where ambient light and textureless plain walls
    # produce variances of 7.0–18.0 when still, dropping below 5.0 when motion-blurred.
    # Configurable via FACE_BLUR_THRESHOLD environment variable.
    BLUR_THRESHOLD = float(os.getenv('FACE_BLUR_THRESHOLD', '6.0'))

    # YuNet face detector confidence threshold (0.0 to 1.0)
    SCORE_THRESHOLD = 0.80

    # ── Matching & Similarity Thresholds ─────────────────────────────────────
    # SFace cosine similarity match threshold.
    # SFace documentation recommends ~0.363 for 1e-3 FAR (False Acceptance Rate).
    # Default: 0.363. Higher values (e.g. 0.42) increase strictness.
    COSINE_MATCH_THRESHOLD = 0.363

    # Ambiguity guard: If (top1_score - top2_score) < AMBIGUITY_DELTA,
    # match is marked ambiguous and attendance is refused ("QR use karein").
    # Default: 0.05. Prevents misidentifying lookalike colleagues or twins.
    AMBIGUITY_DELTA = 0.05

    # ── Enrollment Constraints ───────────────────────────────────────────────
    MIN_ENROLL_FRAMES = 5
    MAX_ENROLL_FRAMES = int(os.getenv('FACE_MAX_ENROLL_FRAMES', '20'))

    # Pairwise cosine similarity required between candidate enrollment frames.
    # Default: 0.50. Outlier frames with lower similarity to median are discarded.
    ENROLL_INTER_FRAME_SIMILARITY = float(os.getenv('FACE_ENROLL_SIMILARITY', '0.50'))

    # Debug metrics flag: logs blur score, face size, detection scores, and similarity numbers
    DEBUG_METRICS = os.getenv('FACE_DEBUG_METRICS', 'True').lower() in ('true', '1', 'yes')

    # ── Liveness (Head-Turn Challenge) & Kiosk Controls ──────────────────────
    # Minimum cooldown period (seconds) after a successful match before scanning resumes
    KIOSK_COOLDOWN_SECONDS = 5.0

    # Ratio = (x_nose - min(x_re, x_le)) / eye_distance
    # Default ranges for head-turn angle detection:
    HEAD_TURN_CENTER_MIN = 0.38
    HEAD_TURN_CENTER_MAX = 0.62
    HEAD_TURN_LEFT_RATIO = 0.30     # Ratio < 0.30 indicates left head turn
    HEAD_TURN_RIGHT_RATIO = 0.70    # Ratio > 0.70 indicates right head turn

    # Identity re-verification tolerance after head turn completes
    LIVENESS_IDENTITY_MATCH_THRESHOLD = 0.363
