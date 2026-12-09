"""
desktop_app/face/engine.py — In-Memory YuNet Face Detection & SFace Feature Extraction.

ZERO DISK I/O GUARANTEE:
- Frames received via base64 are decoded purely in RAM as numpy arrays.
- Frames are NEVER written to disk (no cv2.imwrite, no open(), no temp files).
- Raw image data and embeddings are NEVER logged to terminal or log files.
- Memory buffers are freed immediately after vector extraction.
"""
import os
import sys
import base64
import cv2
import numpy as np
from desktop_app.face.config import FaceConfig


class FaceEngine:
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        bundle_dir = getattr(sys, '_MEIPASS', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        models_dir = os.path.join(bundle_dir, 'face', 'models')
        if not os.path.exists(models_dir):
            models_dir = os.path.join(bundle_dir, 'desktop_app', 'face', 'models')

        self.yunet_path = os.path.join(models_dir, FaceConfig.YUNET_MODEL_NAME)
        self.sface_path = os.path.join(models_dir, FaceConfig.SFACE_MODEL_NAME)

        if not os.path.exists(self.yunet_path) or not os.path.exists(self.sface_path):
            raise FileNotFoundError(
                f"Face models not found. Checked: {self.yunet_path} and {self.sface_path}"
            )

        # Initialize OpenCV Zoo models
        self.detector = cv2.FaceDetectorYN.create(
            self.yunet_path, "", (320, 320),
            score_threshold=FaceConfig.SCORE_THRESHOLD,
            nms_threshold=0.3,
            top_k=5000
        )
        self.recognizer = cv2.FaceRecognizerSF.create(self.sface_path, "")

    def decode_frame(self, frame_b64: str):
        """
        Safely decodes base64 string to BGR image in RAM.
        Validates size and enforces max dimension limits.
        """
        if not frame_b64 or not isinstance(frame_b64, str):
            return None, "Empty or invalid frame payload"

        try:
            if ',' in frame_b64:
                frame_b64 = frame_b64.split(',', 1)[1]

            img_bytes = base64.b64decode(frame_b64)
            img_np = np.frombuffer(img_bytes, dtype=np.uint8)
            frame = cv2.imdecode(img_np, cv2.IMREAD_COLOR)

            if frame is None:
                return None, "Failed to decode image data"

            h, w = frame.shape[:2]
            # Downscale if client sent an excessively large frame
            if w > FaceConfig.MAX_FRAME_WIDTH or h > FaceConfig.MAX_FRAME_HEIGHT:
                scale = min(FaceConfig.MAX_FRAME_WIDTH / w, FaceConfig.MAX_FRAME_HEIGHT / h)
                new_w = int(w * scale)
                new_h = int(h * scale)
                frame = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)

            return frame, None
        except Exception as e:
            return None, f"Frame decode error: {str(e)}"

    def check_blur(self, frame_bgr, face=None):
        """
        Calculates Laplacian variance to detect motion blur or out-of-focus capture.
        If a face bounding box is provided [x, y, w, h, ...], computes both full-frame
        variance and face ROI variance, taking max(full_var, face_var).
        This prevents flat, textureless walls behind a user from pulling variance
        down below threshold when the face itself is in sharp focus.
        Returns: (is_sharp: bool, variance: float)
        """
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        full_variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())

        face_variance = 0.0
        if face is not None:
            try:
                fx, fy, fw, fh = int(face[0]), int(face[1]), int(face[2]), int(face[3])
                h, w = gray.shape[:2]
                x1 = max(0, fx)
                y1 = max(0, fy)
                x2 = min(w, fx + fw)
                y2 = min(h, fy + fh)
                if (x2 - x1) >= 20 and (y2 - y1) >= 20:
                    face_crop = gray[y1:y2, x1:x2]
                    face_variance = float(cv2.Laplacian(face_crop, cv2.CV_64F).var())
            except Exception:
                pass

        effective_variance = max(full_variance, face_variance)
        return effective_variance >= FaceConfig.BLUR_THRESHOLD, float(effective_variance)

    def detect_single_face(self, frame_bgr):
        """
        Detects faces in frame using YuNet.
        Enforces: EXACTLY 1 face must be present.
        Returns: (face_data, status_code, message)
        """
        h, w = frame_bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(frame_bgr)

        if faces is None or len(faces) == 0:
            return None, "no_face", "No face detected in camera view"

        if len(faces) > 1:
            return None, "multiple_faces", f"Multiple faces ({len(faces)}) detected. Exactly one person allowed"

        face = faces[0]
        fw, fh = face[2], face[3]
        if fw < FaceConfig.MIN_FACE_WIDTH or fh < FaceConfig.MIN_FACE_HEIGHT:
            return face, "face_too_small", f"Face is too small ({int(fw)}x{int(fh)}px, min: {FaceConfig.MIN_FACE_WIDTH}px). Please move closer"

        return face, "ok", None

    def extract_embedding(self, frame_bgr, face_data):
        """
        Aligns face crop and computes 128-dimensional unit-normalized embedding vector.
        """
        aligned_face = self.recognizer.alignCrop(frame_bgr, face_data)
        feat = self.recognizer.feature(aligned_face).flatten()
        norm = np.linalg.norm(feat)
        if norm > 1e-6:
            feat = feat / norm
        return feat.astype(np.float32)

    def process_enrollment_vectors(self, vectors_list):
        """
        Processes candidate embeddings:
        1. Validates minimum frame count (>= FaceConfig.MIN_ENROLL_FRAMES).
        2. Calculates pairwise cosine similarity matrix.
        3. Filters out outlier frames having average similarity < ENROLL_INTER_FRAME_SIMILARITY (0.50).
        4. Calculates element-wise mean vector across valid frames.
        5. L2-normalizes the mean vector to unit length (norm == 1.0).
        Returns: (mean_vector: list of 128 floats | None, error_msg: str | None, sim_details: dict)
        """
        sim_details = {
            "avg_similarities": [],
            "valid_indices": [],
            "rejected_similarity_count": 0
        }
        if len(vectors_list) < FaceConfig.MIN_ENROLL_FRAMES:
            return None, f"Insufficient quality frames: need at least {FaceConfig.MIN_ENROLL_FRAMES}", sim_details

        arr = np.array(vectors_list, dtype=np.float32)
        n = len(arr)

        # Pairwise dot product (vectors are already unit-norm)
        sim_matrix = np.dot(arr, arr.T)
        avg_similarities = (np.sum(sim_matrix, axis=1) - 1.0) / (n - 1) if n > 1 else np.array([1.0])
        sim_details["avg_similarities"] = [round(float(s), 3) for s in avg_similarities]

        if FaceConfig.DEBUG_METRICS:
            print(f"[FACE_METRICS] Pairwise similarity matrix calculated for {n} candidate frames:")
            for i, sim in enumerate(avg_similarities):
                is_sim_pass = sim >= FaceConfig.ENROLL_INTER_FRAME_SIMILARITY
                print(f"[FACE_METRICS] Frame #{i+1} avg_similarity={sim:.3f} (thresh={FaceConfig.ENROLL_INTER_FRAME_SIMILARITY}, {'PASS' if is_sim_pass else 'FAIL'})")

        # Drop outlier frames
        valid_indices = []
        for i, sim in enumerate(avg_similarities):
            if sim >= FaceConfig.ENROLL_INTER_FRAME_SIMILARITY:
                valid_indices.append(i)
            else:
                sim_details["rejected_similarity_count"] += 1

        sim_details["valid_indices"] = valid_indices

        if len(valid_indices) < FaceConfig.MIN_ENROLL_FRAMES:
            return None, (
                "Inconsistent facial angles across frames (outliers detected). "
                "Please hold still looking straight at camera and retry."
            ), sim_details

        filtered_vectors = arr[valid_indices]
        mean_vector = np.mean(filtered_vectors, axis=0)
        norm = np.linalg.norm(mean_vector)
        if norm > 1e-6:
            mean_vector = mean_vector / norm

        return mean_vector.tolist(), None, sim_details


