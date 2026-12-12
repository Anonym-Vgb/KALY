"""Pure validation helpers for scheduled KALYTRON classroom sessions.

Kept outside app.py so date and invite validation can be tested without Flask,
PostgreSQL or a running campus instance.
"""
from datetime import datetime, timedelta, timezone


def parse_class_schedule(raw_value, now_utc=None):
    """Parse a datetime-local value and return a UTC ISO timestamp.

    KALYTRON's initial audience is in Burkina Faso (UTC). Naive datetime-local
    values are therefore interpreted as UTC; aware values are converted to UTC.
    Sessions must start at least five minutes in the future and no more than
    ninety days ahead.
    """
    raw = (raw_value or "").strip()
    if not raw:
        raise ValueError("Choisis une date et une heure de début.")
    try:
        value = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        raise ValueError("La date de la séance est invalide.")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)
    now_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if value < now_utc + timedelta(minutes=5):
        raise ValueError("La séance doit être programmée au moins cinq minutes à l'avance.")
    if value > now_utc + timedelta(days=90):
        raise ValueError("Tu peux programmer une séance jusqu'à 90 jours à l'avance.")
    return value.isoformat(timespec="seconds")


def normalize_class_invite_ids(raw_values, maximum=30):
    """Return unique positive IDs, rejecting malformed or excessive lists."""
    values = []
    seen = set()
    for raw in raw_values or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValueError("La liste des élèves invités contient un identifiant invalide.")
        if value <= 0:
            raise ValueError("Un identifiant d'élève est invalide.")
        if value not in seen:
            seen.add(value)
            values.append(value)
    if len(values) > maximum:
        raise ValueError(f"Une séance peut accueillir au maximum {maximum} élèves invités.")
    return values


def validate_class_duration(raw_value):
    try:
        duration = int(raw_value)
    except (TypeError, ValueError):
        raise ValueError("Choisis une durée valide.")
    if duration not in (15, 30, 45, 60, 90, 120, 180):
        raise ValueError("La durée doit être comprise parmi les durées proposées.")
    return duration
