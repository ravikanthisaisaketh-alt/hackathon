"""Date helpers. AP runs on IST; surveillance weeks start on Monday."""
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def ist_today() -> date:
    return datetime.now(IST).date()


def week_start(d: date) -> date:
    """Monday of the week containing d."""
    return d - timedelta(days=d.weekday())


def last_complete_week_start(today: date | None = None) -> date:
    """Monday of the most recent fully elapsed Mon-Sun week."""
    return week_start(today or ist_today()) - timedelta(days=7)
