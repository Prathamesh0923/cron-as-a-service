"""Cron expression parsing, validation and next-run calculation.

Expressions use the standard 5-field format ``minute hour day-of-month month day-of-week``
(plus ``@hourly``-style aliases). Parsing is delegated to Celery's ``crontab`` so that what
we validate is exactly what Celery Beat will schedule. Like Celery, a run happens only when
*all* fields match (day-of-month AND day-of-week).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from celery.schedules import crontab

ALIASES = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

# How far ahead we search for the next run (covers Feb 29 on leap years).
_MAX_SEARCH_DAYS = 366 * 5


class CronError(ValueError):
    pass


@dataclass(frozen=True)
class CronFields:
    minute: str
    hour: str
    day_of_month: str
    month_of_year: str
    day_of_week: str

    def as_crontab(self) -> crontab:
        return crontab(
            minute=self.minute,
            hour=self.hour,
            day_of_month=self.day_of_month,
            month_of_year=self.month_of_year,
            day_of_week=self.day_of_week,
        )


def get_zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronError(f"Unknown timezone: {tz_name!r}") from exc


def parse(expression: str) -> CronFields:
    """Split and validate an expression, returning its five fields."""
    if not expression or not expression.strip():
        raise CronError("Cron expression is required.")
    expr = expression.strip().lower()
    expr = ALIASES.get(expr, expr)
    if expr.startswith("@"):
        raise CronError(f"Unknown alias {expression!r}. Use one of: {', '.join(sorted(ALIASES))}.")
    parts = expr.split()
    if len(parts) != 5:
        raise CronError("Cron expression must have 5 fields: minute hour day-of-month month day-of-week.")
    fields = CronFields(*parts)
    try:
        fields.as_crontab()
    except Exception as exc:  # celery raises ValueError / ParseException subclasses
        raise CronError(f"Invalid cron expression {expression!r}: {exc}") from exc
    return fields


def next_runs(expression: str, tz_name: str = "UTC", after: datetime | None = None, count: int = 1) -> list[datetime]:
    """Return the next ``count`` run times (aware datetimes in UTC) strictly after ``after``."""
    fields = parse(expression)
    zone = get_zone(tz_name)
    sched = fields.as_crontab()
    minutes, hours = sorted(sched.minute), sorted(sched.hour)
    doms, months, dows = sched.day_of_month, sched.month_of_year, sched.day_of_week

    after = after or datetime.now(dt_timezone.utc)
    if after.tzinfo is None:
        raise ValueError("'after' must be timezone-aware")
    start = after.astimezone(zone).replace(second=0, microsecond=0) + timedelta(minutes=1)

    results: list[datetime] = []
    day = start.date()
    for _ in range(_MAX_SEARCH_DAYS):
        celery_dow = (day.weekday() + 1) % 7  # celery: 0 = Sunday
        if day.month in months and day.day in doms and celery_dow in dows:
            for hour in hours:
                for minute in minutes:
                    candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
                    if candidate >= start:
                        results.append(candidate.astimezone(dt_timezone.utc))
                        if len(results) >= count:
                            return results
        day += timedelta(days=1)
    return results


def validate(expression: str, tz_name: str = "UTC") -> CronFields:
    """Validate expression + timezone and ensure the schedule can actually fire."""
    fields = parse(expression)
    get_zone(tz_name)
    if not next_runs(expression, tz_name):
        raise CronError(f"Cron expression {expression!r} never fires.")
    return fields
