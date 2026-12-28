import json

import pytest

from app.api.deps import get_current_user
from app.api.main import app

from .conftest import local_slot

pytestmark = pytest.mark.asyncio


async def _book_with_answers(db, http, make):
    owner = await make.owner()
    calendar = await make.calendar(owner)
    question = await db.fetchval(
        "INSERT INTO questions (calendar_id, label, type, position) VALUES ($1, 'Budget <mensuel> ?', 'text', 1) RETURNING id",
        calendar.id)
    # Meme double encodage que la route qualify.
    answers = json.dumps(json.dumps([{"question_id": str(question), "value": "<b>5000</b> & plus"}]))
    lead_id = await make.lead(calendar, first_name="<Ada>", answers=answers)
    response = await http.post(f"/api/book/{calendar.slug}/confirm", json={
        "leadId": str(lead_id), "startsAt": local_slot().isoformat(), "timezone": "Europe/Paris"})
    assert response.status_code == 201, response.text
    return owner


async def test_owner_gets_telegram_with_escaped_answers(db, http, make, no_outside_world):
    await _book_with_answers(db, http, make)
    [text] = no_outside_world.telegram
    assert "&lt;Ada&gt; Lovelace" in text
    assert "+262692000000" in text
    assert "à 9 h 00, heure de La Réunion" in text
    assert "Budget &lt;mensuel&gt; ? : &lt;b&gt;5000&lt;/b&gt; &amp; plus" in text
    assert no_outside_world.email == []
    assert await db.fetchval("SELECT prospect_timezone FROM bookings") == "Europe/Paris"


async def test_email_to_owner_when_telegram_fails(db, http, make, no_outside_world):
    no_outside_world.telegram_ok = False
    owner = await _book_with_answers(db, http, make)
    [mail] = no_outside_world.email
    assert mail.to == await db.fetchval("SELECT email FROM users WHERE id = $1", owner)
    assert "&lt;Ada&gt; Lovelace" in mail.body
    assert "+262692000000" in mail.body
    assert "heure de La Réunion" in mail.body
    assert "&lt;b&gt;5000&lt;/b&gt;" in mail.body


async def test_notification_crash_does_not_break_the_booking(db, http, make, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("telegram down")

    monkeypatch.setattr("app.core.services.telegram_service.notify", boom)
    await _book_with_answers(db, http, make)


async def test_patch_question_updates_only_its_own_calendar(db, http, make):
    owner = await make.owner()
    calendar, other = await make.calendar(owner), await make.calendar(owner)
    question = await db.fetchval(
        "INSERT INTO questions (calendar_id, label, type, position) VALUES ($1, 'Avant', 'text', 1) RETURNING id",
        calendar.id)

    class Owner:
        id = owner

    app.dependency_overrides[get_current_user] = lambda: Owner()
    try:
        ok = await http.patch(f"/api/calendars/{calendar.id}/questions/{question}", json={"label": "Après"})
        foreign = await http.patch(f"/api/calendars/{other.id}/questions/{question}", json={"label": "Vol"})
    finally:
        app.dependency_overrides.clear()

    assert ok.status_code == 200, ok.text
    assert ok.json()["label"] == "Après"
    assert foreign.status_code == 404
    assert await db.fetchval("SELECT label FROM questions") == "Après"
