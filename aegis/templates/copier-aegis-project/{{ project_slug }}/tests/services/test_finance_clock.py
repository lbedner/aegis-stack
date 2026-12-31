"""The finance service reads one calendar clock.

``date.today()`` is the host's local date; models, imports, the demo seed
and the scheduler are on UTC. Mixing them made the insight rules flag a
bill as missed that the seed had dated as due today, for the hours each
evening when the two dates differ. ``current_date`` is the only source.
"""

from datetime import UTC, datetime
from pathlib import Path
import time

import pytest

from app.services.finance.utils import current_date
from tests.core.test_time import CLOCK_READS


@pytest.mark.real_clock
@pytest.mark.skipif(not hasattr(time, "tzset"), reason="no way to move the host's zone")
def test_current_date_is_the_utc_date_wherever_the_host_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two zones 26 hours apart: whatever the time, one of them is on
    another date than UTC."""
    seen = set()
    try:
        with monkeypatch.context() as patch:
            # 14 hours ahead and 12 behind, needing no zone files.
            for zone in ("UTC-14", "UTC+12"):
                patch.setenv("TZ", zone)
                time.tzset()
                seen.add((current_date(), datetime.now(UTC).date()))
    finally:
        time.tzset()

    assert all(told == utc for told, utc in seen), seen


def test_finance_tests_date_things_by_the_finance_calendar() -> None:
    """A test that drives finance code seeds and checks dates by
    ``current_date`` (pinned by the conftest), never the real clock: the
    real one drifts away from whatever the service was told today is."""
    tests_root = Path(__file__).resolve().parents[1]
    offenders = [
        str(p.relative_to(tests_root))
        for p in tests_root.rglob("test_*.py")
        if p.resolve() != Path(__file__).resolve()
        and "app.services.finance" in (text := p.read_text())
        and any(
            read in line
            for line in text.splitlines()
            if not line.lstrip().startswith("#")
            for read in CLOCK_READS
        )
    ]
    assert offenders == [], f"real-clock dates in finance tests: {offenders}"
