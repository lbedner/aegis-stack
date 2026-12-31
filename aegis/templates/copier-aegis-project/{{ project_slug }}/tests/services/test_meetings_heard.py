"""The parts a line of a call names: by the names each is said by, strict,
so talk that only uses a part's ordinary word stays plain."""

import pytest

from app.core.ontology.model import ExternalNode, Kind, PartNode, PartOption
from app.core.parts import Category
from app.services.meetings.domains.actions.heard import heard

HEARS = heard(
    (
        PartNode(kind=Kind.COMPONENT, name="scheduler", category=Category.COMPUTE),
        PartNode(kind=Kind.COMPONENT, name="cache", category=Category.DATA),
        PartNode(
            kind=Kind.COMPONENT,
            name="worker",
            category=Category.COMPUTE,
            options=(
                PartOption(
                    name="backend",
                    mode="single",
                    choices=("arq", "taskiq", "dramatiq"),
                    chosen="arq",
                ),
            ),
        ),
        PartNode(kind=Kind.SERVICE, name="finance", category=Category.APP),
        PartNode(kind=Kind.SERVICE, name="finance.ledger", category=Category.APP),
        ExternalNode(name="Plaid"),
    )
)


@pytest.mark.parametrize(
    ("line", "parts"),
    [
        # Each once, in the order said.
        (
            "Redis went down, so the scheduler and Redis both stalled.",
            [("component:cache", "Redis"), ("component:scheduler", "Scheduler")],
        ),
        # An ordinary word is a part only by its full name.
        ("We should talk finance and hire another worker.", []),
        (
            "The finance service syncs from Plaid.",
            [("service:finance", "Finance service"), ("external:Plaid", "Plaid")],
        ),
        # By the tool this stack runs it on, and no other.
        ("arq dropped a job", [("component:worker", "Arq")]),
        ("Taskiq would not have", []),
        # A whole word, in any case; one that folds to no name is talk.
        ("The rediscovery went fine.", []),
        ("THE WORKER is stuck", [("component:worker", "Worker")]),
        ("RED\u0130S is down", []),
        # A part the stack lacks.
        ("Is the deploy agent up?", []),
    ],
)
def test_a_line_names_the_parts_it_says(
    line: str, parts: list[tuple[str, str]]
) -> None:
    assert HEARS.named(line) == parts


def test_only_whole_parts_are_listened_for() -> None:
    assert HEARS.ids == {
        "component:scheduler",
        "component:cache",
        "component:worker",
        "service:finance",
        "external:Plaid",
    }
