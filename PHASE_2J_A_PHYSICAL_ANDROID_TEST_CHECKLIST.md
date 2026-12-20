# Phase 2J-A — Physical Android Device Validation Checklist

> [!IMPORTANT]
> **Target Release APK:** `E:\school attendance app\school-attendance-system\mobile_app\build\app\outputs\flutter-apk\app-release.apk`  
> **Purpose:** Physical Android hardware device validation for IndicPro Teacher Mobile Application.  
> **Rule:** Do NOT mark any test as PASS based solely on unit tests or code review. Every test must be physically executed on a real Android device.

---

## 1. Environment & Pre-requisites

- **Hardware:** Physical Android smartphone running Android 8.0 (API 26) or higher with an active back camera and LED flash.
- **Backend API:** IndicPro backend server accessible over HTTPS / network (e.g. `https://api.indicpro.com` or local network IP).
- **Test Accounts:**
  - **Active Teacher (School A):** Code `TCH-1001`, Password `Teacher123!Password`, School Code `NGAS-1001`
  - **Active Teacher (School B):** Code `TCH-B-2001`, Password `Teacher123!Password`, School Code `SCH-B-1002`
  - **Inactive Teacher:** Status set to `inactive` in database/mock store
  - **Inactive School:** Status set to `INACTIVE` in database/mock store

---

## 2. Comprehensive Physical Device Test Matrix

