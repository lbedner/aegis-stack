"""Blueprints: named preset configurations driving the shared selection engine.

A blueprint only pre-fills answers: it runs the real ``run_project_selection``
engine (headlessly for ``--blueprint --no-interactive``, via the journal in the
guided flow), so its output is exactly what a user answering the same way would
get. These tests assert that equivalence, the gallery wiring, and the promise
that every shipped blueprint resolves to a legal stack.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from aegis.blueprints import BLUEPRINTS
from aegis.blueprints.spec import Blueprint, QKeys, blueprint_selection
from aegis.cli import guided
from aegis.cli.build_plan import BuildPlan, resolve_build_plan
from aegis.cli.guided import (
    GuidedSelectionUI,
    run_guided_init_flow,
    run_guided_selection,
)
from aegis.cli.interactive import ProjectSelection
from aegis.core.component_utils import extract_base_component_name, split_bracket_list
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES

# One count of the guided questions for every flow test: it grows with each
# component or service, and a private copy here went stale when deploy came.
from .test_guided import _DECLINE_ALL
from .test_utils import run_aegis_command

FINANCE = BLUEPRINTS["finance"]


def _blueprint(name: str = "bad", **answers: Any) -> Blueprint:
    return Blueprint(
        slug=name,
        title=f"Blueprint {name}",
        description="A preset.",
        components=(),
        services=(),
        answers=answers,
    )


def test_an_answer_to_no_question_is_refused() -> None:
    """It used to fall back to the screen's default in silence, so a typo
    shipped a blueprint that quietly built the wrong stack."""
    with pytest.raises(ValueError, match=r"unknown answer key\(s\): ai_provider\."):
        _blueprint(ai_provider=("ollama",))


def test_screens_and_constants_stay_in_step() -> None:
    """No screen asks under a raw string a blueprint could never target, and
    no constant is declared for a question no screen asks."""
    source = Path(inspect.getfile(guided)).read_text()
    assert not re.search(r'qkey="[a-z_]+"', source)
    asked = {getattr(QKeys, name) for name in re.findall(r"QKeys\.([A-Z_]+)", source)}
    assert asked - {QKeys.ALL} == set(QKeys.ALL)


def _options(state: ProjectSelection, service: str) -> set[str]:
    """The bracket options of the resolved ``service``, if any."""
    for name in state.services:
        if name.startswith(f"{service}["):
            return set(split_bracket_list(name.partition("[")[2].removesuffix("]")))
    return set()


# Declared answer -> how to see it in the resolved selection. Only keys with
# an unambiguous mapping; a blueprint's own test covers the rest.
_HONORED: dict[str, Callable[[ProjectSelection, Any], bool]] = {
    QKeys.SCHEDULER_BACKEND: lambda st, v: st.scheduler_backend == v,
    QKeys.DATABASE_ENGINE: lambda st, v: st.database_engine == v,
    QKeys.AI_FRAMEWORK: lambda st, v: v in _options(st, "ai"),
    QKeys.AI_STORAGE: lambda st, v: v in _options(st, "ai"),
    QKeys.AI_PROVIDERS: lambda st, v: set(v) <= _options(st, "ai"),
    QKeys.AUTH_LEVEL: lambda st, v: v in _options(st, "auth"),
}


@pytest.mark.parametrize("slug", sorted(BLUEPRINTS))
def test_a_shipped_blueprint_builds_what_it_declares(slug: str) -> None:
    """Its parts exist, and they and its answers survive resolution: one can
    be spelled right, reach its screen, and still not."""
    blueprint = BLUEPRINTS[slug]
    components, services = set(blueprint.components), set(blueprint.services)
    assert components <= COMPONENTS.keys()
    assert services <= SERVICES.keys()

    state = blueprint_selection(blueprint)
    plan = resolve_build_plan(
        "bp-check", state.components, state.scheduler_backend, state.services, "3.13"
    )

    assert components <= {extract_base_component_name(c) for c in plan.components}
    assert services <= {name.partition("[")[0] for name in plan.services}
    for key, value in blueprint.answers.items():
        if value and key in _HONORED:
            assert _HONORED[key](state, value), f"{key}={value!r} is not in {state}"


def test_the_finance_selection() -> None:
    assert blueprint_selection(FINANCE) == ProjectSelection(
        # The worker bundles redis by the engine's own rule.
        components=["redis", "worker", "scheduler[sqlite]", "database[sqlite]"],
        services=["finance", "ai[sqlite,pydantic-ai,ollama]"],
        scheduler_backend="sqlite",
        database_engine="sqlite",
        database_added_by_scheduler=True,
    )


def test_a_seeded_pass_leaves_a_trail_that_a_reset_clears() -> None:
    """The answers are journaled like keypresses, which is what makes the
    sidebar, esc and replay work. Esc on the review starts over from none."""
    ui = GuidedSelectionUI(keys=iter(()))
    ui.set_blueprint(FINANCE)
    run_guided_selection(ui)
    assert {"Worker ✓ arq", "Finance ✓", "Auth ✗"} <= set(ui.breadcrumbs)

    ui.reset_selection()

    assert ui.breadcrumbs == []
    assert ui.pop_answer() is False


# The second door, the gallery, and its first row: lands on the review.
_PICK = ["down", "\r", "\r"]


@pytest.mark.parametrize(
    ("keys", "blueprint", "builds_finance"),
    [
        (["\r"], FINANCE, True),
        ([*_PICK, "\r"], None, True),
        # Esc on the review undoes the one decision made, the blueprint:
        # picked again it does not compound, left it leaves nothing.
        ([*_PICK, "esc", *_PICK, "\r"], None, True),
        ([*_PICK, "esc", "\r", *_DECLINE_ALL, "\r"], None, False),
        (["\r", *_DECLINE_ALL, "\r"], None, False),
    ],
)
def test_the_guided_flow(
    monkeypatch: pytest.MonkeyPatch,
    keys: list[str],
    blueprint: Blueprint | None,
    builds_finance: bool,
) -> None:
    """The page on what every stack has is for someone assembling one; a
    blueprint's user is not, and answers nothing but the review."""
    ui = GuidedSelectionUI(keys=keys)
    core_pages: list[bool] = []
    monkeypatch.setattr(ui, "show_core_stack", lambda: core_pages.append(True))

    plan, _ = run_guided_init_flow("demo", "3.13", ui=ui, blueprint=blueprint)

    assert core_pages == ([] if builds_finance else [True])
    if builds_finance:
        assert plan.services == ["finance", "ai[sqlite,pydantic-ai,ollama]"]
        assert set(plan.components) == {
            "backend",
            "database[sqlite]",
            "inference",
            "redis",
            "scheduler[sqlite]",
            "worker",
        }
    else:
        assert (plan.services, plan.components) == ([], [])


