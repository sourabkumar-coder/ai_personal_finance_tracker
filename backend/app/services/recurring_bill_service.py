from datetime import date, datetime
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import date as date_type

from app.database.models import Expense
from app.services.sms_service import SmsService


class RecurringBillService:
    """Service for recurring bill operations - lazy due-nudges, auto-log, etc."""

    @staticmethod
    def get_active_bills(db: Session, student_id: int):
        """Get all active recurring bills for a student using SQLAlchemy Core."""
        result = db.execute(
            text("SELECT * FROM recurring_bills WHERE student_id = :student_id AND is_active = 1"),
            {"student_id": student_id},
        )
        rows = result.mappings().all()
        return [dict(row) for row in rows]

    @staticmethod
    def _parse_date(d):
        """Parse a date string or return a date object."""
        if isinstance(d, date_type):
            return d
        if isinstance(d, str):
            try:
                return datetime.strptime(d[:10], "%Y-%m-%d").date()
            except ValueError:
                return None
        return None

    @staticmethod
    def check_due_bills(db: Session, student_id: int):
        """Check for due recurring bills, generate nudges, and send at most one SMS per bill due date.

        Lazily evaluated on demand — no always-on scheduler needed.
        Sends a single SMS via SmsService when a bill is within reminder_days_before (default 2 days).
        """
        bills = RecurringBillService.get_active_bills(db, student_id)
        today = date_type.today()
        nudges = []
        dirty = False

        for bill in bills:
            due_date = RecurringBillService._parse_date(bill.get("next_due_date"))
            if not due_date:
                continue

            days_until_due = (due_date - today).days
            overdue = days_until_due < 0
            days_overdue = (today - due_date).days if overdue else None
            reminder_days = int(bill.get("reminder_days_before") or 2)

            # Auto-create Expense on or after the due date (idempotent via fingerprint)
            if bill.get("auto_log") and due_date <= today:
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
                    dirty = True

            last_reminded = RecurringBillService._parse_date(bill.get("last_reminded_for"))
            is_within_window = days_until_due <= reminder_days

            if is_within_window and last_reminded != due_date:
                sms_result = SmsService.maybe_send_bill_due_sms(
                    db=db,
                    student_id=student_id,
                    bill_id=int(bill["id"]),
                    title=str(bill["title"]),
                    amount=float(bill["amount"]),
                    due_date=due_date,
                    days_until_due=days_until_due,
                    reminder_days_before=reminder_days,
                )
                nudge = {
                    "bill": bill,
                    "overdue": overdue,
                    "days_until_due": days_until_due,
                    "days_overdue": days_overdue,
                    "sms": sms_result,
                }
                nudges.append(nudge)

                db.execute(
                    text("UPDATE recurring_bills SET last_reminded_for = :due_date WHERE id = :bill_id"),
                    {"due_date": due_date.isoformat(), "bill_id": bill["id"]},
                )
                dirty = True

        if dirty:
            db.commit()

        return nudges