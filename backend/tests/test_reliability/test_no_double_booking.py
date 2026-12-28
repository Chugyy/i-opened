import asyncio
import pathlib
from datetime import timedelta

import asyncpg
import pytest

from app.api.main import _run_migrations
from app.database.crud import booking as booking_crud

from .conftest import local_slot

pytestmark = pytest.mark.asyncio

MIGRATIONS = pathlib.Path(__file__).parents[2] / "app" / "database" / "migrations"
CHECK_SQL = pathlib.Path(__file__).parents[2] / "app" / "database" / "checks" / "booking_overlaps.sql"


async def _confirmed_count(db):
    return await db.fetchval("SELECT count(*) FROM bookings WHERE status = 'confirmed'")


def _confirm(http, calendar, lead_id, starts_at):
    return http.post(f"/api/book/{calendar.slug}/confirm",
                     json={"leadId": str(lead_id), "startsAt": starts_at.isoformat()})


@pytest.mark.parametrize("two_calendars", [False, True])
async def test_two_simultaneous_confirms_only_one_wins(db, http, make, monkeypatch, two_calendars):
    owner = await make.owner()
    first = await make.calendar(owner)
    second = await make.calendar(owner) if two_calendars else first
    leads = [await make.lead(first), await make.lead(second)]

    # Les deux requetes passent la verification avant que l'une des deux insere.
    barrier = asyncio.Barrier(2)
    real_create = booking_crud.create

    async def create_together(*args, **kwargs):
        await asyncio.wait_for(barrier.wait(), 5)
        return await real_create(*args, **kwargs)

    monkeypatch.setattr(booking_crud, "create", create_together)
    slot = local_slot()
    responses = await asyncio.gather(_confirm(http, first, leads[0], slot),
                                     _confirm(http, second, leads[1], slot))

    assert sorted(r.status_code for r in responses) == [201, 409]
    detail = next(r for r in responses if r.status_code == 409).json()["detail"]
    assert detail["code"] == "slot_taken"
    assert detail["next_available_slots"]
    assert slot.isoformat() not in detail["next_available_slots"]
    assert await _confirmed_count(db) == 1


async def test_database_serialises_two_real_connections(db, make):
    calendar = await make.calendar(await make.owner())
    slot = local_slot()
    async with db.acquire() as a, db.acquire() as b:
        tx = a.transaction()
        await tx.start()
        await make.booking(calendar, slot, conn=a)
        rival = asyncio.create_task(make.booking(calendar, slot + timedelta(minutes=30), conn=b))
        await asyncio.sleep(0.3)
        assert not rival.done(), "le second doit attendre le premier"
        await tx.commit()
        with pytest.raises(asyncpg.exceptions.ExclusionViolationError):
            await rival
    assert await _confirmed_count(db) == 1


async def test_cancelled_slot_is_free_again(db, http, make):
    calendar = await make.calendar(await make.owner())
    slot = local_slot()
    booking_id = await make.booking(calendar, slot)
    await booking_crud.cancel(db, booking_id=booking_id)

    response = await _confirm(http, calendar, await make.lead(calendar), slot)

    assert response.status_code == 201, response.text


async def test_cancelled_booking_cannot_be_revived_over_a_new_one(db, make):
    calendar = await make.calendar(await make.owner())
    slot = local_slot()
    old = await make.booking(calendar, slot, status="cancelled")
    await make.booking(calendar, slot)
    with pytest.raises(asyncpg.exceptions.ExclusionViolationError):
        await booking_crud.update(db, booking_id=old, status="confirmed")


async def test_adjacent_and_other_owner_are_allowed(db, make):
    calendar = await make.calendar(await make.owner())
    other = await make.calendar(await make.owner())
    slot = local_slot()
    await make.booking(calendar, slot)
    await make.booking(calendar, slot + timedelta(hours=1))
    await make.booking(other, slot)
    assert await _confirmed_count(db) == 3


async def test_busy_hour_of_another_calendar_is_not_offered(db, http, make):
    owner = await make.owner()
    first, second = await make.calendar(owner), await make.calendar(owner, duration=30)
    # 01 h a La Reunion = la veille en UTC : doit etre vu quand meme.
    slot = local_slot(hour=1)
    await make.booking(first, slot)
    day = (slot + timedelta(hours=4)).date().isoformat()

    response = await http.get(f"/api/book/{second.slug}/slots",
                              params={"date": day, "leadId": str(await make.lead(second))})

    offered = {s["startsAt"].replace("Z", "+00:00") for s in response.json()["slots"]}
    assert slot.isoformat() not in offered
    assert (slot + timedelta(minutes=30)).isoformat() not in offered
    assert (slot + timedelta(hours=1)).isoformat() in offered


async def test_early_local_hour_is_bookable(db, http, make):
    calendar = await make.calendar(await make.owner())
    response = await _confirm(http, calendar, await make.lead(calendar), local_slot(hour=1))
    assert response.status_code == 201, response.text


async def test_start_without_timezone_is_refused(db, http, make):
    calendar = await make.calendar(await make.owner())
    response = await _confirm(http, calendar, await make.lead(calendar),
                              local_slot().replace(tzinfo=None))
    assert response.status_code == 400


async def test_migration_replays_and_survives_existing_duplicates(db, make):
    calendar = await make.calendar(await make.owner())
    slot = local_slot()
    await db.execute("DROP TRIGGER bookings_no_overlap ON bookings")
    first = await make.booking(calendar, slot)
    await make.booking(calendar, slot)
    migration = (MIGRATIONS / "004_bookings_no_overlap.sql").read_text()

    warnings = []
    async with db.acquire() as conn:
        listener = lambda _c, message: warnings.append(str(message))
        conn.add_log_listener(listener)
        await conn.execute(migration)
        await conn.execute(migration)
        conn.remove_log_listener(listener)
        assert len(await conn.fetch(CHECK_SQL.read_text())) == 1

    assert any("chevauch" in w for w in warnings)
    # Les doublons anciens restent modifiables, les nouveaux sont refuses.
    await booking_crud.update(db, booking_id=first, gcal_event_id="abc")
    with pytest.raises(asyncpg.exceptions.ExclusionViolationError):
        await make.booking(calendar, slot)
    await booking_crud.cancel(db, booking_id=first)


async def test_two_workers_migrating_at_startup_leave_the_guard_in_place(db):
    """En production, deux processus uvicorn jouent les migrations en meme temps."""
    for _ in range(5):
        await db.execute("DROP TRIGGER IF EXISTS bookings_no_overlap ON bookings")
        await db.execute("ALTER TABLE bookings DROP COLUMN IF EXISTS prospect_timezone")
        await db.execute("DELETE FROM _migrations WHERE name = '004_bookings_no_overlap.sql'")
        await asyncio.gather(_run_migrations(db), _run_migrations(db))
        assert await db.fetchval("SELECT count(*) FROM pg_trigger WHERE tgname = 'bookings_no_overlap'") == 1
        assert await db.fetchval("SELECT count(*) FROM _migrations WHERE name = '004_bookings_no_overlap.sql'") == 1
