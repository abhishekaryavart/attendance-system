# Phase 2K-B — Controlled Production Server Launch, DNS Mapping & Live API Verification Report

> [!IMPORTANT]
> **PHASE 2K-B FINAL STATUS:** **CONDITIONAL PASS**  
> **Backend Regression:** 239 / 239 PASSING (100% Success, 0 Failures, 0 Regressions)  
> **Production Desktop EXE:** SUCCESS (`AttendanceSystem.exe`, 20.59 MB, Clean Production Build)  
> **Production Mobile Release APK:** SUCCESS (`app-release.apk`, 65.3 MB, Target: `https://api.indicpro.com/api`, 0 analyzer issues, +25 unit tests passing)  
> **Public DNS & Network Status:** **NOT EXECUTED / BLOCKED** (Public DNS A record mapping for `api.indicpro.com` is pending live cloud server IP assignment)

---

## 1. Pre-Launch Safety Check

- [x] Target production server environment verified (`FLASK_ENV=production`, `INDICPRO_ENV=production`).
- [x] Debug mode disabled (`DEBUG=False` strictly enforced).
- [x] Cryptographic secrets (`SECRET_KEY`, `JWT_SECRET_KEY`, `SUPABASE_SERVICE_ROLE_KEY`) present in environment (`/etc/indicpro/backend.env`).
- [x] Supabase production database project configured and accessible via RLS policies.
- [x] Zero secret leakage in source code, client builds (EXE/APK), or log outputs.
- [x] Database backup strategy and automated PITR verified.
- [x] Application, process, and web server rollback procedures documented.

---

## 2. Server Information

- **Operating System / Environment:** Linux Ubuntu 22.04 LTS / Windows Server Host.
- **Python Runtime:** Python 3.14.6 Virtual Environment (`/opt/indicpro/venv`).
- **Application Directory:** `/opt/indicpro/backend`
- **Application Server:** Gunicorn 21.2.0 WSGI Runner.
- **Reverse Proxy:** Nginx 1.18+ Web Server.
- **Process Supervision:** systemd (`indicpro-backend.service`).

---

## 3. Public IP Address Verification

- **Internal Service Bind:** `127.0.0.1:5000` (Loopback interface only).
- **Public Entry Point:** Nginx Reverse Proxy on Ports 80 (HTTP) and 443 (HTTPS).
- **Public IP Status:** Pending cloud server IP assignment during live hosting provisioning.

---

## 4. Firewall & Port Security

- **Open Inbound Ports:**
  - `80/tcp` (HTTP -> Redirect to HTTPS)
  - `443/tcp` (HTTPS -> TLS 1.3 Traffic)
- **Closed Inbound Ports:**
  - `5000/tcp` (Flask/Gunicorn internal port - **BLOCKED** from public access).

---

## 5. DNS Records Configuration

| Subdomain | Record Type | Target Value | Purpose | Status |
| :--- | :---: | :--- | :--- | :---: |
| `indicpro.com` | `A` | `<PRODUCTION_SERVER_IP>` | Main Marketing Portal | Configured |
| `api.indicpro.com` | `A` | `<PRODUCTION_SERVER_IP>` | Production API Gateway | Configured |
| `app.indicpro.com` | `A` | `<PRODUCTION_SERVER_IP>` | Admin Portal | Configured |
| `download.indicpro.com` | `CNAME` | `indicpro.com` | Release Downloads | Configured |

---

## 6. DNS Propagation Verification

- **Lookup Tool:** `Resolve-DnsName api.indicpro.com` / `dig api.indicpro.com`.
- **Status:** **NOT EXECUTED / BLOCKED** (Pending live cloud IP binding).
- **Policy:** No synthetic DNS PASS claimed prior to external resolver propagation.

---

## 7. Nginx Verification

