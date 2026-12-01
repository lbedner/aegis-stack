"""The worker task pattern, detected from the queues' registries.

The same on every engine: ``registry.queue_tasks`` finds the tasks and
each engine's wrapper is unwrapped to the function it runs.
"""

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.components.worker import registry
from app.components.worker.patterns import TASK, Task
from app.core.discovery import present
from app.services.system import patterns
from tests.components._jobs_over_items import (
    answers_behind_a_bust_name,
    awaits_in_a_comprehension,
    busts_each_cache,
    fans_out,
    hands_a_loop_on,
    loops_itself,
    over_a_written_pair,
)


def _findings(func: Any) -> list[str]:
    task = Task("q", func.__name__, func)
    return [r.key for r in TASK.rules if not r.exempt(task) and not r.check(task)]


def test_every_registered_task_is_an_instance() -> None:
    registered = {
        f"{queue}.{name}"
        for queue in registry.discover_worker_queues()
        for name in registry.queue_tasks(queue)
    }
    assert {i.label for i in patterns.report(TASK).instances} == registered


def test_a_services_task_is_registered_only_where_the_service_is() -> None:
    """A task handing its work to a service the stack lacks would reach
    nothing (the thin-task rule), so the queue leaves it out there."""
    registered = {
        name
        for queue in registry.discover_worker_queues()
        for name in registry.queue_tasks(queue)
    }
    for task, service in (
        ("extract_document_task", "app.services.documents"),
        ("mail_import_task", "app.services.mail"),
        ("embed_files_task", "app.services.rag"),
        ("measure_load_cost_task", "app.services.system.load_cost"),
        ("run_evals_task", "app.services.ai.domains.evals.jobs"),
        ("generate_evals_task", "app.services.ai.domains.evals.jobs"),
        ("fold_conversation_task", "app.services.ai.domains.chat.summary"),
        ("score_conversation_task", "app.services.ai.domains.chat.sentiment"),
    ):
        assert (task in registered) == present(service), task
    # A picture shared in chat, read into its paste index with documents'.
    reads = present("app.services.ai.domains.chat.pastes") and present(
        "app.services.documents"
    )
    assert ("read_photo_task" in registered) == reads


def test_every_rule_says_why() -> None:
    assert all(rule.why for rule in TASK.rules)


def test_arguments_that_are_not_json_are_flagged() -> None:
    class Account(BaseModel):
        id: int

    async def charge(account: Account) -> dict[str, int]:
        """Takes a model across the broker."""
        return {"id": account.id}

    assert "json-args" in _findings(charge)


def test_str_enums_and_keyword_extras_cross_as_json() -> None:
    from enum import StrEnum

    class Kind(StrEnum):
        CPU = "cpu"

    async def run(ctx: dict[str, Any], kind: Kind, **kwargs: Any) -> dict[str, str]:
        """arq's shape: a context dict, an enum, and keyword extras."""
        return {"kind": kind}

    assert "json-args" not in _findings(run)


def test_a_json_object_result_passes_and_a_bare_any_does_not() -> None:
    async def typed() -> dict[str, Any]:
        """Returns a JSON object."""
        return {}

    async def untyped() -> Any:
        """Returns anything."""
        return None

    assert "json-result" not in _findings(typed)
    assert "json-result" in _findings(untyped)


def test_a_log_line_is_not_work() -> None:
    import logging

    logger = logging.getLogger(__name__)

    async def ping() -> dict[str, str]:
        """Answers, and logs that it did."""
        logger.debug("ping")
        return {"status": "ok"}

    assert "thin" not in _findings(ping)


def test_the_canonical_example_follows_every_rule_and_step() -> None:
    report = patterns.report(TASK)
    if not report.instances:
        return
    assert report.canonical is not None
    assert report.canonical.findings == []


def test_a_job_over_many_items_queues_a_task_each() -> None:
    """Serial work in a job, or in what it calls, waits item by item where
    the queue would run them at once."""
    assert "fan-out" in _findings(loops_itself)
    assert "fan-out" in _findings(hands_a_loop_on)
    assert "fan-out" in _findings(awaits_in_a_comprehension)
    assert "fan-out" not in _findings(fans_out)


def test_a_loop_over_a_written_handful_is_not_many_items() -> None:
    assert "fan-out" not in _findings(over_a_written_pair)


def test_a_wrapper_named_for_a_bust_that_does_work_is_serial() -> None:
    assert "fan-out" in _findings(answers_behind_a_bust_name)


def test_busting_each_items_cache_is_bookkeeping() -> None:
    """A cache bust per item (``cache.invalidate``, or a project's own
    ``invalidate_*``) costs less than the task queued to do it, and the
    view must not read stale between the refresh and that task."""
    assert "fan-out" not in _findings(busts_each_cache)


def test_fan_out_points_at_the_loop() -> None:
    rule = next(r for r in TASK.rules if r.key == "fan-out")
    task = Task("q", "hands_a_loop_on", hands_a_loop_on)

    (where,) = rule.evidence(task) if rule.evidence else []

    path, line = where.rsplit(":", 1)
    assert path.endswith("tests/components/_jobs_over_items.py")
    assert "await _answer(item)" in Path(path).read_text().splitlines()[int(line) - 1]


def test_a_new_serial_job_holds_the_change() -> None:
    """Gated: a new place blocks ``patterns check --strict``; the known ones
    stand as debt."""
    assert next(r for r in TASK.rules if r.key == "fan-out").gate
