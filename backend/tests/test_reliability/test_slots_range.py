from datetime import datetime, timedelta

import pytest

from .conftest import local_slot

pytestmark = pytest.mark.asyncio


async def test_range_equals_the_days_one_by_one_without_the_taken_slot(db, http, make):
    calendar = await make.calendar(await make.owner())
    lead, taken = str(await make.lead(calendar)), local_slot(days=4)
    await make.booking(calendar, taken)

    async def slots(**params):
        response = await http.get(f"/api/book/{calendar.slug}/slots", params={"leadId": lead, **params})
        assert response.status_code == 200, response.text
        return [s["startsAt"] for s in response.json()["slots"]]

    days = [(local_slot(days=n) + timedelta(hours=4)).date().isoformat() for n in (3, 4, 5)]
    whole = await slots(date=days[0], to=days[-1])
    assert whole == [s for day in days for s in await slots(date=day)]
    assert whole and taken not in [datetime.fromisoformat(s) for s in whole]


@pytest.mark.parametrize("to", ["2027-01-01", "2027-06-01", "demain"])
async def test_bad_range_is_refused(db, http, make, to):
    calendar = await make.calendar(await make.owner())
    response = await http.get(f"/api/book/{calendar.slug}/slots",
                              params={"date": "2027-01-10", "to": to, "leadId": str(await make.lead(calendar))})
    assert response.status_code == 400


async def test_calendar_tells_the_owner_timezone(db, http, make):
    calendar = await make.calendar(await make.owner("Indian/Reunion"))
    assert (await http.get(f"/api/book/{calendar.slug}")).json()["timezone"] == "Indian/Reunion"