def _review(ui: GuidedSelectionUI, plan: BuildPlan) -> None:
    assert ui.show_review(plan) == "build"


def _building(ui: GuidedSelectionUI, plan: BuildPlan) -> None:
    ui.show_building(plan)
    reporter = ui.build_reporter(plan)
    reporter.step("render", "Rendering project files")
    reporter.done("render")


def _done(ui: GuidedSelectionUI, plan: BuildPlan) -> None:
    ui.show_done(plan, "/tmp/demo", "uvx aegis-stack init demo", project_map="")


@pytest.mark.parametrize("show", [_review, _building, _done])
@pytest.mark.parametrize(("blueprint", "sidebar"), [(FINANCE, False), (None, True)])
def test_a_blueprint_has_no_selections_worth_a_sidebar(
    monkeypatch: pytest.MonkeyPatch,
    show: Callable[[GuidedSelectionUI, BuildPlan], None],
    blueprint: Blueprint | None,
    sidebar: bool,
) -> None:
    ui = GuidedSelectionUI(keys=["\r"])
    if blueprint is not None:
        ui.set_blueprint(blueprint)
    painted: set[bool] = set()
    frame = ui._frame

    def spy(body: Any, hints: Any, *, sidebar: bool = True) -> Any:
        painted.add(sidebar)
        return frame(body, hints, sidebar=sidebar)

    monkeypatch.setattr(ui, "_frame", spy)
    show(ui, resolve_build_plan("demo", [], "memory", [], "3.13"))
    assert painted == {sidebar}


@pytest.mark.parametrize(
    ("keys", "chosen"),
    [
        (["\r"], None),
        (_PICK, FINANCE),
        # Esc goes back to the doors, on the one that was opened.
        (["down", "\r", "esc", "up", "\r"], None),
    ],
)
def test_two_doors_then_the_gallery(keys: list[str], chosen: Blueprint | None) -> None:
    assert GuidedSelectionUI(keys=keys).choose_blueprint() is chosen


@pytest.mark.parametrize(
    ("roster", "cursor", "shown"),
    [
        # What each contains, without selecting it.
        (
            [FINANCE],
            0,
            ["Personal finance", "Worker · Scheduler · Database · AI · Finance"],
        ),
        # Taller than the terminal, it scrolls to the focused row.
        (
            [_blueprint(str(i)) for i in range(30)],
            29,
            ["27-30 of 30", *(f"Blueprint {i}" for i in range(26, 30))],
        ),
    ],
)
def test_the_gallerys_rows(
    roster: list[Blueprint], cursor: int, shown: list[str]
) -> None:
    ui = GuidedSelectionUI(keys=iter(()))
    console = Console(width=78, record=True)
    console.print(ui._gallery_body(roster, cursor, 24))
    lines = [line.strip(" ▸") for line in console.export_text().splitlines()]
    assert [line for line in lines if re.search(r"\d|·|finance$", line)] == shown


def test_the_blueprints_command_lists_them_and_says_how_to_use_one() -> None:
    result = run_aegis_command("blueprints")
    assert result.success
    lines = [line.strip() for line in result.stdout.splitlines()]
    assert "finance  Personal finance" in lines
    assert "Includes: worker, scheduler, database, ai, finance" in lines
    assert "aegis init my-app --blueprint <name>" in lines


def test_an_unknown_blueprint_stops_before_generation(tmp_path: Path) -> None:
    result = run_aegis_command(
        "init", "bp-test", "--blueprint", "nope", "-o", str(tmp_path), "-y"
    )
    assert result.returncode == 1
    assert (
        result.stderr
        == f"Unknown blueprint: nope. Available: {', '.join(BLUEPRINTS)}\n"
    )
    assert not list(tmp_path.iterdir())
