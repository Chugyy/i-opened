from datetime import datetime, timedelta, timezone
from email import message_from_string
from email.header import decode_header, make_header

import pytest
from icalendar import Calendar

from app.core.jobs.automation_log import execute_step
from app.core.services import email_service

pytestmark = pytest.mark.asyncio

START = datetime(2027, 1, 4, 5, 0, tzinfo=timezone.utc)  # 9 h a La Reunion
LOCAL = "lundi 4 janvier 2027 à 9 h 00, heure de La Réunion"


async def _send(db, make, trigger, prospect_tz=None, status="confirmed", start=START):
    owner = await make.owner()
    calendar = await make.calendar(owner)
    lead_id = await make.lead(calendar)
    await db.execute(
        "INSERT INTO bookings (lead_id, calendar_id, starts_at, ends_at, status, prospect_timezone) VALUES ($1, $2, $3, $4, $5, $6)",
        lead_id, calendar.id, start, start + timedelta(hours=1), status, prospect_tz)
    automation = await db.fetchval(
        "INSERT INTO automations (user_id, calendar_id, name, trigger) VALUES ($1, $2, 'a', 'avant_rdv') RETURNING id",
        owner, calendar.id)
    step = await db.fetchval(
        "INSERT INTO automation_steps (automation_id, channel, delay_value, delay_unit, content, position) VALUES ($1, 'email', 1, 'hours', 'RDV : {date_rdv}', 0) RETURNING id",
        automation)
    log_id = await db.fetchval(
        "INSERT INTO automation_logs (automation_id, automation_step_id, lead_id, trigger, scheduled_at) VALUES ($1, $2, $3, 'avant_rdv', now()) RETURNING id",
        automation, step, lead_id)
    # La base des migrations refuse 'booking_confirme' : le declencheur est porte par le log en memoire.
    return await execute_step(db, {"id": log_id, "automation_step_id": step, "lead_id": lead_id, "trigger": trigger})


async def test_reminder_is_french_in_owner_timezone(db, make, no_outside_world):
    await _send(db, make, "avant_rdv")
    mail = no_outside_world.email[0]
    assert mail.body == f"RDV : {LOCAL}"
    assert mail.subject == "Rappel — votre rendez-vous"


async def test_prospect_time_added_when_different(db, make, no_outside_world):
    await _send(db, make, "avant_rdv", prospect_tz="Europe/Paris")
    assert no_outside_world.email[0].body == f"RDV : {LOCAL} (soit lundi 4 janvier 2027 à 6 h 00, heure de Paris)"


async def test_same_offset_prospect_time_not_repeated(db, make, no_outside_world):
    await _send(db, make, "avant_rdv", prospect_tz="Asia/Dubai")
    assert no_outside_world.email[0].body == f"RDV : {LOCAL}"


@pytest.mark.parametrize("trigger, subject", [
    ("apres_rdv", "Suite à votre rendez-vous"),
    ("booking_confirme", "Confirmation de votre RDV — Diagnostic"),
])
async def test_subject_matches_the_trigger(db, make, no_outside_world, trigger, subject):
    await _send(db, make, trigger)
    assert no_outside_world.email[0].subject == subject


async def test_invitation_carries_the_right_instant(db, make, no_outside_world):
    await _send(db, make, "booking_confirme")
    ics = no_outside_world.email[0].ics
    event = Calendar.from_ical(ics).walk("VEVENT")[0]
    assert event.decoded("dtstart") == START
    assert event.decoded("dtend") == START + timedelta(hours=1)
    assert b"DTSTART:20270104T050000Z" in ics


async def test_no_reminder_for_a_cancelled_booking(db, make, no_outside_world):
    assert await _send(db, make, "avant_rdv", status="cancelled") == "cancelled"
    assert no_outside_world.email == []


async def test_reminder_subject_survives_smtp_encoding(monkeypatch):
    real_send = email_service.__dict__["send_email"]
    captured = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def ehlo(self): pass
        def starttls(self): pass
        def login(self, *a): pass
        def quit(self): pass
        def send_message(self, msg): captured.append(msg.as_string())

    monkeypatch.undo()
    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)
    assert email_service.send_email("a@example.test", "Rappel — votre rendez-vous", "x")
    subject = message_from_string(captured[0])["Subject"]
    assert str(make_header(decode_header(subject))) == "Rappel — votre rendez-vous"


def test_first_of_month_dst_and_unknown_zone():
    from app.core.utils.french_date import format_appointment
    summer = datetime(2027, 7, 1, 7, 5, tzinfo=timezone.utc)
    assert format_appointment(summer, "Europe/Paris") == "jeudi 1er juillet 2027 à 9 h 05, heure de Paris"
    assert format_appointment(summer, "Asia/Tokyo").endswith("à 16 h 05, heure de Tokyo (UTC+9)")
    assert format_appointment(summer, "n/importe", "pas/un/fuseau").endswith("heure de Paris")
