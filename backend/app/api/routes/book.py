"""Public booking flow routes — no authentication required."""

import json as _json
import logging
from datetime import datetime, date, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import asyncpg
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

from app.api.models.booking import (
    PublicCalendarResponse,
    PublicQuestionResponse,
    QualifyRequest,
    QualifyResponse,
    AvailableSlotsResponse,
    SlotItem,
    ConfirmBookingRequest,
    ConfirmBookingResponse,
)
from app.database.crud import calendar as calendar_crud
from app.database.crud import question as question_crud
from app.database.crud import lead as lead_crud
from app.database.crud import qualification_rule as rule_crud
from app.database.crud import booking as booking_crud
from app.database.crud import availability as availability_crud
from app.database.crud import user as user_crud
from app.core.jobs.booking_notification import notify_owner
from app.core.utils.french_date import valid_timezone

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/book", tags=["book"])

# Delai minimal entre la reservation et le rendez-vous.
MIN_NOTICE = timedelta(hours=2)

# Plus longue periode demandable en une fois : un mois affiche, plus ses bords.
MAX_RANGE_DAYS = 45


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _bookable(all_slots: list[datetime]) -> list[datetime]:
    """Ecarte les creneaux passes ou a moins de MIN_NOTICE."""
    earliest = _now() + MIN_NOTICE
    return [s for s in all_slots if s >= earliest]


async def _owner_bookings(pool, owner_id, all_slots: list[datetime], slot_duration: int) -> list[dict]:
    if not all_slots:
        return []
    return await booking_crud.list_busy(
        pool, user_id=owner_id, start=min(all_slots),
        end=max(all_slots) + timedelta(minutes=slot_duration),
    )


def _slots_between(availabilities: list[dict], start: date, end: date, slot_duration: int, admin_tz: str) -> list[datetime]:
    """Creneaux theoriques encore reservables, du jour `start` au jour `end` inclus (jours du proprietaire)."""
    from app.core.utils.availability import generate_slots
    by_day: dict = {}
    for a in availabilities:
        if a.get("is_active"):
            by_day.setdefault(a["day_of_week"], a)
    slots: list[datetime] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() in by_day:
            slots += generate_slots(by_day[day.weekday()], slot_duration=slot_duration, target_date=day, admin_tz=admin_tz)
    return _bookable(slots)


async def _own_booking(pool, lead_id, starts_at: datetime) -> Optional[dict]:
    """RDV deja confirme par ce prospect a cette heure : un double clic n'est pas un conflit."""
    bookings = await booking_crud.list_by_lead(pool, lead_id=lead_id)
    return next((b for b in bookings if b["status"] == "confirmed" and b["starts_at"] == starts_at), None)


def _confirmation(booking: dict, gcal_event_id: Optional[str] = None) -> ConfirmBookingResponse:
    return ConfirmBookingResponse(
        booking_id=str(booking["id"]),
        lead_id=str(booking["lead_id"]),
        calendar_id=str(booking["calendar_id"]),
        starts_at=booking["starts_at"],
        ends_at=booking["ends_at"],
        status="confirmed",
        gcal_event_id=gcal_event_id or booking.get("gcal_event_id"),
        emails_sent=False,  # handled by automation worker
        created_at=booking["created_at"],
    )


def _slot_taken(available: list[datetime], starts_at: datetime) -> HTTPException:
    next_slots = [s.isoformat() for s in available if s > starts_at][:5]
    return HTTPException(status_code=409, detail={"code": "slot_taken", "next_available_slots": next_slots})


def get_pool(request: Request):
    return request.app.state.pool


async def _get_active_calendar(pool, slug: str) -> dict:
    """Fetch calendar by slug, raise 404/410 as appropriate."""
    calendar = await calendar_crud.get_by_slug(pool, slug)
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")
    if calendar.get("status") == "inactive":
        raise HTTPException(status_code=410, detail="Calendar is no longer active")
    return calendar


