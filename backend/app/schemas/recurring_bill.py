from typing import List, Optional
from pydantic import BaseModel, Field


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


class RecurringBillResponse(BaseModel):
    id: int
    student_id: int
    title: str
    amount: float
    category: str
    frequency: str
    anchor_day: Optional[int]
    next_due_date: str
    auto_log: bool
    reminder_days_before: int
    is_active: bool
    last_reminded_for: Optional[str]
    created_at: str

    model_config = {"from_attributes": True}


class RecurringBillList(BaseModel):
    items: List[RecurringBillResponse]
    total: int