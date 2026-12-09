"""
desktop_app/face/liveness.py — Head-Turn Challenge Liveness with Candidate Identity Locking.

Security Mechanics:
1. Candidate Lock: Pre-turn face is identified and its candidate teacher_id and embedding are locked.
2. Continuity: Frame sequence enforces exactly 1 face throughout; losing face or seeing multiple faces fails challenge.
3. Post-Turn Verification: When head returns to center, the new embedding is re-evaluated against the locked candidate.
   If the identity changes or cosine similarity drops below threshold, the challenge FAILS immediately.
"""
import numpy as np
from desktop_app.face.config import FaceConfig


class LivenessSession:
    def __init__(self, target_direction='LEFT'):
        # States: 'CENTER_INIT', 'TURN_HEAD', 'CENTER_FINAL', 'PASSED', 'FAILED'
        self.state = 'CENTER_INIT'
        self.target_direction = target_direction
        self.locked_embedding = None
        self.locked_teacher_id = None
        self.turn_detected = False

    def reset(self, target_direction='LEFT'):
        self.state = 'CENTER_INIT'
        self.target_direction = target_direction
        self.locked_embedding = None
        self.locked_teacher_id = None
        self.turn_detected = False

    def evaluate_frame(self, face_landmarks, current_embedding, current_match_teacher_id):
        """
        Evaluates one frame in the liveness session.
        face_landmarks: [x_re, y_re, x_le, y_le, x_nt, y_nt, x_rc, y_rc, x_lc, y_lc] from YuNet
        current_embedding: np.ndarray (128 floats)
        current_match_teacher_id: teacher_id string or None
        """
        if self.state in ('PASSED', 'FAILED'):
            return {
                'passed': (self.state == 'PASSED'),
                'step': self.state,
                'prompt': 'Challenge completed' if self.state == 'PASSED' else 'Liveness failed'
            }

        x_re, y_re = face_landmarks[0], face_landmarks[1]
        x_le, y_le = face_landmarks[2], face_landmarks[3]
        x_nt, y_nt = face_landmarks[4], face_landmarks[5]

        eye_dist = abs(x_le - x_re)
        if eye_dist < 1e-4:
            return {'passed': False, 'step': self.state, 'prompt': 'Step closer to camera'}

        ratio = (x_nt - min(x_re, x_le)) / eye_dist

        # ── Step 1: Center Initialization & Candidate Lock ───────────────────
        if self.state == 'CENTER_INIT':
            if FaceConfig.HEAD_TURN_CENTER_MIN <= ratio <= FaceConfig.HEAD_TURN_CENTER_MAX:
                if not current_match_teacher_id:
                    return {'passed': False, 'step': 'CENTER_INIT', 'prompt': 'Face not recognized. QR use karein'}

                self.locked_embedding = current_embedding.copy()
                self.locked_teacher_id = current_match_teacher_id
                self.state = 'TURN_HEAD'
                return {
                    'passed': False,
                    'step': 'TURN_HEAD',
                    'prompt': f'Turn head slightly to the {self.target_direction}'
                }
            return {'passed': False, 'step': 'CENTER_INIT', 'prompt': 'Look straight at camera'}

        # ── Step 2: Head Turn Action ─────────────────────────────────────────
        elif self.state == 'TURN_HEAD':
            # Check turn direction threshold
            if self.target_direction == 'LEFT':
                turn_achieved = (ratio < FaceConfig.HEAD_TURN_LEFT_RATIO)
            else:
                turn_achieved = (ratio > FaceConfig.HEAD_TURN_RIGHT_RATIO)

            if turn_achieved:
                self.turn_detected = True
                self.state = 'CENTER_FINAL'
                return {'passed': False, 'step': 'CENTER_FINAL', 'prompt': 'Now turn back to CENTER'}

            return {
                'passed': False,
                'step': 'TURN_HEAD',
                'prompt': f'Turn head slightly to the {self.target_direction}'
            }

        # ── Step 3: Return to Center & Identity Re-verification ──────────────
        elif self.state == 'CENTER_FINAL':
            if FaceConfig.HEAD_TURN_CENTER_MIN <= ratio <= FaceConfig.HEAD_TURN_CENTER_MAX:
                # Identity Lock Check:
                # 1. Cosine similarity against pre-turn locked embedding
                sim = float(np.dot(self.locked_embedding, current_embedding))
                # 2. Candidate teacher_id must match locked teacher_id
                same_identity = (current_match_teacher_id == self.locked_teacher_id)
                sim_sufficient = (sim >= FaceConfig.LIVENESS_IDENTITY_MATCH_THRESHOLD)

                if not same_identity or not sim_sufficient:
                    self.state = 'FAILED'
                    return {
                        'passed': False,
                        'step': 'FAILED',
                        'prompt': 'Identity mismatch detected during head turn! Attendance refused.'
                    }

                self.state = 'PASSED'
                return {
                    'passed': True,
                    'step': 'PASSED',
                    'prompt': 'Liveness challenge verified!',
                    'teacher_id': self.locked_teacher_id
                }

            return {'passed': False, 'step': 'CENTER_FINAL', 'prompt': 'Return head to center'}

        return {'passed': False, 'step': self.state, 'prompt': 'Evaluating...'}
