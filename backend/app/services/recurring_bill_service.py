from datetime import date, datetime, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import func, extract, text
from datetime import date as date_type

from app.database.models import Student, Expense


class RecurringBillService:
    """Service for recurring bill operations - lazy due-nudges, auto-log, etc."""

    @staticmethod
    def get_active_bills(db: Session, student_id: int):
        """Get all active recurring bills for a student using SQLAlchemy Core."""
        from sqlalchemy import text
        
        result = db.execute(text(f"SELECT * FROM recurring_bills WHERE student_id = {student_id} AND is_active = 1"))
        rows = result.mappings().all()
        return [dict(row) for row in rows]

    @staticmethod
    def _parse_date(d):
        """Parse a date string or return a date object."""
        if isinstance(d, date_type):
            return d
        if isinstance(d, str):
            try:
                return datetime.strptime(d, "%Y-%m-%d").date()
            except ValueError:
                return None
        return None

    @staticmethod
    def check_due_bills(db: Session, student_id: int):
        """Check for due recurring bills and generate nudges.

        This is lazily evaluated on app use - no always-on scheduler needed.
        Returns a list of nudges with bill info and overdue status.
        Also auto-creates Expense rows for bills with auto_log=True (idempotent via fingerprint).
        """
        bills = RecurringBillService.get_active_bills(db, student_id)
        today = date_type.today()
        nudges = []

        for bill in bills:
            # Determine if due today or overdue
            due_date = RecurringBillService._parse_date(bill.get("next_due_date"))
            overdue = due_date < today if due_date else False
            days_until_due = (due_date - today).days if due_date else None
            days_overdue = (today - due_date).days if overdue else None

            # If auto_log is enabled, create an Expense on the due date (idempotent via fingerprint)
            if bill.get("auto_log"):
                fingerprint = f"recurring_{bill['id']}_{student_id}_{due_date}"
                existing_expense = db.query(Expense).filter(
                    Expense.fingerprint == fingerprint,
                ).first()
                if not existing_expense:
                    expense = Expense(
                        student_id=student_id,
                        title=bill["title"],
                        amount=bill["amount"],
                        category=bill["category"],
                        date=due_date,
                        payment_method="UPI",
                        notes=f"Auto-log from recurring bill: {bill['title']}",
                        transaction_type="EXPENSE",
                        currency="INR",
                        fingerprint=fingerprint,
                    )
                    db.add(expense)

            # Generate nudge if not already reminded recently
            if not bill.get("last_reminded_for") or days_overdue and days_overdue >= bill.get("reminder_days_before", 2):
                nudge = {
                    "bill": bill,  # bill is already a dict
                    "overdue": overdue,
                    "days_until_due": days_until_due,
                    "days_overdue": days_overdue,
                }
                nudges.append(nudge)

            # Update last_reminded_for in database if this nudge is relevant
            if nudges and bill.get("last_reminded_for") != due_date:
                stmt = f"UPDATE recurring_bills SET last_reminded_for = '{due_date}' WHERE id = {bill['id']}"
                db.execute(text(stmt))

        # Commit all bill updates and expense creations at once
        if nudges or db.is_modified:
            db.commit()

        return nudges