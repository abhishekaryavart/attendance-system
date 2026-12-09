# Dependency & Resource Policy — Lightweight Server + Feature-Rich Desktop Application

> **Effective:** Step 8H (Mandatory Owner Architecture Policy)  
> **Target Server Hardware:** `1 CPU`, `2 GB RAM`, `40 GB Storage` (`erp_backend/` on port `5001` + `erp_db`)  
> **Desktop Target:** Single unified executable (`dist/AttendanceSystem.exe` built from `desktop_app/`, executable size unrestricted)

---

## 1. Core Architectural Principle

IndicPro School ERP enforces a **Lightweight Server + Feature-Rich Desktop Application** split:

1. **ERP Backend (`erp_backend/`, `1 CPU / 2 GB RAM / 40 GB Disk`):**
   - Retains **100% of authoritative financial computation** (`Decimal` `NUMERIC(12,2)` precision), authentication, RBAC, tenant isolation, module/feature/subscription entitlement gating, concurrency/idempotency locks, immutable ledger persistence, input validation, and structured JSON document-data/reporting APIs.
   - Keeps memory footprint minimal, worker startup fast, and disk storage clean by **never** bundling PDF/report rendering engines, charting libraries, native C rendering toolkits, or desktop formatting fonts, and **never** generating temporary or per-invoice presentation PDFs on the server.
2. **Desktop Application (`desktop_app/`, Step 13+, executable size not constrained):**
   - Consumes authenticated, tenant-scoped JSON APIs (e.g., `GET /api/erp/billing/invoices/<invoice_id>/document-data` and `GET /api/erp/billing/reports/<report_name>`).
   - Executes all **safely offloadable rendering, formatting, charting, and presentation file generation locally**:
     - Client-side PDF invoice, receipt, report card, and admit card generation (including bundled Unicode fonts such as `DejaVuSans` for `\u20b9` INR and bilingual scripts).
     - Client-side Excel (`.xlsx`) workbook creation, styling, formulas, and bulk report exports.
     - Client-side rich report layout, tables, charts/visualizations, print dialogs, and print previews.
     - Safe client-side file pre-validation, thumbnailing, and format selection prior to upload.
   - **No Direct Database Access:** The desktop client must NEVER embed PostgreSQL drivers (`psycopg2`), DB URLs, credentials, or SQL queries.

> [!IMPORTANT]
> Any PDF, Excel workbook, or printable document generated locally by the desktop application from authorized backend APIs is a **presentation copy** of authoritative backend records and is **not inherently tamper-proof**. Authoritative verification always relies on backend invoice numbers, ledger hashes/records, and API state.

---

## 2. Backend Dependency Classification (`erp_backend`)

Inspected from live `erp_backend/requirements.txt` and `erp_backend/.venv`:

| Classification | Package & Version | Role / Justification | Server Policy |
| :--- | :--- | :--- | :--- |
| **Essential Server Runtime** | `Flask==3.1.3` (`>=3.1.0,<4.0.0`) | HTTP routing, request/response lifecycle, WSGI app | Keep minimal |
| **Essential Server Runtime** | `psycopg2-binary==2.9.13` (`>=2.9.9,<3.0.0`) | Parameterized PostgreSQL connectivity to `erp_db` & read-only legacy sync | Keep minimal |
| **Essential Server Runtime** | `PyJWT==2.15.1` (`>=2.8.0,<3.0.0`) | HS256 ERP access-token signing & verification | Keep minimal |
| **Essential Server Runtime** | `python-dotenv==1.2.4` (`>=1.0.0,<2.0.0`) | Environment configuration loading | Keep minimal |
| **Essential Server Runtime (Transitive)** | `Werkzeug`, `Jinja2`, `MarkupSafe`, `itsdangerous`, `click`, `blinker` | Required by `Flask` | Managed via `Flask` |
| **Essential Server Runtime (Linux Prod)** | `gunicorn` (`>=22.0.0,<24.0.0; sys_platform != "win32"`) | Bounded WSGI worker runner (`-w 2 -k gthread --threads 4`) | Keep bounded |
| **Scoped Server Runtime (Active Feature)** | `Pillow==13.0.0` | Mandatory server-side image magic-byte verification, decompression-bomb guard (`ERP_IMAGE_MAX_DECODED_PIXELS`), resize clamp, PNG transparency preservation, EXIF/GPS metadata stripping, and dimension (`image_width`/`image_height`) extraction for private student/guardian photos (Step 7) and school branding logos/signatures/stamps (Step 8I) | Retain for security validation only; never use for PDF/report rendering |
| **Scoped Server Runtime (Active Feature)** | `openpyxl==3.1.5` (+ `et_xmlfile==2.0.0`) | Server-side ingestion of uploaded bulk student `.xlsx` import batches & error exports (Step 7) | Retain while server `.xlsx` upload parsing is required; desktop handles future `.xlsx` report exports |
| **Development & Testing Only** | `pytest==9.2.0` (`pluggy`, `iniconfig`, `packaging`, `Pygments`, `colorama`) | Automated backend regression & concurrency verification | Dev/CI only; exclude from production runtime image if separated |
| **Removed from Server (`Step 8H`)** | `fpdf2==2.9.0`, `fonttools==4.69.1` (and `DejaVuSans*.ttf`) | Previously added in Step 8A for server PDF generation; uninstalled and removed from `erp_backend` | **Prohibited on server** — belongs exclusively in future Desktop Application (`Step 13`) |
| **Future Desktop-Only Dependencies (`Step 13`)** | `fpdf2` / `reportlab`, `fonttools` / bundled TTF fonts, charting UI libs (`matplotlib` / Qt Charts), `openpyxl` report stylers, desktop packaging libs | Invoice/receipt/admit-card PDF generation, Excel styling, dashboard charts, print pipeline | Bundle inside `desktop_app/` -> `dist/AttendanceSystem.exe` |
| **Candidates for Safe Future Evaluation** | Server-side `openpyxl` export convenience | If desktop handles 100% of `.xlsx` generation + CSV/JSON upload normalization later, evaluate limiting server ingestion to lightweight CSV/JSON | Do not remove blindly while Step 7 `.xlsx` import tests rely on it |