async def _get_qualified_lead(pool, lead_id: str, calendar_id: str) -> dict:
    """Fetch lead, raise 404 if missing, 403 if not qualified."""
    leads = await lead_crud.list(pool, calendar_id=calendar_id, limit=1, offset=0)
    # Get lead by id — use get_detail since no get_by_id CRUD exists
    lead = await lead_crud.get_detail(pool, lead_id=lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if lead.get("status") not in ("qualifie", "booke"):
        raise HTTPException(status_code=403, detail="Lead is not qualified")
    return lead


# ---------------------------------------------------------------------------
# GET /api/book/{slug}
# ---------------------------------------------------------------------------

@router.get("/{slug}", response_model=PublicCalendarResponse)
async def get_public_calendar(slug: str, request: Request):
    pool = get_pool(request)
    calendar = await _get_active_calendar(pool, slug)
    questions = await question_crud.list_by_calendar(pool, calendar_id=str(calendar["id"]))
    owner = await user_crud.get_by_id(pool, user_id=calendar["user_id"])

    return PublicCalendarResponse(
        calendar_id=str(calendar["id"]),
        name=calendar["name"],
        description=calendar.get("description"),
        slot_duration=calendar["slot_duration"],
        timezone=(owner or {}).get("timezone") or "Europe/Paris",
        questions=[
            PublicQuestionResponse(
                id=str(q["id"]),
                label=q["label"],
                type=q["type"],
                options=_json.loads(q["options"]) if isinstance(q.get("options"), str) else q.get("options"),
                position=q["position"],
                required=q["required"],
            )
            for q in questions
        ],
    )


# ---------------------------------------------------------------------------
# POST /api/book/{slug}/qualify
# ---------------------------------------------------------------------------

@router.post("/{slug}/qualify", response_model=QualifyResponse)
async def qualify_lead(slug: str, body: QualifyRequest, request: Request):
    pool = get_pool(request)
    calendar = await _get_active_calendar(pool, slug)
    calendar_id = str(calendar["id"])

    # Convert answers to plain dicts for CRUD
    answers = [{"question_id": a.question_id, "value": a.value} for a in body.answers]

    # Validate that referenced question_ids exist
    existing_questions = await question_crud.list_by_calendar(pool, calendar_id=calendar_id)
    existing_ids = {str(q["id"]) for q in existing_questions}
    for a in answers:
        if a["question_id"] not in existing_ids:
            raise HTTPException(status_code=422, detail=f"Unknown question_id: {a['question_id']}")

    # Blacklist: reject previously non-qualified leads
    import json
    existing = await lead_crud.get_by_email_and_calendar(pool, email=body.email, calendar_id=calendar_id)
    if existing and existing.get("status") == "non_qualifie":
        return QualifyResponse(
            lead_id=str(existing["id"]),
            status="non_qualifie",
            is_new=False,
            qualified=False,
        )

    # Upsert lead
    if existing:
        update_fields: dict = {"answers": json.dumps(answers)}
        # Only update source/UTM if provided (don't overwrite existing tracking)
        if body.source and not existing.get("source"):
            update_fields["source"] = body.source
        if body.utm_source and not existing.get("utm_source"):
            update_fields["utm_source"] = body.utm_source
        if body.utm_medium and not existing.get("utm_medium"):
            update_fields["utm_medium"] = body.utm_medium
        if body.utm_campaign and not existing.get("utm_campaign"):
            update_fields["utm_campaign"] = body.utm_campaign
        lead = await lead_crud.update(pool, lead_id=existing["id"], fields=update_fields)
        is_new = False
    else:
        lead = await lead_crud.create(
            pool,
            calendar_id=calendar_id,
            first_name=body.first_name,
            last_name=body.last_name,
            email=str(body.email),
            phone=body.phone,
            answers=json.dumps(answers),
            source=body.source,
            utm_source=body.utm_source,
            utm_medium=body.utm_medium,
            utm_campaign=body.utm_campaign,
        )
        is_new = True

    lead_id = lead["id"]

    # Evaluate qualification rules
    rules = await rule_crud.list_by_calendar(pool, calendar_id=calendar_id)
    is_qualified = _evaluate_qualification(rules, answers)
    new_status = "qualifie" if is_qualified else "non_qualifie"

    await lead_crud.update(pool, lead_id=lead_id, fields={"status": new_status})

    # Notify via Telegram on new leads
    if is_new:
        import asyncio
        from app.core.services.telegram_service import notify_new_lead
        asyncio.create_task(notify_new_lead(
            first_name=body.first_name,
            last_name=body.last_name,
            email=str(body.email),
            phone=body.phone,
            source=body.source,
            utm_medium=body.utm_medium,
            utm_campaign=body.utm_campaign,
            calendar_name=calendar.get("name", ""),
            is_qualified=is_qualified,
        ))

    return QualifyResponse(
        lead_id=str(lead_id),
        status=new_status,
        is_new=is_new,
        qualified=is_qualified,
    )


def _evaluate_qualification(rules: list[dict], answers: list[dict]) -> bool:
    """Evaluate disqualification rules. Returns True if qualified (no rule triggered)."""
    from app.core.utils.qualification_rule import evaluate_qualification
    return evaluate_qualification(rules, answers)


# ---------------------------------------------------------------------------
# GET /api/book/{slug}/slots
# ---------------------------------------------------------------------------

@router.get("/{slug}/slots", response_model=AvailableSlotsResponse)
async def get_available_slots(
    slug: str,
    request: Request,
    date: str = Query(..., description="YYYY-MM-DD"),
    to: Optional[str] = Query(None, description="Dernier jour inclus, YYYY-MM-DD ; absent : un seul jour"),
    lead_id: str = Query(..., alias="leadId"),
):
    pool = get_pool(request)
    calendar = await _get_active_calendar(pool, slug)
    calendar_id = str(calendar["id"])

    # Validate date param
    try:
        target_date = datetime.strptime(date, "%Y-%m-%d").date()
        last_date = datetime.strptime(to, "%Y-%m-%d").date() if to else target_date
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    if not 0 <= (last_date - target_date).days <= MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"Invalid range. At most {MAX_RANGE_DAYS} days.")

    # Verify lead is qualified
    await _get_qualified_lead(pool, lead_id=lead_id, calendar_id=calendar_id)

    # Get admin timezone from user table
    admin_user = await user_crud.get_by_id(pool, user_id=calendar["user_id"])
    admin_tz = admin_user.get("timezone", "Europe/Paris") if admin_user else "Europe/Paris"

    availabilities = await availability_crud.list_by_calendar(pool, calendar_id=calendar_id)
    slot_duration = calendar["slot_duration"]
    all_slots = _slots_between(availabilities, target_date, last_date, slot_duration, admin_tz)
    if not all_slots:
        return AvailableSlotsResponse(date=date, slot_duration=slot_duration, slots=[])

    existing_bookings = await _owner_bookings(pool, calendar["user_id"], all_slots, slot_duration)

    # Fetch GCal blocked events (non-blocking)
    gcal_events: list[dict] = []
    try:
        from app.database.crud import calendar_sync as calendar_sync_crud
        gcal_sync = await calendar_sync_crud.get_by_calendar(pool, calendar_id)
        if gcal_sync and gcal_sync.get("status") == "connected":
            from app.core.services.google_calendar import fetch_events
            result = fetch_events(gcal_sync["access_token"], sync_token=gcal_sync.get("sync_token"))
            gcal_events = result.get("events", [])
    except Exception:
        logger.warning("GCal fetch failed for calendar %s — proceeding without gcal events", calendar_id)

    # Compute available slots
    available = _compute_available_slots(all_slots, existing_bookings, gcal_events, slot_duration)

    return AvailableSlotsResponse(
        date=date,
        slot_duration=slot_duration,
        slots=[
            SlotItem(
                starts_at=s if s.tzinfo else s.replace(tzinfo=timezone.utc),
                ends_at=(s + timedelta(minutes=slot_duration)) if s.tzinfo else (s + timedelta(minutes=slot_duration)).replace(tzinfo=timezone.utc),
            )
            for s in available
        ],
    )


