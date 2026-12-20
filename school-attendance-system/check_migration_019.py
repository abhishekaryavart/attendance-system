
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "erp_database" / "tests"))

from db_helpers import (
    MIGRATIONS_DIR,
    MIGRATION_FILES,
    SEED_FILE,
    load_test_database_url,
    verify_local_postgres,
    make_scratch_db_name,
    build_db_url,
    create_scratch_database,
    drop_scratch_database,
    execute_sql_file,
    connect_db,
)


def main():
    base_url, _ = load_test_database_url()
    verify_local_postgres(base_url)

    scratch_name = make_scratch_db_name()
    scratch_url = build_db_url(base_url, scratch_name)

    create_scratch_database(base_url, scratch_name)

    print("SCRATCH DATABASE:", scratch_name)

    try:
        # Apply existing migrations 001-018.
        for filename in MIGRATION_FILES:
            if int(filename.split("_")[0]) >= 19:
                continue

            execute_sql_file(
                scratch_url,
                MIGRATIONS_DIR / filename
            )
            print("PASS:", filename)

        execute_sql_file(scratch_url, SEED_FILE)
        print("PASS: seed.sql")

        # Apply Migration 019 separately.
        execute_sql_file(
            scratch_url,
            MIGRATIONS_DIR /
            "019_payment_and_financial_extensions.sql"
        )

        print("PASS: Migration 019 execution")

        with connect_db(scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                    AND table_name IN (
                        'payment_preview_batches',
                        'student_advance_credits',
                        'advance_credit_applications',
                        'cashier_daily_closings'
                    )
                    ORDER BY table_name;
                """)

                tables = cur.fetchall()

                for table in tables:
                    print("TABLE:", table[0])

                assert len(tables) == 4

        rollback_file = (
            ROOT / "erp_database" / "rollbacks" /
            "019_payment_and_financial_extensions_rollback.sql"
        )

        execute_sql_file(scratch_url, rollback_file)
        print("PASS: Migration 019 rollback")

        with connect_db(scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT COUNT(*)
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                    AND table_name IN (
                        'payment_preview_batches',
                        'student_advance_credits',
                        'advance_credit_applications',
                        'cashier_daily_closings'
                    );
                """)
                assert cur.fetchone()[0] == 0

        print("PASS: All four 019 tables removed")

        execute_sql_file(
            scratch_url,
            MIGRATIONS_DIR /
            "019_payment_and_financial_extensions.sql"
        )

        print("PASS: Migration 019 reapplied")
        print("MIGRATION_019_SMOKE_TEST=PASS")
        return 0

    except Exception as exc:
        print("MIGRATION_019_SMOKE_TEST=FAIL")
        print(type(exc).__name__, str(exc))
        return 1

    finally:
        dropped = drop_scratch_database(
            base_url, scratch_name
        )
        print("SCRATCH_DROPPED:", dropped)


if __name__ == "__main__":
    raise SystemExit(main())

