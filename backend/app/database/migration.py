import os
import sys
import logging
from sqlalchemy import inspect, text, Table, MetaData
from sqlalchemy.engine import Engine

# Ensure backend directory is in sys.path for direct execution
backend_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if backend_root not in sys.path:
    sys.path.insert(0, backend_root)

from app.database.models import Base

logger = logging.getLogger("migration")

# Column definitions for expenses table schema synchronization
EXPENSES_COLUMN_DEFINITIONS = [
    ("payment_method", "VARCHAR(50) NOT NULL DEFAULT 'UPI'"),
    ("merchant", "VARCHAR(150)"),
    ("description", "VARCHAR(255)"),
    ("transaction_type", "VARCHAR(20) NOT NULL DEFAULT 'EXPENSE'"),
    ("currency", "VARCHAR(10) NOT NULL DEFAULT 'INR'"),
    ("subcategory", "VARCHAR(100)"),
    ("source_app", "VARCHAR(100)"),
    ("transaction_timestamp", "DATETIME"),
    ("status", "VARCHAR(20) NOT NULL DEFAULT 'SUCCESS'"),
    ("confidence", "FLOAT NOT NULL DEFAULT 1.0"),
    ("is_automatically_detected", "BOOLEAN NOT NULL DEFAULT 0"),
    ("fingerprint", "VARCHAR(64)"),
    ("split_bill_id", "INTEGER"),
    ("created_at", "DATETIME"),
    ("updated_at", "DATETIME"),
]

# Recurring bills table definition for migration
RECURRING_BILLS_TABLE = """
CREATE TABLE IF NOT EXISTS recurring_bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    title VARCHAR(200) NOT NULL,
    amount FLOAT NOT NULL,
    category VARCHAR(100) NOT NULL,
    frequency VARCHAR(20) NOT NULL DEFAULT 'monthly',
    anchor_day INTEGER,
    next_due_date DATE NOT NULL,
    auto_log BOOLEAN NOT NULL DEFAULT 0,
    reminder_days_before INTEGER NOT NULL DEFAULT 2,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    last_reminded_for DATE,
    created_at DATETIME NOT NULL,
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    INDEX idx_recurring_bills_student (student_id),
    INDEX idx_recurring_bills_next_due (next_due_date)
)
"""


def run_migrations(engine: Engine):
    """Safely and idempotently migrates the SQLite database schema to ensure
    all SQLAlchemy model fields are present in the underlying tables.
    Preserves all existing user and expense records.
    """
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    existing_tables = inspector.get_table_names()

    # 1. Ensure recurring_bills table exists
    if "recurring_bills" not in existing_tables:
        logger.info("Creating recurring_bills table via migration")
        with engine.begin() as conn:
            conn.execute(text(RECURRING_BILLS_TABLE))
        logger.info("recurring_bills table created successfully")

    # 2. Add any missing columns to expenses table
    existing_cols = {col["name"] for col in inspector.get_columns("expenses")}
    added_columns = []

    with engine.begin() as conn:
        # 1. Add any missing columns to expenses table
        for col_name, col_def in EXPENSES_COLUMN_DEFINITIONS:
            if col_name not in existing_cols:
                sql = f"ALTER TABLE expenses ADD COLUMN {col_name} {col_def}"
                logger.info(f"Adding missing column to expenses: {col_name}")
                conn.execute(text(sql))
                added_columns.append(col_name)

        # 2. Ensure unique index on fingerprint exists (if fingerprint column exists)
        if "fingerprint" in existing_cols or "fingerprint" in added_columns:
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_expenses_fingerprint ON expenses (fingerprint);"))

        # 3. Safe backfill for existing records
        if added_columns:
            # Only backfill created_at if it exists (for legacy databases)
            if "created_at" in existing_cols:
                conn.execute(text("UPDATE expenses SET updated_at = created_at WHERE updated_at IS NULL AND created_at IS NOT NULL;"))
            else:
                # For very old databases without created_at, set updated_at to current time
                conn.execute(text("UPDATE expenses SET updated_at = datetime('now') WHERE updated_at IS NULL;"))
            
            # Populate merchant from title for legacy manual records where merchant is null
            conn.execute(text("UPDATE expenses SET merchant = title WHERE merchant IS NULL AND title IS NOT NULL;"))
            # Ensure defaults on legacy records
            conn.execute(text("UPDATE expenses SET transaction_type = 'EXPENSE' WHERE transaction_type IS NULL;"))
            conn.execute(text("UPDATE expenses SET status = 'SUCCESS' WHERE status IS NULL;"))
            conn.execute(text("UPDATE expenses SET currency = 'INR' WHERE currency IS NULL;"))
            conn.execute(text("UPDATE expenses SET confidence = 1.0 WHERE confidence IS NULL;"))
            conn.execute(text("UPDATE expenses SET is_automatically_detected = 0 WHERE is_automatically_detected IS NULL;"))

    # 4. Migrate students table
    if "students" in existing_tables:
        existing_student_cols = {col["name"] for col in inspector.get_columns("students")}
        with engine.begin() as conn:
            if "hashed_password" not in existing_student_cols:
                logger.info("Adding hashed_password to students")
                conn.execute(text("ALTER TABLE students ADD COLUMN hashed_password VARCHAR(255) NOT NULL DEFAULT 'dummy_hash_change_me'"))
            if "is_active" not in existing_student_cols:
                logger.info("Adding is_active to students")
                conn.execute(text("ALTER TABLE students ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"))
            if "totp_secret" not in existing_student_cols:
                logger.info("Adding totp_secret to students")
                conn.execute(text("ALTER TABLE students ADD COLUMN totp_secret VARCHAR(32)"))
            if "is_2fa_enabled" not in existing_student_cols:
                logger.info("Adding is_2fa_enabled to students")
                conn.execute(text("ALTER TABLE students ADD COLUMN is_2fa_enabled BOOLEAN NOT NULL DEFAULT 0"))
        logger.info(f"Schema migration completed successfully. Added columns: {added_columns}")
    else:
        logger.info("Schema migration check completed: All columns already exist.")


if __name__ == "__main__":
    import os
    import sys

    # Allow direct execution: python backend/app/database/migration.py
    backend_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_root not in sys.path:
        sys.path.insert(0, backend_root)

    logging.basicConfig(level=logging.INFO)
    from app.database.database import engine

    logger.info("Running standalone database migration...")
    run_migrations(engine)
    logger.info("Migration complete!")