def _to_utc_naive(dt: datetime) -> datetime:
    """Normalize any datetime to naive UTC for consistent comparison."""
    if dt.tzinfo:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _compute_available_slots(
    all_slots: list[datetime],
    bookings: list[dict],
    gcal_events: list[dict],
    slot_duration: int,
) -> list[datetime]:
    """Remove booked and gcal-blocked slots. Returns sorted list of available starts (preserving original tzinfo)."""
    delta = timedelta(minutes=slot_duration)
    booked = [
        (_to_utc_naive(b["starts_at"]), _to_utc_naive(b.get("ends_at") or b["starts_at"] + delta))
        for b in bookings if b.get("starts_at")
    ]

    available = []

    for slot_start in all_slots:
        s_naive = _to_utc_naive(slot_start)
        slot_end_naive = s_naive + delta

        # Skip if booked
        if any(s_naive < end and slot_end_naive > start for start, end in booked):
            continue

        # Skip if overlaps with any gcal event
        blocked = False
        for event in gcal_events:
            raw_start = event.get("start", {}).get("dateTime") or event.get("start", {}).get("date")
            raw_end = event.get("end", {}).get("dateTime") or event.get("end", {}).get("date")
            if not raw_start or not raw_end:
                continue
            try:
                ev_start = _to_utc_naive(datetime.fromisoformat(raw_start))
                ev_end = _to_utc_naive(datetime.fromisoformat(raw_end))
                if s_naive < ev_end and slot_end_naive > ev_start:
                    blocked = True
                    break
            except ValueError:
                continue

        if not blocked:
            available.append(slot_start)

    return sorted(available)


