"""timeWindowMin is FUNCTIONAL — duration bands size the MAIN block.

Previously stored-but-inert: a 10-minute and a 120-minute request produced
byte-identical workouts. Now the validated window (5..120, default 50) maps to a
deterministic band that caps the MAIN exercise count and nudges set volume, so a
short session is genuinely shorter than an extended one over the SAME safe pool.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kg.ingest import load_graph
from kg.models import (
    DEFAULT_TIME_WINDOW_MIN,
    MAX_TIME_WINDOW_MIN,
    MIN_TIME_WINDOW_MIN,
    RecommendationRequest,
)
from kg.runtime import recommend
from kg.tracks import duration_band

JORDAN = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
ROLE = "role_coach"
GROUNDED_ASK = "upper body push and pull session"


def _main(resp):
    block = next((b for b in resp.workout if b.phase == "main"), None)
    return block.exercises if block else []


def _plan(t: int):
    return recommend(
        load_graph(),
        RecommendationRequest(memberId=JORDAN, ask=GROUNDED_ASK, timeWindowMin=t),
        practitioner_id=COACH,
        role_id=ROLE,
    )


def test_ten_and_one_twenty_minute_requests_differ():
    short, extended = _main(_plan(10)), _main(_plan(120))
    assert short and extended, "both windows must still synthesize a plan"
    # The short window holds strictly fewer MAIN exercises than the extended one.
    assert len(short) < len(extended), (
        f"10-min ({len(short)}) must be smaller than 120-min ({len(extended)})"
    )


def test_short_window_trims_volume_per_exercise():
    assert _main(_plan(10))[0].sets < _main(_plan(120))[0].sets


def test_bands_are_monotonic_in_main_count():
    counts = [len(_main(_plan(t))) for t in (10, 30, 60, 120)]
    assert counts == sorted(counts), f"main count must not shrink as the window grows: {counts}"


def test_duration_band_thresholds():
    assert duration_band(10).name == "short"
    assert duration_band(45).name == "compact"
    assert duration_band(60).name == "standard"
    assert duration_band(120).name == "extended"


def test_time_window_out_of_range_is_rejected_at_the_edge():
    for bad in (MIN_TIME_WINDOW_MIN - 1, 0, MAX_TIME_WINDOW_MIN + 1, 999):
        with pytest.raises(ValidationError):
            RecommendationRequest(memberId=JORDAN, ask="x", timeWindowMin=bad)


def test_default_window_applies_when_omitted():
    # No window -> the default band (standard) governs; mirrors an explicit 50.
    omitted = _main(
        recommend(
            load_graph(),
            RecommendationRequest(memberId=JORDAN, ask=GROUNDED_ASK),
            practitioner_id=COACH,
            role_id=ROLE,
        )
    )
    explicit = _main(_plan(DEFAULT_TIME_WINDOW_MIN))
    assert len(omitted) == len(explicit)
