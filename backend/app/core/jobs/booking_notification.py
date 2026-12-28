"""Previent le proprietaire d'un rendez-vous confirme : Telegram, sinon e-mail."""

import asyncio
import json
import logging
from datetime import datetime
from html import escape
from uuid import UUID

import asyncpg

from app.core.services import email_service, telegram_service
from app.core.utils.french_date import format_appointment
from app.database.crud import lead as lead_crud
from app.database.crud import question as question_crud

logger = logging.getLogger(__name__)

_MAX_ANSWER = 300
_MAX_ANSWERS_TEXT = 3000  # Telegram refuse au-dela de 4096 caracteres


async def _labelled_answers(pool: asyncpg.Pool, lead: dict) -> list[tuple[str, str]]:
    answers = lead.get("answers") or []
    while isinstance(answers, str):  # stocke encode deux fois par la route qualify
        answers = json.loads(answers)
    questions = await question_crud.list_by_calendar(pool, calendar_id=lead["calendar_id"])
    labels = {str(q["id"]): q["label"] for q in questions}
    return [
        (labels.get(a.get("question_id"), "Question"), str(a.get("value", ""))[:_MAX_ANSWER])
        for a in answers if a.get("value")
    ]


async def notify_owner(pool: asyncpg.Pool, lead_id: str, owner: dict | None, calendar_name: str, starts_at: datetime) -> None:
    """Ne leve jamais : la reservation est deja acquise."""
    try:
        lead = await lead_crud.get_detail(pool, lead_id=UUID(str(lead_id)))
        name = f"{lead['first_name']} {lead['last_name']}".strip()
        date_str = format_appointment(starts_at, (owner or {}).get("timezone"))
        answers = await _labelled_answers(pool, lead)

        lines, size = [], 0
        for label, value in answers:
            line = f"• {escape(label)} : {escape(value)}"
            size += len(line)
            if size > _MAX_ANSWERS_TEXT:
                lines.append("• (suite sur la fiche du prospect)")
                break
            lines.append(line)
        text = "\n".join([
            "✅ <b>Rendez-vous confirmé</b>",
            f"👤 {escape(name)}",
            f"📱 {escape(lead.get('phone') or '—')}",
            f"📅 {escape(calendar_name or '—')}",
            f"🕐 {escape(date_str)}",
            *lines,
        ])

        try:
            if await telegram_service.notify(text):
                return
        except Exception as e:
            logger.warning("Telegram booking notification failed: %s", type(e).__name__)

        if not owner or not owner.get("email"):
            logger.warning("No owner email to report booking of lead %s", lead_id)
            return
        sent = await asyncio.to_thread(
            email_service.send_booking_notification_to_admin,
            admin_email=owner["email"],
            prospect_name=name,
            prospect_email=lead["email"],
            calendar_name=calendar_name,
            date_str=date_str,
            lead_id=str(lead_id),
            phone=lead.get("phone") or "",
            answers=answers,
        )
        if not sent:
            logger.error("Owner not notified of booking of lead %s", lead_id)
    except Exception as e:
        logger.error("Owner notification failed for lead %s: %s", lead_id, e)
