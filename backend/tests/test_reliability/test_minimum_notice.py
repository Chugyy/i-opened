from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.asyncio

NOW = datetime(2027, 1, 4, 6, 0, tzinfo=timezone.utc)  # 10 h a La Reunion


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr("app.api.routes.book._now", lambda: NOW, raising=False)


async def _offered(http, make, calendar, day):
    response = await http.get(f"/api/book/{calendar.slug}/slots",
                              params={"date": day, "leadId": str(await make.lead(calendar))})
    return [datetime.fromisoformat(s["startsAt"]) for s in response.json()["slots"]]


async def test_past_and_short_notice_slots_are_not_offered(db, http, make):
    calendar = await make.calendar(await make.owner())
    slots = await _offered(http, make, calendar, "2027-01-04")
    assert slots[0] == NOW + timedelta(hours=2)
    assert await _offered(http, make, calendar, "2027-01-03") == []


@pytest.mark.parametrize("hours, status", [(-24, 409), (1, 409), (2, 201)])
async def test_confirm_applies_the_same_rule(db, http, make, hours, status):
    calendar = await make.calendar(await make.owner())
    response = await http.post(f"/api/book/{calendar.slug}/confirm", json={
        "leadId": str(await make.lead(calendar)),
        "startsAt": (NOW + timedelta(hours=hours)).isoformat(),
    })
    assert response.status_code == status, response.text
