import asyncio

import pytest

from app.database.crud import booking as booking_crud

from .conftest import local_slot

pytestmark = pytest.mark.asyncio


def _confirm(http, calendar, lead_id, slot):
    return http.post(f"/api/book/{calendar.slug}/confirm",
                     json={"leadId": str(lead_id), "startsAt": slot.isoformat()})


async def _assert_single_booking(db, sent, responses):
    assert [r.status_code for r in responses] == [201, 201], [r.text for r in responses]
    assert len({r.json()["bookingId"] for r in responses}) == 1
    assert await db.fetchval("SELECT count(*) FROM bookings") == 1
    assert len(sent.telegram) == 1


async def test_second_click_gets_the_same_booking(db, http, make, no_outside_world):
    calendar = await make.calendar(await make.owner())
    lead, slot = await make.lead(calendar), local_slot()
    responses = [await _confirm(http, calendar, lead, slot) for _ in range(2)]
    await _assert_single_booking(db, no_outside_world, responses)


async def test_simultaneous_clicks_get_the_same_booking(db, http, make, monkeypatch, no_outside_world):
    calendar = await make.calendar(await make.owner())
    lead, slot = await make.lead(calendar), local_slot()
    barrier, real_create = asyncio.Barrier(2), booking_crud.create

    async def create_together(*args, **kwargs):
        await asyncio.wait_for(barrier.wait(), 5)
        return await real_create(*args, **kwargs)

    monkeypatch.setattr(booking_crud, "create", create_together)
    responses = await asyncio.gather(*(_confirm(http, calendar, lead, slot) for _ in range(2)))
    await _assert_single_booking(db, no_outside_world, responses)


async def test_another_prospect_is_still_refused(db, http, make):
    calendar = await make.calendar(await make.owner())
    slot = local_slot()
    assert (await _confirm(http, calendar, await make.lead(calendar), slot)).status_code == 201
    assert (await _confirm(http, calendar, await make.lead(calendar), slot)).status_code == 409
