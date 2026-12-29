"""Alerts: a measure that missed its target for a whole hour.

Speed and cost are looked at hour by hour. Ratings, referrals and sampled claims are too few in one hour, so those use a
longer window, which has to miss the target at the beginning and at the end of the hour.

The times of an alert are the ends of those hours, so checking late or twice gives the same rows. Nothing is sent
anywhere yet. A person sees an alert on the monitoring screen.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from engine.db import owner_connection
from engine.operations.access import Plain
from engine.operations.monitoring import GOALS, HOUR, LABELS, Row, hour_of, misses, read_rows, value_of

# In hours.
WINDOWS = {"p95_seconds": 1, "cost_per_question_usd": 1, "positive_feedback": 24, "referrals": 24, "groundedness": 168}
ENOUGH = 5  # answers, ratings or claims. One slow answer at night is not an outage
LOOK_BACK = 24  # hours to catch up on after the check did not run
LOCK = 7_261_231


class Alert(BaseModel):
    id: int
    metric: Plain
    label: Plain
    unit: Literal["count", "seconds", "share", "dollars"]
    target: float
    observed: float
    at_least: bool
    breached_at: datetime  # the beginning of the first hour that missed the target
    opened_at: datetime
    resolved_at: datetime | None


def _state(name: str, rows: list[Row], start: datetime) -> tuple[bool | None, float | None]:
    """(missed for the whole hour, value at its end). None if too little was measured to say."""
    end, window = start + HOUR, WINDOWS[name] * HOUR
    value, sample = value_of(name, [r for r in rows if end - window <= r.at < end])
    if sample < ENOUGH:
        return None, value
    if WINDOWS[name] > 1:
        before, count = value_of(name, [r for r in rows if start - window <= r.at < start])
        if misses(name, value) and not (count >= ENOUGH and misses(name, before)):
            return None, value  # it has only just crossed the target
    return misses(name, value), value


def check_alerts(now: datetime | None = None) -> int:
    """Open and resolve alerts for every hour that has ended. Returns how many rows changed. Safe to repeat."""
    now = now or datetime.now(UTC)
    first, changed = hour_of(now) - LOOK_BACK * HOUR, 0
    with owner_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        rows = read_rows(db, first - timedelta(hours=max(WINDOWS.values()) + 1))
        for name, goal in GOALS.items():
            last = db.execute("SELECT * FROM alert WHERE metric = %s ORDER BY id DESC LIMIT 1", (name,)).fetchone()
            for start in (first + n * HOUR for n in range(LOOK_BACK)):
                end = start + HOUR
                if last and start < (last["resolved_at"] or last["opened_at"]):
                    continue
                missed, value = _state(name, rows, start)
                is_open = last is not None and last["resolved_at"] is None
                if missed and not is_open:
                    last = db.execute(
                        "INSERT INTO alert (metric, target, observed, breached_at, opened_at) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                        (name, goal.target, value, start, end),
                    ).fetchone()
                    changed += 1
                elif missed is False and is_open:
                    last = db.execute("UPDATE alert SET resolved_at = %s WHERE id = %s RETURNING *", (end, last["id"])).fetchone()
                    changed += 1
    return changed


def list_alerts(limit: int = 50) -> list[Alert]:
    """Open alerts first, then the newest."""
    with owner_connection() as db:
        rows = db.execute(
            "SELECT * FROM alert ORDER BY resolved_at IS NOT NULL, breached_at DESC, id DESC LIMIT %s", (limit,)
        ).fetchall()
    return [
        Alert(**row, label=LABELS[row["metric"]][0], unit=LABELS[row["metric"]][1], at_least=GOALS[row["metric"]].at_least)
        for row in rows
        if row["metric"] in GOALS
    ]
