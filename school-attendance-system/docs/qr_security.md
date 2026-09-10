# Dynamic QR Code Generation & Security Model

## Overview

The **School Teacher Attendance System** features a short-lived dynamic QR code mechanism designed to prevent replay attacks, static image sharing, and attendance fraud.

```
Desktop/Admin Portal ──> POST /api/qr/generate ──> Dynamic Raw Token (60s Expiry)
                                                            │
                                        DB Stores SHA-256(Raw Token) Only
                                                            │
Teacher Mobile App  ──> Scans Displayed QR ───────> Validates Token in Step 6
```

---

## 1. QR Generation Architecture

- **Admin Restricted**: Only authenticated Administrators and Staff can generate QR sessions (`POST /api/qr/generate`).
- **Supported Modes**: `IN` (Check-In) and `OUT` (Check-Out).
- **Single Active Session**: Generating a new `IN` QR session automatically deactivates any existing `IN` QR session. `IN` and `OUT` sessions operate independently.

---

## 2. Cryptographic Token Security

- **Randomness**: Generated via Python's `secrets.token_urlsafe(32)` (cryptographically strong pseudo-random number generator).
- **Zero Raw Storage**: The raw token is **never stored** in PostgreSQL or Supabase.
- **Hashed Persistence**: Only `token_hash = SHA256(raw_token)` is saved in the `qr_sessions` table.
- **Log Hygiene**: Raw tokens and token hashes are strictly excluded from server logs, audit logs, and client error responses.

---

## 3. Server-Side 60-Second Expiration

- **Strict Expiration**: Every QR session expires exactly **60 seconds** after creation (`expires_at = issued_at + 60s`).
- **Server UTC Authority**: Expiration calculations rely exclusively on UTC server time (`datetime.now(timezone.utc)`). Client system clocks are not trusted.
- **Validation**: Any token check where `current_server_time >= expires_at` or `is_active == false` is immediately rejected.

---

## 4. Replay Attack Protection

1. **Short Lifetime**: 60-second window drastically restricts the time window for photo/screenshot sharing.
2. **One-Time Deactivation**: Superseded when new QR sessions are generated.
3. **Database Hash Verification**: Step 6 will verify that the token hash exists, is active, and is unexpired prior to recording attendance.

---

## 5. API Endpoints Reference

### `POST /api/qr/generate`

- **Headers**: `Authorization: Bearer <admin_token>`
- **Body Payload**:
  ```json
  {
    "mode": "IN"
  }
  ```
- **Response** (`HTTP 200 OK`):
  ```json
  {
    "session_id": "55555555-5555-5555-5555-555555555555",
    "mode": "IN",
    "token": "4K9fXm_Q-8L1aZp9xW2v0mK3jR7tY8uV",
    "issued_at": "2026-09-04T04:15:00.000000+00:00",
    "expires_at": "2026-09-04T04:16:00.000000+00:00",
    "expires_in": 60
  }
  ```

### `GET /api/qr/current?mode=IN`

- **Headers**: `Authorization: Bearer <admin_token>`
- **Response** (`HTTP 200 OK`):
  ```json
  {
    "active": true,
    "session_id": "55555555-5555-5555-5555-555555555555",
    "mode": "IN",
    "issued_at": "2026-09-04T04:15:00.000000+00:00",
    "expires_at": "2026-09-04T04:16:00.000000+00:00",
    "expires_in": 42
  }
  ```
  *(Note: Does NOT expose `raw_token` or `token_hash`)*.

---

## 6. Audit Logging (`audit_logs`)

All QR generation events insert an entry into `audit_logs`:
- **Action**: `QR_GENERATED`
- **Details Recorded**: `{"mode": "IN", "qr_session_id": "..."}`
- **Omitted Data**: Raw token, SHA-256 token hash, admin credentials.
