# Database Architecture & Supabase Connection Guide

## Overview

The **School Teacher Attendance System** utilizes **Supabase PostgreSQL** as its primary database. The system adheres to a strict server-mediated architecture:

```text
Flutter Mobile App  ──┐
                      ├──> Flask REST API (Service Role Key) ──> Supabase PostgreSQL
Desktop Admin App ───┘
```

- **Client Isolation**: Client applications (Flutter Mobile & Desktop Admin) **never** connect directly to Supabase tables.
- **Service Role Connection**: The Flask REST API backend manages database connections using the Supabase `service_role` key.
- **Row Level Security (RLS)**: RLS is enforced across all tables, denying direct public / client read/write operations.

---

## Online Supabase Setup Guide

### 1. Project Initialization
1. Sign in to [Supabase Dashboard](https://supabase.com/dashboard).
2. Click **New Project**, specify Project Name (e.g. `school-attendance-prod`), database password, and choose your preferred region (e.g. `ap-south-1` for India).
3. Wait for project provisioning to complete.

### 2. Environment Variables Configuration
Retrieve credentials from **Project Settings -> API** in Supabase:
- `Project URL` → `SUPABASE_URL`
- `service_role` (Secret Key) → `SUPABASE_SERVICE_ROLE_KEY`
- Database Connection String (Direct/Pooler) → `DATABASE_URL`

Update `backend/.env` (DO NOT commit `.env` to Git):
```env
SUPABASE_URL=https://<your-project-id>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>
DATABASE_URL=postgresql://postgres:<password>@db.<your-project-id>.supabase.co:5432/postgres
```

### 3. Database Schema Deployment Sequence
In the Supabase Dashboard, open **SQL Editor** and run scripts in the following order:

1. **Schema Creation**: Copy and run `database/schema.sql`
   - Creates extensions (`uuid-ossp`, `pgcrypto`)
   - Creates tables (`admin_users`, `teachers`, `qr_sessions`, `attendance`, `school_settings`, `audit_logs`)
   - Sets foreign keys (`attendance.teacher_id -> teachers.id ON DELETE RESTRICT`)
   - Configures triggers and performance indexes.

2. **Row Level Security (RLS)**: Copy and run `database/policies.sql`
   - Enables RLS on all 6 tables.
   - Denies `anon`, `authenticated`, and `public` access.
   - Grants full access exclusively to `service_role`.

3. **Development/Production Seed Data**: Copy and run `database/seed.sql`
   - Inserts initial school settings (`08:50` early in, `09:00` start, `09:10` late, `16:00` end, `15:50` early out, `Asia/Kolkata` timezone).
   - Inserts initial dev admin (`admin_dev`) and sample teachers (`TCH-1001`, `TCH-1002`).

> **NOTE ON `database/functions.sql`**:
> `database/functions.sql` contains stored procedures (e.g. `mark_absent_teachers_for_date`) intended for future background job scheduling (Step 16+). It is **not** required for baseline schema execution.

---

## Service Layer Architecture (`services/supabase_service.py`)

- **Client Singleton**: The Supabase client is lazily instantiated and cached to avoid per-request overhead.
- **Error Safeguards**: If credentials are missing or placeholder values are detected, the service fails gracefully without crashing Flask, falling back to safe local mock handling.
- **Sanitized Diagnostics**: Connection testing returns standardized JSON status codes without exposing raw connection strings or secret keys.

---

## Testing Database Connectivity

The backend exposes a protected, read-only diagnostic endpoint:

`GET /api/db/health`

### Expected Responses

1. **Successful Connection** (`HTTP 200 OK`):
   ```json
   {
     "status": "ok",
     "database": "connected"
   }
   ```

2. **Configuration Missing** (`HTTP 503 Service Unavailable`):
   ```json
   {
     "status": "error",
     "database": "not_configured"
   }
   ```

3. **Connection Failure / Database Down** (`HTTP 503 Service Unavailable`):
   ```json
   {
     "status": "error",
     "database": "unavailable"
   }
   ```

---

## Security Best Practices

1. **Secret Isolation**: `SUPABASE_SERVICE_ROLE_KEY` remains strictly on the server side. Never place it in Flutter or frontend code.
2. **Read-Only Health Check**: `GET /api/db/health` executes a lightweight read query on `school_settings` (selecting `id` with `limit 1`), preventing data mutations during diagnostics.
3. **No Secret Leakage**: Exceptions captured by error handlers log stack traces internally and omit sensitive credentials from client HTTP responses.
