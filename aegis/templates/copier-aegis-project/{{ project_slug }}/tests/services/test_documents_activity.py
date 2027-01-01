"""Extraction jobs as the Activity tab's rows: whose they are, and one
sentence for where each is."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.services.documents.domains.extraction.activity import (
    ActivityRow,
    activity_rows,
    age_label,
    extraction_summary,
)

NOW = datetime(2026, 9, 2, 20, 0, tzinfo=UTC)


def _ago(**span: int) -> str:
    return (NOW - timedelta(**span)).isoformat()


def _job(**fields: Any) -> dict[str, Any]:
    """Document 1's extraction, running, with ``fields`` changed."""
    return {
        "job_id": "a",
        "name": "documents-extract:1",
        "status": "running",
        "started_at": _ago(seconds=5),
        **fields,
    }


def _row(**fields: Any) -> ActivityRow:
    (row,) = activity_rows([_job(**fields)], {1: "Executed POA"}, now=NOW)
    return row


@pytest.mark.parametrize(
    ("result", "said"),
    [
        ({"read": 7}, "7 pages extracted"),
        ({"read": 1}, "1 page extracted"),
        ({"read": 5, "unread": 2}, "5 of 7 pages extracted"),
        ({"read": 0, "unread": 0, "skipped": 3}, "Already extracted"),
        ({"read": 0, "unread": 7}, "0 of 7 pages extracted"),
    ],
)
def test_a_run_says_what_it_extracted(result: dict[str, int], said: str) -> None:
    assert extraction_summary(result) == said


@pytest.mark.parametrize(
    ("started_at", "said"),
    [
        (_ago(seconds=5), "just now"),
        (_ago(minutes=4), "4m ago"),
        (_ago(hours=3), "3h ago"),
        (_ago(days=2), "2d ago"),
        # A record from before the store kept timestamps: nothing, no guess.
        ("", ""),
    ],
)
def test_an_age_is_in_the_coarsest_unit_that_says_something(
    started_at: str, said: str
) -> None:
    assert age_label(started_at, NOW) == said


@pytest.mark.parametrize(
    ("job", "detail", "flags"),
    [
        ({"label": "Reading page 3 of 10"}, "Reading page 3 of 10", {"running"}),
        ({"label": "Queued..."}, "Queued...", {"running", "queued"}),
        (
            {"label": "Queued...", "started_at": _ago(minutes=2)},
            "Queued for 2m, no worker has picked it up",
            {"running", "queued", "stalled"},
        ),
        # An unknown age is not a long one.
        ({"label": "Queued...", "started_at": ""}, "Queued...", {"running", "queued"}),
        ({"status": "done", "result": {"read": 10}}, "10 pages extracted", set()),
        # Pages a model refused are no success, however the job ended.
        (
            {"status": "done", "result": {"read": 5, "unread": 2}},
            "5 of 7 pages extracted",
            {"incomplete"},
        ),
        (
            {"status": "failed", "error": "model not found"},
            "model not found",
            {"failed"},
        ),
    ],
    ids=["reading", "queued", "stalled", "ageless", "done", "incomplete", "failed"],
)
def test_a_row_says_where_its_job_is(
    job: dict[str, Any], detail: str, flags: set[str]
) -> None:
    row = _row(**job)

    assert row.detail == detail
    states = ("running", "failed", "queued", "stalled", "incomplete")
    assert {state for state in states if getattr(row, state)} == flags


def test_the_newest_run_is_first_and_each_names_its_document() -> None:
    """Two runs of one document are only tellable apart by when they ran.
    Another service's job is not this tab's business."""
    rows = activity_rows(
        [
            _job(job_id="old", started_at=_ago(hours=2)),
            _job(job_id="new", started_at=_ago(minutes=1)),
            _job(job_id="gone", name="documents-extract:7", started_at=_ago(days=1)),
            _job(job_id="other", name="finance-import:x.csv"),
        ],
        {1: "Executed POA"},
        now=NOW,
    )

    assert [(row.job_id, row.title, row.when) for row in rows] == [
        ("new", "Executed POA", "1m ago"),
        ("old", "Executed POA", "2h ago"),
        ("gone", "Document 7", "1d ago"),
    ]