---

## 3. Prohibited Server Dependencies & Practices

- **Prohibited on Server:** `fpdf2`, `PyFPDF`, `reportlab`, `weasyprint`, `cairo`, `pango`, `matplotlib`, `seaborn`, `pandas`, Chromium/Playwright headless browsers, LibreOffice conversions, or bundled presentation TTF font suites.
- **No Server-Side Invoice PDF Auto-Storage:** Issuing single or bulk invoices keeps `fee_invoices.pdf_file_id = NULL`, creates zero files under `ERP_STORAGE_ROOT`, and writes zero `files` rows. `pdf_file_id` stays nullable in Migration `017` solely as optional metadata for future explicitly authorized archival.
- **Document-Data Authorization Contract:** Serving invoice data for desktop rendering (`GET /api/erp/billing/invoices/<invoice_id>/document-data`) enforces identical security controls to file downloads (`@require_erp_auth`, school ownership, active account check, `@require_permissions("billing:invoices:pdf")`, `ERP` subscription, `BILLING` module, and `BILLING.PDF_INVOICE` feature flag), while excluding medical PHI and restricted government identifiers (`PEN`, `APAAR`).


---

## 4. Permanent Rule — Manual Payment Recording Only (Step 9+)

IndicPro School ERP records payments that have already been received by the school through external means. It does not process, initiate, verify, or settle payments.

### Prohibited Server Dependencies (Payment Category)

The following packages and services must **never** appear in `erp_backend/requirements.txt`, `desktop_app/`, or `mobile_app/`:

| Prohibited | Reason |
| :--- | :--- |
| `razorpay`, `phonepesdk`, `cashfree-sdk`, `stripe`, `paytm` | Payment gateway SDKs |
| Any UPI payment API or banking SDK | No gateway integration permitted |
| Any webhook-receiving framework for payment events | No automatic payment verification |
| Any package that stores merchant API keys or gateway secrets | Prohibited |

### Payment Mode Columns are Recording Fields Only

`payments.payment_mode` (`CASH`, `UPI`, `CHEQUE`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER`) is a human-entered classification of an already-received payment. It does not trigger any external API call. `ONLINE_GATEWAY` remains in the DB `CHECK` constraint solely for `007` rollback compatibility and is rejected at both the database layer (`trg_reject_new_online_gateway` in frozen Migration `019`) and the service layer.

### Attendance QR ≠ Payment QR

`POST /api/qr/generate` on `port 5000` (attendance backend) generates rotating 60-second attendance tokens. This is completely separate from payment recording and must remain unchanged.

### Step 9B Resource & Dependency Audit

Verified at Step 9B.8 (`erp_backend/requirements.txt` & `requirements-dev.txt`): zero payment gateway SDKs (`razorpay`, `phonepesdk`, `cashfree-sdk`, `stripe`, `paytm`) and zero server-side PDF/font dependencies (`fpdf2`, `reportlab`, `fonttools`, `weasyprint`) exist; `158/158` backend tests and `7,432/7,432` protected file hashes pass within the `1 CPU / 2 GB RAM / 40 GB Disk` policy.

### Step 9C Resource & Dependency Audit

Verified at Step 9C.6/9C.6H (`requirements.txt` unchanged): zero gateway SDKs or server PDF/font packages added; payment queries use bounded pools (`minconn=1`, `maxconn=3`), bounded pagination (`50`/`100`), single-roundtrip allocation batching (no N+1), `0.083–0.129 ms` local `EXPLAIN (ANALYZE, BUFFERS)` index scans (`idx_fee_invoices_due_date`, `idx_payments_school_paid_at`, `25 kB` sort memory), and date/session filter pairing guidance for high-scale substring searches without unapproved Migration `020` indexes (`240/240` backend PASS, `7,432/7,432` protected hashes matched).
