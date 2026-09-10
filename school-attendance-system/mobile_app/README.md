# School Teacher Attendance — Flutter Mobile Client

## Overview

The **School Teacher Attendance Mobile App** is a Flutter/Dart application supporting both **Android** and **iOS** from a single codebase.

It serves as the mobile interface for teachers to perform secure QR-based check-in and check-out attendance and view their attendance history.

---

## Application Identity

- **Application Name**: School Teacher Attendance
- **Package Identifier**: `com.school.teacherattendance`
- **Target Platforms**: Android, iOS

---

## System Architecture

```text
Teacher Mobile App (mobile_app)
        ↓ (HTTP REST / JSON / Bearer JWT)
   Flask REST API (backend)
        ↓
Supabase PostgreSQL (database)
```

> **SECURITY GUARANTEES**:
> - The mobile application NEVER connects directly to Supabase.
> - Plaintext passwords, raw JWT tokens, and scanned QR tokens are NEVER logged or written to persistent storage.
> - Attendance status calculations (`ON_TIME`, `LATE_IN`, `EARLY_OUT`, etc.) are computed **EXCLUSIVELY** by the Flask API server.
> - Teacher ID, attendance date, and timestamps are **NEVER** generated or submitted by the mobile client. Server time is the single source of truth.

---

## Attendance Scan Flow

```text
Login (AuthService saves Bearer JWT)
  ↓
Teacher Dashboard (GET /api/attendance/today)
  ↓
Tap MARK IN / MARK OUT (opens QrScannerScreen)
  ↓
Camera Scans Dynamic QR Code (mobile_scanner)
  ↓
POST /api/attendance/scan (Payload: {"token": "SCANNED_QR_TOKEN"})
  ↓
Flask Backend Validates QR Hash + Teacher JWT + Server Expiration
  ↓
Attendance Record Created / Updated in Supabase
  ↓
AttendanceResultScreen Displays Server Response & Status
  ↓
Dashboard Auto-Refreshes (GET /api/attendance/today)
```

---

## Attendance History

Teachers can view their personal attendance history via `GET /api/attendance/history`.

- **Security**: Teacher identity is derived strictly from the authenticated JWT token.
- **Filters**: Supports month filtering (e.g. `YYYY-MM`).
- **Pagination**: Supports server-driven pagination (`page`, `limit`, `total`, `total_pages`).
- **Status Display**: Renders server-calculated statuses using `StatusBadge` (`EARLY_IN`, `ON_TIME`, `LATE_IN`, `ABSENT`, `EARLY_OUT`, `ON_TIME_OUT`, `LATE_OUT`, `MISSING_OUT`).
- **Null Safety**: Gracefully formats missing timestamps as `Not Marked`.
- **UI State Handling**: Features pull-to-refresh (`RefreshIndicator`), loading indicator, empty state banner, and network error retry buttons.

---

## API Endpoints Used

| Method | Endpoint | Description | Headers |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/auth/login` | Teacher authentication (Payload: `{"teacher_code": "...", "password": "..."}`) | `Content-Type: application/json` |
| `GET` | `/api/auth/me` | Validates session token and returns active profile | `Authorization: Bearer <JWT>` |
| `GET` | `/api/attendance/today` | Fetches authenticated teacher's today attendance status | `Authorization: Bearer <JWT>` |
| `POST` | `/api/attendance/scan` | Submits scanned QR token for server-side validation & record creation | `Authorization: Bearer <JWT>` |
| `GET` | `/api/attendance/history` | Fetches authenticated teacher's attendance history with pagination & filters | `Authorization: Bearer <JWT>` |

---

## Real Android Device Testing Instructions

To test camera scanning and API submission on a physical Android device:

1. **Connect Device**: Plug Android phone into PC via USB cable.
2. **Enable USB Debugging**: Open `Settings -> System -> Developer options` and enable **USB debugging**.
3. **Verify Device**:
   ```bash
   flutter devices
   ```
4. **Run Mobile App**:
   ```bash
   cd mobile_app
   flutter run
   ```
5. **Login as Teacher**: Login with teacher credentials (e.g. `TCH-1001` / `DevTeacherPass123!`).
6. **Open History Screen**: Tap `Attendance History` on the Teacher Dashboard to view your history logs.
7. **Open Scanner**: Tap `MARK IN` or `MARK OUT` on the Teacher Dashboard.
8. **Grant Permission**: Allow camera permission when prompted by Android OS.
9. **Scan Desktop QR**: Point camera at the desktop application's generated dynamic QR code.
10. **Verification**: Confirm scanner captures the QR, calls `POST /api/attendance/scan`, displays the `AttendanceResultScreen` with server status (`ON_TIME`), and returns to Dashboard showing refreshed state.

---

## Directory Structure

```text
mobile_app/
│
├── android/              # Android native runner configuration
├── ios/                  # iOS native runner configuration
├── lib/
│   ├── main.dart         # Entry point & session check (AuthCheckScreen)
│   │
│   ├── screens/          # Application screens
│   │   ├── login_screen.dart
│   │   ├── dashboard_screen.dart
│   │   ├── qr_scanner_screen.dart
│   │   ├── attendance_result_screen.dart
│   │   └── attendance_history_screen.dart
│   │
│   ├── services/         # Infrastructure & API communication services
│   │   ├── api_service.dart
│   │   ├── auth_service.dart
│   │   ├── attendance_service.dart
│   │   └── qr_service.dart
│   │
│   ├── models/           # Data models (Sensitive password fields omitted)
│   │   ├── teacher.dart
│   │   └── attendance.dart
│   │
│   ├── widgets/          # Reusable UI components
│   │   ├── app_button.dart
│   │   ├── status_badge.dart
│   │   └── attendance_card.dart
│   │
│   └── utils/            # Configuration constants and validators
│       ├── constants.dart
│       └── validators.dart
│
├── assets/
│   ├── images/
│   └── icons/
│
├── test/                 # Automated unit and widget tests
│   ├── widget_test.dart
│   └── unit_test.dart
├── pubspec.yaml          # Flutter package dependencies and metadata
└── README.md
```

---

## Development & Testing Commands

### Install Dependencies
```bash
flutter pub get
```

### Static Analysis
```bash
flutter analyze
```

### Run Test Suite
```bash
flutter test
```

### Build Debug APK (Android)
```bash
flutter build apk --debug
```
