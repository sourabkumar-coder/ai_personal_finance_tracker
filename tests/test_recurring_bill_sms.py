"""Recurring bill due-date SMS reminder tests — all HTTP mocked, zero live SMS spent."""

from datetime import date, timedelta

from app.database.models import Student
from app.services.sms_service import SmsService
from app.utils.auth import get_password_hash


class _FakeResp:
    status_code = 200
    text = '{"ok": true}'


def _enable_sms(monkeypatch):
    monkeypatch.setenv("TEXTBEE_API_KEY", "test-key")
    monkeypatch.setenv("BUDGET_SMS_RECIPIENT", "+910000000000")
    monkeypatch.setenv("BUDGET_SMS_ENABLED", "true")
    monkeypatch.setenv("TEXTBEE_DRY_RUN", "false")
    monkeypatch.delenv("TEXTBEE_DEVICE_ID", raising=False)


def _mock_post(monkeypatch, calls):
    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers})
        return _FakeResp()

    monkeypatch.setattr("app.services.sms_service.httpx.post", fake_post)


def _make_student(db_session, email="bill-sms@school.edu"):
    s = Student(
        name="Bill User",
        email=email,
        monthly_allowance=5000.0,
        hashed_password=get_password_hash("test-pass-123"),
    )
    db_session.add(s)
    db_session.commit()
    db_session.refresh(s)
    return s


def test_bill_due_in_two_days_sends_single_sms(db_session, monkeypatch):
    _enable_sms(monkeypatch)
    calls = []
    _mock_post(monkeypatch, calls)
    s = _make_student(db_session)
    due = date.today() + timedelta(days=2)

    res1 = SmsService.maybe_send_bill_due_sms(
        db_session, s.id, bill_id=1, title="Hostel Rent", amount=4500.0, due_date=due, days_until_due=2
    )
    assert res1 == {"sent": True, "reason": "sent"}
    assert len(calls) == 1
    assert "Hostel Rent" in calls[0]["json"]["message"]
    assert "due in 2 day(s)" in calls[0]["json"]["message"]

    # Second evaluation for the same bill due date -> suppressed, still 1 SMS total.
    res2 = SmsService.maybe_send_bill_due_sms(
        db_session, s.id, bill_id=1, title="Hostel Rent", amount=4500.0, due_date=due, days_until_due=1
    )
    assert res2 == {"sent": False, "reason": "duplicate"}
    assert len(calls) == 1


def test_bill_due_after_two_days_sends_nothing(db_session, monkeypatch):
    _enable_sms(monkeypatch)
    calls = []
    _mock_post(monkeypatch, calls)
    s = _make_student(db_session, email="bill-later@school.edu")
    due = date.today() + timedelta(days=5)

    res = SmsService.maybe_send_bill_due_sms(
        db_session, s.id, bill_id=2, title="Wi-Fi", amount=799.0, due_date=due, days_until_due=5
    )
    assert res == {"sent": False, "reason": "not_due_soon"}
    assert calls == []