| Test ID | Test Scenario | Preconditions | Exact Execution Steps | Expected Result | Actual Result | Status | Screenshot / Evidence Required |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| **MOB-01** | **APK Installation** | Device with USB debugging or file transfer enabled. | 1. Transfer `app-release.apk` to Android device.<br>2. Tap APK file to install. | App installs successfully without package parsing or signature errors. | *Pending Execution* | **NOT EXECUTED** | Screenshot of app installed on app drawer / home screen. |
| **MOB-02** | **App Launch** | App installed on device. | 1. Tap IndicPro app icon.<br>2. Observe splash and landing screen. | App launches smoothly into login screen within 3 seconds. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Login screen after launch. |
| **MOB-03** | **Valid Teacher Login** | Active teacher credentials. API server reachable. | 1. Enter `TCH-1001` and password.<br>2. Tap **Login**. | Login succeeds. JWT stored securely. Redirects to Teacher Dashboard. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Dashboard after successful login. |
| **MOB-04** | **Invalid Login** | App on login screen. | 1. Enter `TCH-1001` and wrong password `WrongPass!`.<br>2. Tap **Login**. | Login fails. Display error dialog `"Invalid credentials"`. No session stored. | *Pending Execution* | **NOT EXECUTED** | Screenshot of invalid login error message dialog. |
| **MOB-05** | **Dashboard Loads Data** | User logged in as Teacher. | 1. View Dashboard stats after login. | Displays today's date, profile details, and current attendance status. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Dashboard showing loaded stats. |
| **MOB-06** | **School Code & Name Display** | User logged in. | 1. Inspect header/profile section on Dashboard. | Displays correct school code (e.g. `NGAS-1001`) and school name. | *Pending Execution* | **NOT EXECUTED** | Screenshot highlighting school name and code on header. |
| **MOB-07** | **Camera Permission Prompt** | First time opening scanner on fresh install. | 1. Tap **Scan QR** button on Dashboard. | Android system dialog requests Camera permission (`ALLOW`). | *Pending Execution* | **NOT EXECUTED** | Screenshot of Android OS Camera permission request pop-up. |
| **MOB-08** | **Camera Preview Initialization** | Camera permission granted. | 1. Grant camera permission.<br>2. Observe scanner screen. | Live camera viewfinder initializes smoothly without black screen or freeze. | *Pending Execution* | **NOT EXECUTED** | Photo of device showing live camera preview. |
| **MOB-09** | **QR Scanner Interface** | Viewfinder active. | 1. Verify UI elements on scanner screen. | Displays scan target overlay box, mode indicator (IN/OUT), torch button, and back button. | *Pending Execution* | **NOT EXECUTED** | Screenshot/photo of active QR scanner interface layout. |
| **MOB-10** | **QR Detection** | Live QR displayed on Desktop Admin portal. | 1. Point camera viewfinder at valid active QR. | Scanner detects QR pattern immediately (< 1 second) and triggers API call. | *Pending Execution* | **NOT EXECUTED** | Video/photo of scanning action detecting QR token. |
| **MOB-11** | **Torch ON/OFF Control** | Scanner active on device with LED flash. | 1. Tap Torch icon on scanner.<br>2. Tap again to turn off. | Device camera LED flash turns ON on first tap, and turns OFF on second tap. | *Pending Execution* | **NOT EXECUTED** | Photo of physical phone with camera flash lit up. |
| **MOB-12** | **Camera Switch (Back/Front)** | Scanner active on multi-camera device. | 1. Tap Camera Switch icon on scanner screen. | Toggles preview between rear camera and front-facing camera cleanly. | *Pending Execution* | **NOT EXECUTED** | Photos showing front camera preview vs rear camera preview. |
| **MOB-13** | **Valid Same-School IN Scan** | Teacher logged in (School A). Active IN QR generated on School A Desktop. | 1. Scan valid School A IN QR code. | Scan succeeds. API returns 200 OK. Confirmation message displayed. | *Pending Execution* | **NOT EXECUTED** | Screenshot of "Check-IN Successful" screen with status (ON_TIME/LATE_IN). |
| **MOB-14** | **IN Attendance Recorded** | Scan MOB-13 completed. | 1. Return to Dashboard.<br>2. Refresh dashboard. | Dashboard updates to reflect "Checked IN" timestamp and status. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Dashboard showing updated IN attendance status. |
| **MOB-15** | **Duplicate IN Scan Rejection** | Teacher already checked IN today. | 1. Scan another active IN QR code for today. | Scan rejected with 409 Conflict dialog: `"Already checked in for today"`. | *Pending Execution* | **NOT EXECUTED** | Screenshot of 409 "Already checked in" error dialog. |
| **MOB-16** | **Valid Same-School OUT Scan** | Teacher checked IN earlier today. Active OUT QR generated on School A Desktop. | 1. Scan valid School A OUT QR code. | Scan succeeds. API returns 200 OK. OUT time and status recorded. | *Pending Execution* | **NOT EXECUTED** | Screenshot of "Check-OUT Successful" confirmation screen. |
| **MOB-17** | **OUT Attendance Recorded** | Scan MOB-16 completed. | 1. Return to Dashboard.<br>2. Refresh dashboard. | Dashboard updates to show both IN and OUT check-in timestamps. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Dashboard displaying complete IN and OUT record. |
| **MOB-18** | **Duplicate OUT Scan Rejection** | Teacher already checked OUT today. | 1. Scan another active OUT QR code. | Scan rejected with 409 Conflict dialog: `"Already checked out for today"`. | *Pending Execution* | **NOT EXECUTED** | Screenshot of 409 "Already checked out" error dialog. |
| **MOB-19** | **OUT Without IN Rejection** | Fresh day/teacher with no IN record. Active OUT QR scanned. | 1. Scan OUT QR code without scanning IN first. | Scan rejected with 409 Conflict dialog: `"Check-in required before check-out"`. | *Pending Execution* | **NOT EXECUTED** | Screenshot of "Check-in required" error dialog. |
| **MOB-20** | **Expired QR Rejection** | QR token generated > 60 seconds ago on Desktop. | 1. Wait 70 seconds after QR creation.<br>2. Scan expired QR code. | Scan rejected with 400 Bad Request: `"QR code has expired. Please refresh QR"`. | *Pending Execution* | **NOT EXECUTED** | Screenshot of "QR Expired" error message dialog. |
| **MOB-21** | **Wrong-School QR Rejection** | Teacher logged into School A. Scan QR generated for School B. | 1. Generate IN QR on School B Desktop.<br>2. Scan with School A Teacher app. | Scan rejected with 403 Forbidden: `"QR code belongs to a different school"`. | *Pending Execution* | **NOT EXECUTED** | Screenshot of cross-school QR rejected error message. |
| **MOB-22** | **Inactive-School Behavior** | School A status set to `INACTIVE` on backend. | 1. Attempt login or scan with School A teacher. | Rejection dialog: `"Your school account is currently inactive. Please contact administrator."` | *Pending Execution* | **NOT EXECUTED** | Screenshot of Inactive School operational rejection dialog. |
| **MOB-23** | **Inactive-Teacher Behavior** | Teacher status set to `inactive` in database. | 1. Attempt login with inactive teacher credentials. | Rejection dialog: `"Account is inactive. Access denied."` (401 Unauthorized). | *Pending Execution* | **NOT EXECUTED** | Screenshot of Inactive Teacher account rejection dialog. |
| **MOB-24** | **JWT / Session Expiration** | Token expired or invalidated on backend. | 1. Simulate expired JWT.<br>2. Tap any dashboard API feature. | Automatically logs out user and redirects to Login screen with session expired notice. | *Pending Execution* | **NOT EXECUTED** | Screenshot of redirect to Login screen upon session expiration. |
| **MOB-25** | **User Logout** | User logged in on Dashboard. | 1. Tap **Logout** button in menu/profile.<br>2. Confirm logout prompt. | User logged out cleanly. Navigates back to Login screen. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Login screen after user logout. |
| **MOB-26** | **Secure Token Cleanup** | User logged out. | 1. Force kill and relaunch application.<br>2. Inspect stored credentials. | App opens on Login screen. No cached JWT or user session persists. | *Pending Execution* | **NOT EXECUTED** | Screenshot of fresh Login screen after relaunch. |
| **MOB-27** | **Re-login After Logout** | Logged out state. | 1. Re-enter valid credentials.<br>2. Tap **Login**. | Successful authentication and dashboard load. | *Pending Execution* | **NOT EXECUTED** | Screenshot of Dashboard after re-login. |

