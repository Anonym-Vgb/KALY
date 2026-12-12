from datetime import datetime, timedelta, timezone
import pytest

from class_session_service import (
    normalize_class_invite_ids,
    parse_class_schedule,
    validate_class_duration,
)


def test_parse_class_schedule_assumes_burkina_utc():
    now = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    assert parse_class_schedule("2026-12-12T11:00", now) == "2026-12-12T11:00:00+00:00"


def test_parse_class_schedule_rejects_too_soon():
    now = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="cinq minutes"):
        parse_class_schedule("2026-12-12T10:04", now)


def test_parse_class_schedule_rejects_more_than_90_days():
    now = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="90 jours"):
        parse_class_schedule("2027-04-01T10:00", now)


def test_invite_ids_are_unique_and_ordered():
    assert normalize_class_invite_ids(["4", "4", "8", 2]) == [4, 8, 2]


def test_invite_ids_reject_bad_values_and_limits():
    with pytest.raises(ValueError):
        normalize_class_invite_ids(["x"])
    with pytest.raises(ValueError, match="maximum"):
        normalize_class_invite_ids(list(range(1, 33)))


@pytest.mark.parametrize("duration", [15, 30, 45, 60, 90, 120, 180])
def test_duration_options(duration):
    assert validate_class_duration(str(duration)) == duration


def test_duration_rejects_arbitrary_value():
    with pytest.raises(ValueError):
        validate_class_duration("999")
