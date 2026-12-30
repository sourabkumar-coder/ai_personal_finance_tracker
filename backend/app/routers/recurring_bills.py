from datetime import date, timedelta
from typing import Any, List, Optional, Dict
from sqlalchemy.orm import Session
from fastapi import APIRouter, Body, Depends, HTTPException, Path, status
from sqlalchemy import Table, MetaData, select, insert, update, delete, func
from pydantic import BaseModel, Field

from app.database.database import get_db, engine
from app.database.models import Student
from app.utils.auth import get_current_student

# Pydantic models for request body
class RecurringBillCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    amount: float = Field(..., gt=0)
    category: str = Field(..., min_length=1, max_length=100)
    frequency: str = Field(default="monthly", max_length=20)
    anchor_day: Optional[int] = Field(default=None, ge=1, le=31)
    auto_log: bool = Field(default=False)
    reminder_days_before: int = Field(default=2, ge=1)

class RecurringBillUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    amount: Optional[float] = Field(default=None, gt=0)
    category: Optional[str] = Field(default=None, min_length=1, max_length=100)
    frequency: Optional[str] = Field(default=None, max_length=20)
    anchor_day: Optional[int] = Field(default=None, ge=1, le=31)
    auto_log: Optional[bool] = Field(default=None)
    reminder_days_before: Optional[int] = Field(default=None, ge=1)

# Reflect the recurring_bills table from the database
metadata = MetaData()
recurring_bills = Table("recurring_bills", metadata, autoload_with=engine)

router = APIRouter(prefix="/api/recurring-bills", tags=["Recurring Bills"])


@router.post(
    "/", response_model=dict, status_code=status.HTTP_201_CREATED
)
def create_recurring_bill(
    bill_in: RecurringBillCreate,
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Create a new recurring bill/subscription/EMI."""
    student = current_student
    if not student:
        raise HTTPException(status_code=404, detail="Student not found.")

    # Calculate next due date
    today = date.today()
    anchor = bill_in.anchor_day or 1

    # Simple next due date calculation for monthly frequency
    if bill_in.frequency == "monthly":
        if today.day <= anchor:
            next_due = date(today.year, today.month, anchor)
        else:
            # Next month
            if today.month == 12:
                next_due = date(today.year + 1, 1, anchor)
            else:
                next_due = date(today.year, today.month + 1, anchor)
    else:
        next_due = today + timedelta(days=30)

    # Insert using SQLAlchemy Core
    stmt = insert(recurring_bills).values(
        student_id=student.id,
        title=bill_in.title.strip(),
        amount=bill_in.amount,
        category=bill_in.category.strip(),
        frequency=bill_in.frequency,
        anchor_day=anchor,
        next_due_date=next_due,
        auto_log=bill_in.auto_log,
        reminder_days_before=bill_in.reminder_days_before,
        is_active=True,
        created_at=func.now(),
    )
    result = db.execute(stmt)
    db.commit()

    new_id = result.lastrowid
    return {"id": new_id, "message": "Recurring bill created successfully"}


@router.get("/{student_id}", response_model=dict)
def get_student_recurring_bills(
    student_id: int = Path(..., gt=0, description="The ID of the student"),
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Retrieve all recurring bills for a student."""
    if current_student and student_id != current_student.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Verify student exists
    stu = db.query(Student).filter(Student.id == student_id).first()
    if not stu:
        raise HTTPException(status_code=404, detail=f"Student with ID {student_id} not found.")

    # Query using Table reflection - convert RowMapping to dict
    stmt = select(recurring_bills).where(recurring_bills.c.student_id == student_id)
    result = db.execute(stmt)
    raw_bills = result.mappings().all()
    bills = [dict(row) for row in raw_bills]

    return {"items": bills, "total": len(bills)}


@router.post("/{bill_id}/evaluate", response_model=dict)
def evaluate_due_bills(
    bill_id: int = Path(..., gt=0, description="The ID of the bill to evaluate"),
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Manually trigger due-bill evaluation (e.g., on app open)."""
    # Query the bill using Table reflection
    stmt = select(recurring_bills).where(recurring_bills.c.id == bill_id)
    result = db.execute(stmt)
    bill = result.mappings().first()

    if not bill:
        raise HTTPException(status_code=404, detail=f"Recurring bill with ID {bill_id} not found.")
    if current_student and bill["student_id"] != current_student.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    from app.services.recurring_bill_service import RecurringBillService
    nudges = RecurringBillService.check_due_bills(db, bill["student_id"])
    # Convert nudges for JSON serialization
    converted_nudges = []
    sms_sent_count = 0
    for n in nudges:
        bill_data = n["bill"]
        sms_info = n.get("sms") or {}
        if sms_info.get("sent"):
            sms_sent_count += 1
        converted = {
            "title": bill_data.get("title", str(bill_data.get("id", ""))),
            "overdue": n["overdue"],
            "sms_sent": bool(sms_info.get("sent")),
            "sms_reason": sms_info.get("reason", "skipped"),
        }
        if "days_overdue" in n and n["days_overdue"] is not None:
            converted["days"] = n["days_overdue"]
        elif "days_until_due" in n and n["days_until_due"] is not None:
            converted["days"] = n["days_until_due"]
        converted_nudges.append(converted)
    return {
        "nudges_generated": len(nudges),
        "sms_sent_count": sms_sent_count,
        "nudges": converted_nudges,
    }


@router.patch("/{bill_id}", response_model=dict)
def update_recurring_bill(
    bill_id: int = Path(..., gt=0, description="The ID of the bill to update"),
    bill_in: RecurringBillUpdate = Body(...),
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Update a recurring bill."""
    # Check authorization
    stmt = select(recurring_bills).where(recurring_bills.c.id == bill_id)
    result = db.execute(stmt)
    bill = result.mappings().first()

    if not bill:
        raise HTTPException(status_code=404, detail=f"Recurring bill with ID {bill_id} not found.")
    if current_student and bill["student_id"] != current_student.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Build update values
    update_vals = {}
    if bill_in.title is not None:
        update_vals["title"] = bill_in.title.strip()
    if bill_in.amount is not None:
        update_vals["amount"] = bill_in.amount
    if bill_in.category is not None:
        update_vals["category"] = bill_in.category.strip()
    if bill_in.frequency is not None:
        update_vals["frequency"] = bill_in.frequency
    if bill_in.anchor_day is not None:
        update_vals["anchor_day"] = bill_in.anchor_day
    if bill_in.auto_log is not None:
        update_vals["auto_log"] = bill_in.auto_log
    if bill_in.reminder_days_before is not None:
        update_vals["reminder_days_before"] = bill_in.reminder_days_before

    if update_vals:
        stmt = update(recurring_bills).where(recurring_bills.c.id == bill_id).values(**update_vals)
        db.execute(stmt)
        db.commit()

    return {"id": bill_id, "message": "Recurring bill updated successfully"}


@router.delete("/{bill_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_recurring_bill(
    bill_id: int = Path(..., gt=0, description="The ID of the bill to delete"),
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> None:
    """Delete a recurring bill."""
    # Check authorization
    stmt = select(recurring_bills).where(recurring_bills.c.id == bill_id)
    result = db.execute(stmt)
    bill = result.mappings().first()

    if not bill:
        raise HTTPException(status_code=404, detail=f"Recurring bill with ID {bill_id} not found.")
    if current_student and bill["student_id"] != current_student.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    stmt = delete(recurring_bills).where(recurring_bills.c.id == bill_id)
    db.execute(stmt)
    db.commit()