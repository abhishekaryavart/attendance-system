"""
desktop_app/face/memory_cache.py — In-Memory RAM Storage for Biometric Embeddings.

CRITICAL SECURITY RULES:
- Embeddings reside EXCLUSIVELY in process RAM.
- NEVER written to disk (no cache files, no sqlite, no temp files).
- NEVER placed in Flask session cookies (avoids 4KB cookie limit and client exposure).
- NEVER stored in browser localStorage or sessionStorage.
- Wiped completely on user logout or application exit.
"""
import requests
import numpy as np
from desktop_app.face.config import FaceConfig


class FaceMemoryCache:
    _cache = {}        # school_id -> list of {'teacher_id', 'teacher_code', 'name', 'embedding'}
    _last_error = {}   # school_id -> error string if any
    _loaded = {}       # school_id -> bool

    @classmethod
    def load_embeddings(cls, school_id, token, api_base_url):
        """
        Loads embeddings into process RAM when /face is visited.
        Parses either 'embeddings' or 'data' key from backend response.
        If 0 embeddings are returned, records an explicit error so /face page shows clear message.
        """
        if not school_id or not token:
            err = "Session missing school_id or authentication token"
            cls._last_error[school_id] = err
            return 0, err

        cls._last_error[school_id] = None
        headers = {'Authorization': f'Bearer {token}'}

        try:
            resp = requests.get(f"{api_base_url}/api/face/embeddings", headers=headers, timeout=12)
            if resp.status_code == 200:
                payload = resp.json() or {}
                # Backend contract support: check 'data' or 'embeddings'
                raw_list = payload.get('data') or payload.get('embeddings') or []

                records = []
                for item in raw_list:
                    emb = item.get('embedding') or item.get('face_vector')
                    if emb and len(emb) == 128:
                        records.append({
                            'teacher_id': item['teacher_id'],
                            'teacher_code': item.get('teacher_code', '—'),
                            'name': item.get('name') or item.get('teacher_name') or 'Unknown',
                            'embedding': np.asarray(emb, dtype=np.float32)
                        })

                cls._cache[school_id] = records
                cls._loaded[school_id] = True

                if len(records) == 0:
                    cls._last_error[school_id] = (
                        "No registered face biometric embeddings found for this school. "
                        "Please enroll teachers first in the Teachers Directory before using Face Attendance."
                    )
                return len(records), cls._last_error[school_id]

            elif resp.status_code == 401:
                err = "Session expired or unauthorized. Please re-login."
                cls._last_error[school_id] = err
                return 0, err
            elif resp.status_code == 503:
                err = "Backend face service currently unavailable on server."
                cls._last_error[school_id] = err
                return 0, err
            else:
                err = f"Failed to fetch face embeddings (Server HTTP {resp.status_code})"
                cls._last_error[school_id] = err
                return 0, err

        except Exception as e:
            err = f"Backend connection error while loading face embeddings: {str(e)}"
            cls._last_error[school_id] = err
            return 0, err

    @classmethod
    def get_status(cls, school_id):
        """Returns the in-memory cache status for rendering on /face template."""
        records = cls._cache.get(school_id, [])
        return {
            'loaded': cls._loaded.get(school_id, False),
            'count': len(records),
            'has_embeddings': len(records) > 0,
            'last_error': cls._last_error.get(school_id)
        }

    @classmethod
    def clear(cls, school_id=None):
        """Wipes cached biometric vectors from process memory."""
        if school_id:
            cls._cache.pop(school_id, None)
            cls._last_error.pop(school_id, None)
            cls._loaded.pop(school_id, None)
        else:
            cls._cache.clear()
            cls._last_error.clear()
            cls._loaded.clear()

    @classmethod
    def match(cls, school_id, probe_embedding):
        """
        Performs local cosine similarity matching in RAM against cached school embeddings.
        Applies:
        1. Low score check (< COSINE_MATCH_THRESHOLD) -> "QR use karein"
        2. Ambiguity check ((top1 - top2) < AMBIGUITY_DELTA) -> "QR use karein"
        3. Match confirmation -> returns teacher_id, teacher_code, name, score
        """
        records = cls._cache.get(school_id, [])
        if not records:
            err = cls._last_error.get(school_id) or "No face data loaded in memory. Please click Sync Biometrics."
            return {'status': 'empty_cache', 'message': err}

        probe = np.asarray(probe_embedding, dtype=np.float32)
        scores = []
        for rec in records:
            # Vectors are L2 normalized, so cosine similarity is the dot product
            sim = float(np.dot(probe, rec['embedding']))
            scores.append((sim, rec))

        scores.sort(key=lambda x: x[0], reverse=True)
        top1_score, top1_rec = scores[0]

        # 1. Low Score Check
        if top1_score < FaceConfig.COSINE_MATCH_THRESHOLD:
            return {
                'status': 'low_score',
                'score': round(top1_score, 4),
                'message': 'Chehra spasht nahi hai. Kripya QR Code use karein.'
            }

        # 2. Ambiguity Guard: Reject if Top-1 and Top-2 candidates are too close
        if len(scores) > 1:
            top2_score, top2_rec = scores[1]
            if (top1_score - top2_score) < FaceConfig.AMBIGUITY_DELTA:
                return {
                    'status': 'ambiguous',
                    'top1_score': round(top1_score, 4),
                    'top2_score': round(top2_score, 4),
                    'message': 'Multiple match candidates detected. Kripya QR Code use karein.'
                }

        # 3. Confident Match
        return {
            'status': 'matched',
            'teacher_id': top1_rec['teacher_id'],
            'teacher_code': top1_rec['teacher_code'],
            'name': top1_rec['name'],
            'score': round(top1_score, 4)
        }
