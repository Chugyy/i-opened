"""Base PostgreSQL jetable et vraie, une par test, migree par le runner de l'application."""

import asyncio
import uuid
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.main import _run_migrations, app
from app.database.crud import availability as availability_crud
from config.config import settings


def _conn_args(database: str) -> dict:
    return dict(
        host=settings.db_host,
        port=settings.db_port,
        database=database,
        user=settings.db_user,
        password=settings.db_password or "",
    )


@pytest_asyncio.fixture
async def db():
    name = f"rdv_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(**_conn_args(settings.db_name))
    await admin.execute(f'CREATE DATABASE "{name}"')
    pool = await asyncpg.create_pool(**_conn_args(name), min_size=2, max_size=10)
    await _run_migrations(pool)
    try:
        yield pool
    finally:
        await pool.close()
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def http(db):
    app.state.pool = db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def no_outside_world(monkeypatch):
    """Aucun envoi reel : Telegram et SMTP sont remplaces par des enregistreurs."""
    sent = SimpleNamespace(telegram=[], email=[], telegram_ok=True)

    async def fake_telegram(text, silent=False):
        sent.telegram.append(text)
        return sent.telegram_ok

    def fake_email(to, subject, body, html=True, ics_data=None):
        sent.email.append(SimpleNamespace(to=to, subject=subject, body=body, ics=ics_data))
        return True

    monkeypatch.setattr("app.core.services.telegram_service.notify", fake_telegram)
    monkeypatch.setattr("app.core.services.email_service.send_email", fake_email)
    monkeypatch.setattr("app.core.jobs.automation_log.send_email", fake_email)
    return sent


class Factory:
    def __init__(self, pool):
        self.pool = pool

    async def owner(self, tz="Indian/Reunion"):
        return await self.pool.fetchval(
            "INSERT INTO users (email, full_name, password_hash, timezone) VALUES ($1, 'Proprio', 'x', $2) RETURNING id",
            f"{uuid.uuid4().hex}@example.test", tz,
        )

    async def calendar(self, owner_id, duration=60):
        slug = uuid.uuid4().hex
        cal_id = await self.pool.fetchval(
            "INSERT INTO calendars (user_id, name, slug, slot_duration, status) VALUES ($1, 'Diagnostic', $2, $3, 'active') RETURNING id",
            owner_id, slug, duration,
        )
        await availability_crud.upsert_by_calendar(self.pool, cal_id, [
            {"day_of_week": d, "start_time": time(0, 0), "end_time": time(23, 0), "is_active": True}
            for d in range(7)
        ])
        return SimpleNamespace(id=cal_id, slug=slug, owner_id=owner_id)

    async def lead(self, calendar, first_name="Ada", answers="[]"):
        return await self.pool.fetchval(
            "INSERT INTO leads (calendar_id, first_name, last_name, email, phone, answers, status) VALUES ($1, $2, 'Lovelace', $3, '+262692000000', $4::jsonb, 'qualifie') RETURNING id",
            calendar.id, first_name, f"{uuid.uuid4().hex}@example.test", answers,
        )

    async def booking(self, calendar, starts_at, minutes=60, conn=None, status="confirmed"):
        lead_id = await self.lead(calendar)
        return await (conn or self.pool).fetchval(
            "INSERT INTO bookings (lead_id, calendar_id, starts_at, ends_at, status) VALUES ($1, $2, $3, $4, $5) RETURNING id",
            lead_id, calendar.id, starts_at, starts_at + timedelta(minutes=minutes), status,
        )


@pytest.fixture
def make(db):
    return Factory(db)


def local_slot(days: int = 3, hour: int = 9, tz: str = "Indian/Reunion") -> datetime:
    """Un creneau futur, exprime en UTC, a `hour` heures chez le proprietaire."""
    zone = ZoneInfo(tz)
    day = datetime.now(zone).date() + timedelta(days=days)
    return datetime.combine(day, time(hour, 0), tzinfo=zone).astimezone(timezone.utc)
