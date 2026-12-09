"""Client-side desktop image validation and compression using bundled OpenCV (cv2).

Note: PIL/Pillow is intentionally excluded in root AttendanceSystem.spec; OpenCV (cv2)
and NumPy are already bundled for FaceEngine and reused here with zero extra dependencies.
"""

from __future__ import annotations

from typing import Tuple

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"
MAX_RAW_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB pre-processing guard


def detect_image_mime(raw_bytes: bytes) -> str | None:
    if not raw_bytes or len(raw_bytes) < 8:
        return None
    if raw_bytes.startswith(_PNG_MAGIC):
        return "image/png"
    if raw_bytes.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    return None


def optimize_branding_image(
    raw_bytes: bytes,
    filename: str,
    *,
    max_width: int = 800,
    max_height: int = 800,
    jpeg_quality: int = 85,
) -> Tuple[bytes, str, str]:
    """Validate PNG/JPEG bytes and downscale oversized images in memory using cv2."""
    if not raw_bytes:
        raise ValueError("Uploaded image file is empty.")
    if len(raw_bytes) > MAX_RAW_UPLOAD_BYTES:
        raise ValueError("Uploaded image exceeds the 5 MB desktop limit.")

    mime = detect_image_mime(raw_bytes)
    if mime is None:
        raise ValueError("Only PNG and JPEG image files are supported.")

    clean_name = (filename or "asset.png").strip() or "asset.png"

    try:
        import cv2
        import numpy as np
    except ImportError:
        return raw_bytes, clean_name, mime

    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None or img.size == 0:
        raise ValueError("Uploaded image could not be decoded as a valid PNG or JPEG.")

    height, width = img.shape[:2]
    if width <= max_width and height <= max_height and len(raw_bytes) <= 512 * 1024:
        return raw_bytes, clean_name, mime

    scale = min(max_width / float(width), max_height / float(height), 1.0)
    if scale < 1.0:
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)

    has_alpha = len(img.shape) == 3 and img.shape[2] == 4
    if mime == "image/png" or has_alpha:
        ok, encoded = cv2.imencode(".png", img, [int(cv2.IMWRITE_PNG_COMPRESSION), 6])
        if not ok:
            raise ValueError("Failed to encode optimized PNG branding image.")
        base = clean_name.rsplit(".", 1)[0]
        return encoded.tobytes(), f"{base}.png", "image/png"

    ok, encoded = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)])
    if not ok:
        raise ValueError("Failed to encode optimized JPEG branding image.")
    base = clean_name.rsplit(".", 1)[0]
    return encoded.tobytes(), f"{base}.jpg", "image/jpeg"


def optimize_student_photo(
    raw_bytes: bytes,
    filename: str,
    *,
    max_width: int = 400,
    max_height: int = 400,
    target_max_bytes: int = 80 * 1024,
) -> Tuple[bytes, str, str]:
    """Compress student photos toward ~400x400 px and 30–80 KB JPEG using bundled OpenCV."""
    if not raw_bytes:
        raise ValueError("Student photo file is empty.")
    if len(raw_bytes) > MAX_RAW_UPLOAD_BYTES:
        raise ValueError("Student photo exceeds the 5 MB desktop limit.")

    mime = detect_image_mime(raw_bytes)
    if mime is None:
        raise ValueError("Only PNG and JPEG photo files are supported.")

    clean_name = (filename or "student_photo.jpg").strip() or "student_photo.jpg"
    base = clean_name.rsplit(".", 1)[0]

    try:
        import cv2
        import numpy as np
    except ImportError:
        return raw_bytes, clean_name, mime

    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise ValueError("Student photo could not be decoded as a valid PNG or JPEG.")

    height, width = img.shape[:2]
    scale = min(max_width / float(width), max_height / float(height), 1.0)
    if scale < 1.0:
        img = cv2.resize(
            img,
            (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
            interpolation=cv2.INTER_AREA,
        )

    best_bytes = raw_bytes
    for quality in (82, 72, 62, 52, 42):
        ok, encoded = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            continue
        best_bytes = encoded.tobytes()
        if len(best_bytes) <= target_max_bytes:
            break

    return best_bytes, f"{base}.jpg", "image/jpeg"
