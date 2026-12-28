"""Date d'un rendez-vous en francais, sans dependre des locales du systeme."""

from datetime import datetime
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Europe/Paris"

_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre"]
_PLACES = {
    "Europe/Paris": "de Paris",
    "Europe/Brussels": "de Bruxelles",
    "Europe/Zurich": "de Zurich",
    "Europe/London": "de Londres",
    "Indian/Reunion": "de La Réunion",
    "Indian/Mauritius": "de Maurice",
    "Indian/Mayotte": "de Mayotte",
    "Indian/Antananarivo": "de Madagascar",
    "America/Martinique": "de la Martinique",
    "America/Guadeloupe": "de la Guadeloupe",
    "America/Cayenne": "de Guyane",
    "America/Montreal": "de Montréal",
    "America/Toronto": "de Toronto",
    "America/New_York": "de New York",
    "Pacific/Noumea": "de Nouméa",
    "Pacific/Tahiti": "de Tahiti",
}


def valid_timezone(name: str | None) -> str | None:
    """Le nom IANA s'il est connu, sinon None."""
    if not name:
        return None
    try:
        ZoneInfo(name)
    except Exception:
        return None
    return name


def _moment(local: datetime) -> str:
    day = "1er" if local.day == 1 else str(local.day)
    return (f"{_DAYS[local.weekday()]} {day} {_MONTHS[local.month - 1]} {local.year}"
            f" à {local.hour} h {local.minute:02d}")


def _zone_label(name: str, local: datetime) -> str:
    if name in _PLACES:
        return f"heure {_PLACES[name]}"
    minutes = int(local.utcoffset().total_seconds() // 60)
    hours, rest = divmod(abs(minutes), 60)
    offset = f"UTC{'-' if minutes < 0 else '+'}{hours}" + (f":{rest:02d}" if rest else "")
    city = name.rsplit("/", 1)[-1].replace("_", " ")
    return f"heure de {city} ({offset})"


def format_appointment(starts_at: datetime, owner_tz: str | None, prospect_tz: str | None = None) -> str:
    """« lundi 4 janvier 2027 à 9 h 00, heure de La Réunion », plus l'heure du prospect si elle differe."""
    owner_name = valid_timezone(owner_tz) or DEFAULT_TIMEZONE
    local = starts_at.astimezone(ZoneInfo(owner_name))
    text = f"{_moment(local)}, {_zone_label(owner_name, local)}"

    prospect_name = valid_timezone(prospect_tz)
    if prospect_name:
        theirs = starts_at.astimezone(ZoneInfo(prospect_name))
        if theirs.utcoffset() != local.utcoffset():
            text += f" (soit {_moment(theirs)}, {_zone_label(prospect_name, theirs)})"
    return text
