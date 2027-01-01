"""Every dashboard card still renders what it used to.

Cards read ``ComponentStatus.metadata`` through ``.get(key, default)``,
so a field that stops being populated does not raise and does not fail a
test - it renders ``0``, ``-`` or blank. A backend modal read
``core_count`` while the health check published ``cpu_count``, and
advertised "0 cores" on every machine until somebody counted.

That is a refactor hazard more than a bug: moving a card between files,
or splitting one that has grown too large, can drop a metric and leave
every existing test green. So each card's rendered field COUNT is
recorded here, and the assertion is one-directional - a card may grow,
but it may not quietly shrink. Counts rather than exact copy, so
rewording a label is not a test failure; losing the label is.

The cards are discovered, not listed, so a stack tests the cards it
actually has. A card with no recorded number belongs to a plugin - plugins
install cards into this package, and cannot edit a file the framework
regenerates - so it need only render something here, and is held to every
other check. The framework's own cards are held to the table by its
repository test suite, so a first-party card can never slip through as a
plugin's.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from typing import Any

import pytest

import app.components.frontend.dashboard.cards as cards_package
from app.services.system.models import ComponentStatus
from tests._fake_runtime import component_status as status
from tests._fake_runtime import HOSTILE_VALUES, Answers, queue_status, worker_status
from tests.components.frontend._tree import texts

# Fields each card renders from an EMPTY metadata payload - its labels,
# its status, and whatever its defaults produce. Empty rather than
# populated because that is the shape every stack agrees on: what a card
# is given varies with which health checks a project runs.
MINIMUM_FIELDS: dict[str, int] = {
    "AICard": 9,
    "AuthCard": 9,
    "BlogCard": 9,
    "BrowserCard": 7,
    "CommsCard": 9,
    "DatabaseCard": 9,
    "DocumentsCard": 9,
    "FinanceCard": 9,
    "InsightsCard": 9,
    "IngressCard": 6,
    "McpCard": 9,
    "MeetingsCard": 7,
    "ObservabilityCard": 6,
    "InferenceCard": 9,
    "PaymentCard": 9,
    "RedisCard": 9,
    "RunnerCard": 9,
    "SchedulerCard": 10,
    "SecretsCard": 7,
    "ServerCard": 9,
    "ServicesCard": 14,
    "StorageCard": 7,
    "WorkerCard": 10,
}


def discovered_cards() -> list[tuple[str, type]]:
    """Every card class this project actually ships."""
    found: list[tuple[str, type]] = []
    for module_info in pkgutil.iter_modules(cards_package.__path__):
        if not module_info.name.endswith("_card"):
            continue
        module = importlib.import_module(
            f"app.components.frontend.dashboard.cards.{module_info.name}"
        )
        for name, obj in vars(module).items():
            if (
                inspect.isclass(obj)
                and name.endswith("Card")
                and obj.__module__ == module.__name__
                and not inspect.isabstract(obj)
            ):
                found.append((name, obj))
    return sorted(found)


CARDS = discovered_cards()
CARD_IDS = [name for name, _ in CARDS]


def rendered(card_cls: type, data: ComponentStatus) -> list[str]:
    return texts(card_cls(data).build())


def test_cards_were_found() -> None:
    """Guard the guard. Discovery that silently found nothing would pass
    every parametrised test below by having none to run."""
    assert CARDS, "no dashboard cards discovered; the module scan drifted"


@pytest.mark.parametrize("name,card_cls", CARDS, ids=CARD_IDS)
def test_it_renders_its_fields_with_no_metadata_at_all(
    name: str, card_cls: type
) -> None:
    """The realistic failure: a health check stops publishing, or a stack
    never ran it. A card must degrade, not crash, drop a field or go blank."""
    fields = rendered(card_cls, status(name))
    least = MINIMUM_FIELDS.get(name, 1)
    assert len(fields) >= least, (
        f"{name} renders {len(fields)} fields, down from {least}. "
        f"A field disappeared. If that was deliberate, lower the number."
    )
    assert all(f.strip() for f in fields)


# Cards that legitimately do not render their component's own status.
# ServicesCard reports the state of each registered service from
# metadata; the aggregate status it is handed is not what it shows.
STATUS_IS_NOT_SHOWN = {"ServicesCard"}


@pytest.mark.parametrize(
    "name,card_cls", [card for card in CARDS if card[0] not in STATUS_IS_NOT_SHOWN]
)
def test_an_unhealthy_component_renders_differently(name: str, card_cls: type) -> None:
    """The card's whole job. If a refactor stops threading status through,
    every card renders healthy forever and the dashboard lies quietly."""
    assert rendered(card_cls, status(name)) != rendered(
        card_cls, status(name, "unhealthy")
    )


@pytest.mark.parametrize("name,card_cls", CARDS, ids=CARD_IDS)
@pytest.mark.parametrize("hostile", HOSTILE_VALUES, ids=repr)
def test_it_builds_when_every_value_is_the_wrong_type(
    name: str, card_cls: type, hostile: object
) -> None:
    """Metadata that is PRESENT and the wrong type, which ``.get`` hands
    straight through:

        RedisCard._get_hit_ratio_display
            return f"{hit_rate:.1f}%"
        ValueError: Unknown format code 'f' for object of type 'str'

    The dashboard then draws "Error loading" in the card's place, and the
    five values that were right go with the one that was not.
    """
    data = status(name)
    data.metadata = Answers(hostile)
    assert rendered(card_cls, data)


def nested(bad: Any) -> list[tuple[str, ComponentStatus]]:
    """Each card that reads inside its metadata or its parts, given the right
    shape outside and ``bad`` within."""
    server = status(
        "backend", performance={"total_requests": 3, "avg_ms": bad, "p95_ms": bad}
    )
    server.sub_components = {
        part: status(part, percent_used=bad) for part in ("cpu", "memory", "disk")
    }
    services = status("services")
    services.sub_components = {
        "auth": status("auth", service_type=bad, dependencies=bad)
    }
    counts = ("queued_jobs", "jobs_ongoing", "jobs_completed", "jobs_failed")
    return [
        ("ServerCard", server),
        ("ServicesCard", services),
        (
            "WorkerCard",
            worker_status(queue_status("system", **dict.fromkeys(counts, bad))),
        ),
        ("DatabaseCard", status("database", file_size_bytes=bad)),
        ("InferenceCard", status("inference", running_models=[{"name": bad}])),
        (
            "DatabaseCard",
            status("database", implementation="postgresql", pg_settings=bad),
        ),
        (
            "SchedulerCard",
            status(
                "scheduler", upcoming_tasks=[{"schedule": bad, "next_run": bad}, bad]
            ),
        ),
    ]


@pytest.mark.parametrize("hostile", HOSTILE_VALUES, ids=repr)
def test_it_builds_when_a_value_inside_is_the_wrong_type(hostile: object) -> None:
    cards = dict(CARDS)
    for name, data in nested(hostile):
        if name in cards:
            assert rendered(cards[name], data), name
