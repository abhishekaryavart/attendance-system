# Attendance Rules & Status Calculation Specification

## Overview

The **School Teacher Attendance System** dynamically calculates check-in (`in_status`) and check-out (`out_status`) attendance statuses based on server timestamps, configurable timing thresholds in `school_settings`, and the configured school timezone.

---

## 1. Configurable School Settings (`school_settings`)

All boundary thresholds are dynamically read from the `school_settings` database configuration:

| Setting Parameter | Default Value | Description |
| :--- | :--- | :--- |
| `early_in_before` | `08:50:00` | Check-in timestamp before this time is marked `EARLY_IN`. |
| `school_start_time` | `09:00:00` | Official school start time. |
| `late_after` | `09:10:00` | Check-in timestamp after this time is marked `LATE_IN`. |
| `early_out_before` | `15:50:00` | Check-out timestamp before this time is marked `EARLY_OUT`. |
| `school_end_time` | `16:00:00` | Official school end time. |
| `timezone` | `Asia/Kolkata` | Primary timezone used to calculate school-local time of day. |

---

## 2. Attendance IN Status Rules

When a teacher completes a check-in scan, the server UTC timestamp is converted into school-local time (`HH:MM:SS`) and evaluated:

```
                  early_in_before            late_after
                         │                       │
     EARLY_IN            │       ON_TIME         │        LATE_IN
                         │                       │
 ────────────────────────┴───────────────────────┴─────────────────────────►
```

### Business Logic Rule

```python
if in_time_local < early_in_before:
    in_status = "EARLY_IN"
elif in_time_local <= late_after:
    in_status = "ON_TIME"
else:
    in_status = "LATE_IN"
```

### Boundary Examples (Default Settings)

- `08:45` -> `EARLY_IN`
- `08:49` -> `EARLY_IN`
- `08:50` -> `ON_TIME`
- `08:55` -> `ON_TIME`
- `09:00` -> `ON_TIME`
- `09:05` -> `ON_TIME`
- `09:10` -> `ON_TIME`
- `09:11` -> `LATE_IN`
- `09:15` -> `LATE_IN`

---

## 3. Attendance OUT Status Rules

When a teacher completes a check-out scan, the server UTC timestamp is converted into school-local time (`HH:MM:SS`) and evaluated:

```
                 early_out_before         school_end_time
                         │                       │
     EARLY_OUT           │      ON_TIME_OUT      │        LATE_OUT
                         │                       │
 ────────────────────────┴───────────────────────┴─────────────────────────►
```

### Business Logic Rule

```python
if out_time_local < early_out_before:
    out_status = "EARLY_OUT"
elif out_time_local <= school_end_time:
    out_status = "ON_TIME_OUT"
else:
    out_status = "LATE_OUT"
```

### Boundary Examples (Default Settings)

- `15:30` -> `EARLY_OUT`
- `15:49` -> `EARLY_OUT`
- `15:50` -> `ON_TIME_OUT`
- `15:59` -> `ON_TIME_OUT`
- `16:00` -> `ON_TIME_OUT`
- `16:01` -> `LATE_OUT`
- `16:20` -> `LATE_OUT`

---

## 4. Finalization: ABSENT & MISSING_OUT Rules

### ABSENT Rule

- **Condition**: Active teacher has **no** check-in record (`in_time IS NULL`) after the attendance day is finalized (`finalize_daily_attendance`).
- **Control**: Teachers are **never** marked `ABSENT` during an ongoing active school day prior to daily finalization.

### MISSING_OUT Rule

- **Condition**: Teacher completed check-in (`in_time IS NOT NULL`), but **no** check-out scan occurred (`out_time IS NULL`) after the attendance day is finalized.
- **Control**: `MISSING_OUT` is **never** assigned immediately after check-in. It is evaluated only during daily finalization after the school day ends.

---

## 5. Timezone & Idempotency Rules

1. **Storage**: Timestamps are stored in UTC format (`in_time`, `out_time`).
2. **Authority**: Server time is the sole authority. Device system clocks are ignored.
3. **Idempotency**: Recalculating status values using `calculate_in_status()` or running `finalize_daily_attendance()` is idempotent and safe to re-run without creating duplicate records or modifying timestamps.
