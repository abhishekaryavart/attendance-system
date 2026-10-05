DO $$
DECLARE
    constraint_name text;
BEGIN
    SELECT conname INTO constraint_name
    FROM pg_constraint
    WHERE conrelid = 'attendance'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%in_status%';

    IF constraint_name IS NOT NULL THEN
        EXECUTE 'ALTER TABLE attendance DROP CONSTRAINT ' || constraint_name;
    END IF;
END $$;

ALTER TABLE attendance ADD CONSTRAINT attendance_in_status_check
CHECK (in_status IN ('EARLY_IN', 'ON_TIME', 'LATE_IN', 'ABSENT', 'SP'));

ALTER TABLE attendance 
ADD COLUMN IF NOT EXISTS reason TEXT,
ADD COLUMN IF NOT EXISTS marked_by TEXT;