# ---------------------------------------------------------------------------
# POST /api/book/{slug}/confirm
# ---------------------------------------------------------------------------

@router.post("/{slug}/confirm", response_model=ConfirmBookingResponse, status_code=201)
async def confirm_booking(slug: str, body: ConfirmBookingRequest, request: Request, background: BackgroundTasks):
    pool = get_pool(request)
    calendar = await _get_active_calendar(pool, slug)
    calendar_id = str(calendar["id"])

    # Verify lead is qualified
    lead = await _get_qualified_lead(pool, lead_id=body.lead_id, calendar_id=calendar_id)

    # Parse starts_at
    try:
        starts_at = datetime.fromisoformat(body.starts_at)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid starts_at format. Use ISO 8601 with timezone.")
    if starts_at.tzinfo is None:
        raise HTTPException(status_code=400, detail="Invalid starts_at format. Use ISO 8601 with timezone.")

    slot_duration = calendar["slot_duration"]
    ends_at = starts_at + timedelta(minutes=slot_duration)

    already = await _own_booking(pool, body.lead_id, starts_at)
    if already:
        return _confirmation(already)

    # Get admin timezone — le jour demande est celui du proprietaire
    admin_user = await user_crud.get_by_id(pool, user_id=calendar["user_id"])
    admin_tz = admin_user.get("timezone", "Europe/Paris") if admin_user else "Europe/Paris"
    target_date = starts_at.astimezone(ZoneInfo(admin_tz)).date()

    # Verify slot is still available
    availabilities = await availability_crud.list_by_calendar(pool, calendar_id=calendar_id)
    all_slots = _slots_between(availabilities, target_date, target_date, slot_duration, admin_tz)
    if not all_slots:
        raise HTTPException(status_code=409, detail="No availability on selected date")

    existing_bookings = await _owner_bookings(pool, calendar["user_id"], all_slots, slot_duration)

    gcal_events: list[dict] = []
    gcal_sync = None
    try:
        from app.database.crud import calendar_sync as calendar_sync_crud
        gcal_sync = await calendar_sync_crud.get_by_calendar(pool, calendar_id)
        if gcal_sync and gcal_sync.get("status") == "connected":
            from app.core.services.google_calendar import fetch_events
            result = fetch_events(gcal_sync["access_token"], sync_token=gcal_sync.get("sync_token"))
            gcal_events = result.get("events", [])
    except Exception:
        logger.warning("GCal fetch failed for calendar %s — proceeding without gcal events", calendar_id)

    available = _compute_available_slots(all_slots, existing_bookings, gcal_events, slot_duration)

    if starts_at not in available:
        # Le premier de deux clics a pu aboutir pendant cette verification
        already = await _own_booking(pool, body.lead_id, starts_at)
        if already:
            return _confirmation(already)
        raise _slot_taken(available, starts_at)

    # Create booking — la base refuse le second de deux confirmations simultanees
    prospect_tz = valid_timezone(body.timezone)
    try:
        booking = await booking_crud.create(
            pool,
            lead_id=body.lead_id,
            calendar_id=calendar_id,
            starts_at=starts_at,
            ends_at=ends_at,
            gcal_event_id=None,
            prospect_timezone=prospect_tz,
        )
    except asyncpg.exceptions.ExclusionViolationError:
        already = await _own_booking(pool, body.lead_id, starts_at)
        if already:
            return _confirmation(already)
        taken = await _owner_bookings(pool, calendar["user_id"], all_slots, slot_duration)
        raise _slot_taken(_compute_available_slots(all_slots, taken, gcal_events, slot_duration), starts_at)

    # Update lead status to booked
    from uuid import UUID as _UUID
    await lead_crud.update(pool, lead_id=_UUID(body.lead_id), fields={"status": "booke"})

    # Non-blocking: push to Google Calendar
    gcal_event_id: Optional[str] = None
    if gcal_sync and gcal_sync.get("status") == "connected":
        try:
            from app.core.services.google_calendar import push_event
            result = push_event(
                gcal_sync["access_token"],
                {
                    "id": booking["id"],
                    "start_time": starts_at,
                    "end_time": ends_at,
                    "prospect_email": lead.get("email"),
                    "prospect_name": f"{lead.get('first_name', '')} {lead.get('last_name', '')}".strip(),
                },
            )
            gcal_event_id = result.get("google_event_id")
            if gcal_event_id:
                await booking_crud.update(
                    pool,
                    booking_id=str(booking["id"]),
                    gcal_event_id=gcal_event_id,
                    status=None,
                    cancel_reason=None,
                )
        except Exception:
            logger.warning("GCal push failed for booking %s — non-blocking", booking["id"])

    # Schedule automations (all notifications go through automations — no hardcoded emails)
    try:
        from app.core.jobs.automation_log import schedule_automation, cancel_pending_for_lead

        # Cancel "sans_booking" automations (prospect has booked)
        await cancel_pending_for_lead(pool, lead_id=body.lead_id, triggers=["coordonnees_sans_booking", "qualifie_sans_booking"])

        # Schedule "booking_confirme" automations
        await schedule_automation(pool, lead_id=body.lead_id, trigger="booking_confirme", calendar_id=calendar_id, booking=dict(booking))

        # Schedule "avant_rdv" automations
        await schedule_automation(pool, lead_id=body.lead_id, trigger="avant_rdv", calendar_id=calendar_id, booking=dict(booking))

        # Schedule "apres_rdv" automations
        await schedule_automation(pool, lead_id=body.lead_id, trigger="apres_rdv", calendar_id=calendar_id, booking=dict(booking))
        # Execute instant automations (delay=0) immediately
        from app.core.jobs.automation_log import process_automation_queue
        await process_automation_queue(pool)
    except Exception as e:
        logger.warning("Automation scheduling failed for booking %s: %s", booking["id"], e)

    # Apres la reponse : previent le proprietaire sans retarder la reservation
    background.add_task(notify_owner, pool, lead_id=body.lead_id, owner=admin_user,
                        calendar_name=calendar.get("name", ""), starts_at=starts_at)

    return _confirmation(booking, gcal_event_id)