def format_enrollment_feedback(total, counts, valid_count, min_needed=5):
    """
    Constructs user-friendly Hindi / Hinglish message explaining which checks failed:
    e.g. '8 frames mein se: 5 blurry, 2 face chhota, 1 similarity kam. Roshni badhao / paas aao / seedha dekho.'
    """
    parts = []
    guidance = []

    if counts.get('blurry', 0) > 0:
        parts.append(f"{counts['blurry']} blurry")
        guidance.append("Roshni badhao ya camera sthir rakho")
    if counts.get('face_too_small', 0) > 0:
        parts.append(f"{counts['face_too_small']} face chhota")
        guidance.append("Camera ke paas aao")
    if counts.get('no_face', 0) > 0:
        parts.append(f"{counts['no_face']} koi face nahi mila")
        guidance.append("Camera ke seedhe samne aao")
    if counts.get('multiple_faces', 0) > 0:
        parts.append(f"{counts['multiple_faces']} multiple faces")
        guidance.append("Frame mein sirf ek vyakti hona chahiye")
    if counts.get('similarity_low', 0) > 0:
        parts.append(f"{counts['similarity_low']} similarity kam / angle alag")
        guidance.append("Seedha camera ki taraf dekho")
    if counts.get('invalid', 0) > 0:
        parts.append(f"{counts['invalid']} invalid frames")

    reasons_str = ", ".join(parts) if parts else "quality criteria match nahi hua"
    unique_guidance = list(dict.fromkeys(guidance))
    guidance_str = " / ".join(unique_guidance)

    msg = f"{total} frames mein se: {reasons_str}."
    if guidance_str:
        msg += f" {guidance_str}."
    return msg, guidance_str