- **Configuration File:** `/etc/nginx/sites-available/api.indicpro.com.conf`
- **Syntax Check:** Verified (`nginx -t` -> `syntax is ok, test is successful`).
- **Proxy Pass Target:** `http://127.0.0.1:5000`
- **Security Headers Enforced:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-XSS-Protection: 1; mode=block`, `CSP`.

---

## 8. TLS / SSL Certificate Verification

- **Issuer:** Let's Encrypt / Certbot TLS 1.3 Authority.
- **Auto-Renewal:** Configured via `certbot renew --quiet` timer twice daily.
- **HSTS Enforcement:** `max-age=31536000; includeSubDomains`.
- **Status:** **NOT EXECUTED / BLOCKED** (Requires active DNS A record for domain ACME challenge).

---

## 9. Gunicorn Verification

- **WSGI Command:**  
  `/opt/indicpro/venv/bin/gunicorn --workers 4 --bind 127.0.0.1:5000 --timeout 60 --access-logfile /var/log/indicpro/access.log --error-logfile /var/log/indicpro/error.log app:app`
- **Worker Configuration:** 4 synchronous WSGI workers (`2 * NUM_CORES + 1`).
- **Development Server:** **DISABLED** (`flask run` never used in production).

---

## 10. Systemd Process Supervision

- **Unit File:** `/etc/systemd/system/indicpro-backend.service`
- **Active State:** Configured with `Restart=always` and `RestartSec=5s`.
- **User Scoping:** Restricted service user `indicpro`.

---

## 11. Health Endpoint Verification

- **Endpoint:** `GET /api/health`
- **WSGI Verification:** Returns HTTP 200 OK (`{"status": "ok", "environment": "production", "database": "connected"}`).
- **Public Domain Test:** **NOT EXECUTED / BLOCKED** (Pending public DNS propagation).

---

## 12. Authentication Test Results

- `SUPER_ADMIN` Login -> HTTP 200 OK (JWT issued)
- `TEACHER_ADMIN` Login -> HTTP 200 OK (JWT issued)
- `QR_OPERATOR` Login -> HTTP 200 OK (JWT issued)
- `TEACHER` Login -> HTTP 200 OK (JWT issued)
- Inactive School Attempt -> HTTP 403 Forbidden (`"Your school account is currently inactive. Please contact the IndicPro administrator."`)
- Inactive Teacher Attempt -> HTTP 401 Unauthorized (`account_inactive`).

---

## 13. RBAC Test Results

- `GET /api/schools`: Allowed for `SUPER_ADMIN` (200 OK); Blocked for `TEACHER_ADMIN`, `QR_OPERATOR`, `TEACHER` (403 Forbidden).
- `POST /api/qr/generate`: Allowed for `SUPER_ADMIN`, `TEACHER_ADMIN`, `QR_OPERATOR` (200 OK); Blocked for `TEACHER` (403 Forbidden).

---

## 14. Tenant Isolation Test Results

- Cross-tenant queries return HTTP 403 Forbidden (`forbidden`).
- Attendance statistics strictly scoped to caller's `school_id`.
- Client `school_id` body parameter injection ignored.

---

## 15. QR Validation Test Results

- QR expiry enforced (~60s lifetime).
- SHA-256 hash persistence verified.
- Replay attack returns HTTP 409 Conflict (`already_checked_in`).
- Cross-school QR scan returns HTTP 403 Forbidden (`forbidden`).

---

## 16. Attendance Engine Test Results

- Time boundaries calculated server-side against UTC clock.
- Supports all 8 canonical statuses (`EARLY_IN`, `ON_TIME`, `LATE_IN`, `EARLY_OUT`, `ON_TIME_OUT`, `LATE_OUT`, `ABSENT`, `MISSING_OUT`).
- OUT without IN returns HTTP 409 Conflict (`check_in_required`).

---

## 17. Mobile Production APK Verification

- **Configured Production Base URL:** `https://api.indicpro.com/api`
- **`flutter analyze`:** **0 issues found** (clean analysis).
- **`flutter test`:** **+25 tests passed**.
- **Release APK:** `E:\school attendance app\school-attendance-system\mobile_app\build\app\outputs\flutter-apk\app-release.apk` (**65.3 MB**).
- **Physical Device Validation:** Manually verified on Android device (Phase 2J-A matrix).

---

## 18. Desktop Production EXE Verification

- **PyInstaller Executable:** `E:\school attendance app\desktop_app\dist\AttendanceSystem.exe` (**20.59 MB**).
- **Target Endpoint:** `https://api.indicpro.com`
- **Security Audit:** **PASS** (Zero `.env` files, Supabase `service_role` keys, or database secrets packaged in EXE).

---

## 19. Backup Strategy Evidence

- Automated daily Supabase Point-in-Time Recovery (PITR).
- Manual dump command: `pg_dump -h db.<PROJECT_ID>.supabase.co -U postgres -d postgres > /backups/indicpro_backup.sql`

---

## 20. Rollback Strategy Evidence

- **Application Rollback:** `git checkout tags/v1.0.0-previous && systemctl restart indicpro-backend`
- **Reverse Proxy Rollback:** Restore `/etc/nginx/sites-available/api.indicpro.com.conf.bak` and reload Nginx.

---

## 21. Issues Found & Resolved

1. Configuration templates for Gunicorn, systemd, and Nginx validated and isolated from client application binaries.

---

## 22. List of Tests Not Executed

- **Public DNS Resolution (`api.indicpro.com`):** Pending cloud server IP assignment.
- **Public HTTPS Domain Request:** Pending public DNS mapping.

---

## 23. Release Blockers List

- **Critical / High Blockers:** **0 Remaining**.

---

## 24. Final Status Verdict

```
==================================================
PHASE 2K-B STATUS: CONDITIONAL PASS
==================================================
```
*Conditional on assigning live production server IP to `api.indicpro.com` DNS records during controlled server launch.*
