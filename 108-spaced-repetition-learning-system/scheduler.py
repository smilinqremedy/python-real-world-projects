"""
Spaced-Repetition Scheduling Algorithms:
1. Simple Progressive Interval Scheduler (1d -> 3d -> 7d -> 14d -> 30d; reset on miss).
2. SM-2 Adaptive Spaced-Repetition Algorithm (SuperMemo 2) updating ease factor,
   repetition streak, and inter-review interval from 0-5 recall quality ratings.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class ScheduleUpdate:
    repetitions: int
    interval_days: int
    ease_factor: float
    next_review_date: str
    algorithm: str


_SIMPLE_LADDER = (1, 3, 7, 14, 30, 60)


def schedule_simple_interval(
    current_repetitions: int,
    quality: int,
    review_date: date | None = None,
) -> ScheduleUpdate:
    """
    Simple fixed-ladder interval algorithm.
    Quality >= 3 counts as a correct recall and advances one rung; < 3 resets to 1 day.
    """
    if not 0 <= quality <= 5:
        raise ValueError("Quality rating must be between 0 and 5.")
    today = review_date or date.today()
    if quality < 3:
        reps = 0
        interval = 1
    else:
        reps = current_repetitions + 1
        idx = min(reps - 1, len(_SIMPLE_LADDER) - 1)
        interval = _SIMPLE_LADDER[idx]

    next_date = (today + timedelta(days=interval)).isoformat()
    return ScheduleUpdate(
        repetitions=reps,
        interval_days=interval,
        ease_factor=2.5,
        next_review_date=next_date,
        algorithm="simple",
    )


def schedule_sm2(
    current_repetitions: int,
    current_interval: int,
    current_ease: float,
    quality: int,
    review_date: date | None = None,
) -> ScheduleUpdate:
    """
    SM-2 Spaced-Repetition Algorithm.
    - quality in [0..5]: >=3 is successful recall; <3 resets repetition streak to 0 and interval to 1 day.
    - ease_factor updates via: EF' = EF + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), clamped >= 1.3.
    - Intervals: 1st success = 1 day, 2nd success = 6 days, subsequent = round(I_{n-1} * EF').
    """
    if not 0 <= quality <= 5:
        raise ValueError("Quality rating must be between 0 and 5.")
    today = review_date or date.today()

    new_ease = current_ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    new_ease = round(max(1.3, new_ease), 4)

    if quality < 3:
        new_reps = 0
        new_interval = 1
    else:
        new_reps = current_repetitions + 1
        if new_reps == 1:
            new_interval = 1
        elif new_reps == 2:
            new_interval = 6
        else:
            new_interval = max(1, round(current_interval * new_ease))

    next_date = (today + timedelta(days=new_interval)).isoformat()
    return ScheduleUpdate(
        repetitions=new_reps,
        interval_days=new_interval,
        ease_factor=new_ease,
        next_review_date=next_date,
        algorithm="sm2",
    )