---

## 3. Physical Hardware Troubleshooting Guide

### 3.1 Black Camera Preview
- **Possible Root Cause:** Camera hardware resource held by another background app, or missing surface texture initialization.
- **Troubleshooting Steps:**
  1. Force stop all background apps using camera (WhatsApp, System Camera).
  2. Navigate to **Android Settings -> Apps -> IndicPro -> Permissions** and toggle Camera permission OFF and ON again.
  3. Restart the IndicPro mobile application.
  4. Ensure camera hardware availability via default system camera app.

### 3.2 Camera Error / Crash on Initialization
- **Possible Root Cause:** Unhandled CameraX / camera plugin lifecycle crash on specific vendor hardware (e.g. Xiaomi, Samsung Knox restrictions).
- **Troubleshooting Steps:**
  1. Verify device Android version is API 26 (Android 8.0) or higher.
  2. Clear app cache: **Android Settings -> Apps -> IndicPro -> Storage -> Clear Cache**.
  3. Ensure ProGuard/R8 rules in release build retain CameraX native symbols (`-keep class androidx.camera.** { *; }`).

### 3.3 Camera Permission Denied
- **Possible Root Cause:** User tapped "Don't allow" or "Block" during permission prompt.
- **Troubleshooting Steps:**
  1. Open **Android Settings -> Apps -> IndicPro -> Permissions -> Camera**.
  2. Select **"Allow only while using the app"**.
  3. Re-open IndicPro and tap **Scan QR**.

### 3.4 QR Code Not Detected
- **Possible Root Cause:** Low screen brightness on Desktop Admin monitor, camera focus lock, or dirty camera lens.
- **Troubleshooting Steps:**
  1. Increase monitor brightness on Desktop Admin portal displaying the QR.
  2. Clean physical phone camera lens.
  3. Ensure distance between phone camera and desktop screen is approximately 15–30 cm.
  4. Verify desktop screen resolution and ensure QR code is displayed cleanly without scaling distortion.

### 3.5 Torch Failure
- **Possible Root Cause:** Device hardware lacks a physical LED flash, or front camera is currently active (front cameras do not have LED flash).
- **Troubleshooting Steps:**
  1. Verify physical device hardware contains a rear camera LED flash.
  2. Ensure rear camera is selected (switch camera if front camera is active).
  3. Test system flashlight via Android quick settings pull-down menu to confirm hardware LED functionality.

### 3.6 Camera Switch Failure
- **Possible Root Cause:** Physical device has only one camera sensor or secondary camera access is restricted by OS policy.
- **Troubleshooting Steps:**
  1. Verify device possesses both front and rear cameras in hardware settings.
  2. Inspect logcat (`adb logcat *:E`) for camera ID selection errors.

### 3.7 Network / API Failure
- **Possible Root Cause:** Physical Android device not connected to network, self-signed SSL certificate untrusted, or incorrect backend URL configured.
- **Troubleshooting Steps:**
  1. Verify Android device Wi-Fi / cellular data is connected and active.
  2. Open Chrome browser on Android device and navigate to backend health check URL (`https://api.indicpro.com/api/health`).
  3. Ensure backend SSL certificate is valid and issued by a trusted CA.
  4. If testing against a local dev network server, ensure backend IP is bound to `0.0.0.0` and accessible over Wi-Fi network.

---

```
==================================================
PHASE 2J-A STATUS: READY FOR MANUAL EXECUTION
==================================================
```
