"""The guided setup draws the shared selection engine; it has no rules of
its own.

Scripted keys drive ``GuidedSelectionUI`` (no terminal, nothing drawn, the
welcome page skipped) through the real engine. The engine asks about each
optional component in INFRASTRUCTURE_ORDER, then every service in the order
``asked_services`` gives. ``y`` and ``n`` answer; enter takes the focused choice.
"""

from __future__ import annotations

import dataclasses
import io
from operator import methodcaller
from pathlib import Path

import pytest
import typer
from rich.console import Console

import aegis.cli.guided as guided
from aegis.cli.build_plan import BuildPlan
from aegis.cli.guided import (
    _NEON_DOCS_URL,
    GuidedBuildError,
    GuidedSelectionUI,
    _Choice,
    _fit_url,
    run_guided_init_flow,
    run_guided_selection,
)
from aegis.cli.interactive import run_project_selection
from aegis.commands.init import _print_replay
from aegis.constants import ComponentNames
from aegis.core.build_reporter import BuildReporter
from aegis.core.components import COMPONENTS
from aegis.core.plugins.spec import PluginSpec
from aegis.core.selection import build_replay_command
from aegis.core.services import SERVICES
from tests.cli.test_utils import asked_services

# One "no" per optional component: where the service screens start.
_NO_COMPONENTS = ["n"] * len(ComponentNames.INFRASTRUCTURE_ORDER)
_DECLINE_ALL = _NO_COMPONENTS + ["n"] * len(SERVICES)

# What the full flow opens with: enter on Blank canvas.
_BLANK = ["\r"]

_DATABASE = ["n", "n", "y", "\r"]
# The scheduler's own screen offers In-memory, SQLite, PostgreSQL.
_SCHEDULER_POSTGRES = ["n", "y", "right", "right", "\r"]
_TO_AI = ["n"] * asked_services().index("ai")
_AI = _NO_COMPONENTS + _TO_AI + ["y", "\r"]  # and its default framework
_NEXT = ["up", "\r"]  # on a list of many, up wraps to Continue


def _ui(keys: list[str]) -> GuidedSelectionUI:
    """A scripted UI that says no to every screen the script does not reach."""
    return GuidedSelectionUI(keys=keys + _DECLINE_ALL)


class TestSelection:
    @pytest.mark.parametrize(
        ("keys", "components", "services", "accepted"),
        [
            pytest.param([], [], [], [], id="nothing"),
            pytest.param(
                _DATABASE, ["database"], [], ["Database ✓ sqlite"], id="database"
            ),
            pytest.param(
                ["n", "n", "y", "right", "\r", "\r"],
                ["database[postgres]"],
                [],
                ["Database ✓ postgres container"],
                id="database-postgres",
            ),
            pytest.param(
                ["n", "n", "y", "right", "\r", "right", "\r"],
                ["database[neon]"],
                [],
                ["Database ✓ postgres neon"],
                id="database-neon",
            ),
            # It brings redis, whose own screen is then not shown.
            pytest.param(
                ["y", "\r"],
                ["redis", "worker"],
                [],
                ["Worker ✓ arq", "Cache/Broker/Pubsub ✓"],
                id="worker",
            ),
            # What it keeps its jobs in is the stack's database: its host is
            # asked here, and the database gets a crumb of its own.
            pytest.param(
                [*_SCHEDULER_POSTGRES, "\r"],
                ["scheduler[postgres]", "database[postgres]"],
                [],
                ["Scheduler ✓ postgres", "Database ✓ postgres"],
                id="scheduler-postgres",
            ),
            pytest.param(
                [*_SCHEDULER_POSTGRES, "right", "\r"],
                ["scheduler[postgres]", "database[neon]"],
                [],
                ["Scheduler ✓ postgres", "Database ✓ neon"],
                id="scheduler-neon",
            ),
            # The last yes is to the database it needs.
            pytest.param(
                [*_NO_COMPONENTS, "y", "right", "\r", "y"],
                [],
                ["auth[rbac]"],
                ["Database ✓", "Auth ✓ rbac"],
                id="auth",
            ),
            pytest.param(
                _NO_COMPONENTS
                + [
                    "y" if s in ("comms", "insights", "payment") else "n"
                    for s in asked_services()
                ],
                [],
                ["comms", "insights", "payment"],
                ["Comms ✓", "Insights ✓", "Payment ✓"],
                id="services-with-nothing-to-ask",
            ),
            # RAG yes, voice no, then where RAG embeds.
            pytest.param(
                [*_AI, "\r", *_NEXT, "y", "n", "\r"],
                [],
                ["ai[memory,pydantic-ai,public,rag]"],
                ["AI ✓ pydantic-ai memory public rag out"],
                id="ai-rag",
            ),
            pytest.param(
                [*_AI, "right", "\r", *_NEXT, "n", "n"],
                ["database[sqlite]"],
                ["ai[sqlite,pydantic-ai,public]"],
                ["Database ✓ sqlite", "AI ✓ pydantic-ai sqlite public"],
                id="ai-sqlite",
            ),
            pytest.param(
                [*_AI, "right", "right", "\r", *_NEXT, "n", "n", "right", "\r"],
                ["database[neon]"],
                ["ai[postgres,pydantic-ai,public]"],
                ["Database ✓ neon", "AI ✓ pydantic-ai postgres public"],
                id="ai-neon",
            ),
            # The stack has a database: AI keeps to it, and does not ask.
            pytest.param(
                _DATABASE + _NO_COMPONENTS[3:] + [*_TO_AI, "y", "\r", *_NEXT, "n", "n"],
                ["database"],
                ["ai[sqlite,pydantic-ai,public]"],
                ["Database ✓ sqlite", "AI ✓ pydantic-ai public"],
                id="ai-beside-a-database",
            ),
            pytest.param(
                [*_SCHEDULER_POSTGRES, "\r"]
                + _NO_COMPONENTS[3:]
                + [*_TO_AI, "y", "\r", *_NEXT, "n", "n"],
                ["scheduler[postgres]", "database[postgres]"],
                ["ai[postgres,pydantic-ai,public]"],
                [
                    "Scheduler ✓ postgres",
                    "Database ✓ postgres",
                    "AI ✓ pydantic-ai public",
                ],
                id="ai-beside-a-scheduler-on-postgres",
            ),
            # Enter on a provider ticks it, beside the one ticked already.
            pytest.param(
                [*_AI, "\r", "down", "\r", "up", *_NEXT, "n", "n"],
                [],
                ["ai[memory,pydantic-ai,public,openai]"],
                ["AI ✓ pydantic-ai memory public,openai"],
                id="ai-two-providers",
            ),
            # None ticked is the free one.
            pytest.param(
                [*_AI, "\r", " ", *_NEXT, "n", "n"],
                [],
                ["ai[memory,pydantic-ai,public]"],
                ["AI ✓ pydantic-ai memory"],
                id="ai-no-provider",
            ),
            # "s" says no to the components, and still asks about services.
            pytest.param(
                ["s", "y", "right", "\r", "y"],
                [],
                ["auth[rbac]"],
                ["Database ✓", "Auth ✓ rbac"],
                id="skip-to-services",
            ),
            # esc asks the last screen again, and what its answer brought goes.
            pytest.param(["esc"], [], [], [], id="back-at-the-first-screen"),
            pytest.param(["y", "esc"], [], [], [], id="back-to-the-worker"),
            pytest.param(
                ["y", "\r", "esc", "esc", "n"], [], [], [], id="back-past-its-redis"
            ),
            # The screen comes back on PostgreSQL: twice left is In-memory.
            pytest.param(
                [*_SCHEDULER_POSTGRES, "esc", "left", "left", "\r"],
                ["scheduler"],
                [],
                ["Scheduler ✓ memory"],
                id="back-past-its-database",
            ),
        ],
    )
    def test_what_the_keys_select(
        self,
        keys: list[str],
        components: list[str],
        services: list[str],
        accepted: list[str],
    ) -> None:
        ui = _ui(keys)
        state = run_guided_selection(ui)

        assert (state.components, state.services) == (components, services)
        on_postgres = "scheduler[postgres]" in components
        assert state.scheduler_backend == ("postgres" if on_postgres else "memory")
        on_neon = "database[neon]" in components
        assert state.postgres_provider == ("neon" if on_neon else "container")
        # The trail has one crumb a part, whether asked about or brought.
        assert [c for c in ui.breadcrumbs if not c.endswith(" ✗")] == accepted
        assert len(ui.breadcrumbs) == len(_DECLINE_ALL)

    @pytest.mark.parametrize(
        ("keys", "components"),
        [(["f"], []), (["y", "\r", "f"], ["redis", "worker"])],
    )
    def test_finish_says_no_to_the_rest(
        self, keys: list[str], components: list[str]
    ) -> None:
        ui = GuidedSelectionUI(keys=keys)
        state = run_guided_selection(ui)

        assert (state.components, state.services) == (components, [])
        # Each skipped screen is in the trail, so esc can go back to it.
        declined = [c for c in ui.breadcrumbs if c.endswith(" ✗")]
        assert len(declined) == len(_DECLINE_ALL) - len(components)

    def test_quit_aborts(self) -> None:
        with pytest.raises(typer.Abort):
            run_guided_selection(_ui(["q"]))

    def test_the_opening_pages_take_no_scripted_key(self) -> None:
        ui = GuidedSelectionUI(keys=["f"])
        ui.show_welcome()
        ui.show_core_stack()

        assert run_project_selection(ui).components == []


class TestReviewScreen:
    """Each script has the keys its screens read and no more: one screen too
    many runs out of them."""

    @pytest.mark.parametrize(
        ("keys", "yes", "components"),
        [
            pytest.param(
                [*_DATABASE, *_DECLINE_ALL[3:], "\r"], False, ["database"], id="enter"
            ),
            pytest.param(
                [*_DATABASE, *_DECLINE_ALL[3:]], True, ["database"], id="yes-skips-it"
            ),
            pytest.param(
                ["y", "\r", *_DECLINE_ALL[2:], "\r"],
                False,
                ["redis", "worker"],
                id="with-what-a-part-brings",
            ),
            # The last service taken, then not.
            pytest.param(
                [*_DECLINE_ALL[:-1], "y", "esc", "n", "\r"],
                False,
                [],
                id="esc-asks-the-last-again",
            ),
        ],
    )
    def test_the_plan_is_what_was_reviewed(
        self, keys: list[str], yes: bool, components: list[str]
    ) -> None:
        ui = GuidedSelectionUI(keys=_BLANK + keys)
        plan, _ = run_guided_init_flow("demo", "3.13", yes=yes, ui=ui)

        assert (plan.components, plan.services) == (components, [])
        assert plan.template_gen is not None
        assert ("app/core/db.py" in plan.template_files) == ("database" in components)

    def test_f_and_d_open_and_close_the_lists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ui = GuidedSelectionUI(keys=[*_BLANK, "f", "f", "d", "f", "f", "\r"])
        panes: list[str | None] = []
        monkeypatch.setattr(
            ui, "_review_body", lambda plan, pane: panes.append(pane) or ""
        )
        run_guided_init_flow("demo", "3.13", ui=ui)

        assert panes == [None, "files", "deps", "files", None]


class TestBuild:
    """The build runs inside the screen, and DONE closes it."""

    def test_the_build_reports_and_prints_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        built: list[str] = []

        def builder(plan: BuildPlan, reporter: BuildReporter) -> str:
            print("loud generation output")  # would tear the screen
            reporter.step("render", "Rendering project files")
            reporter.done("render")
            reporter.step("deps", "Installing dependencies", "uv sync")
            built.append(plan.project_name)
            return "/tmp/demo"

        keys = iter([*_BLANK, "f", "\r", "\r"])  # finish, build, close DONE
        ui = GuidedSelectionUI(keys=keys)
        run_guided_init_flow("demo", "3.13", ui=ui, builder=builder)

        assert built == ["demo"]
        assert list(keys) == []
        assert "loud generation output" not in capsys.readouterr().out
        assert ui._build_steps == [
            {
                "key": "render",
                "label": "Rendering project files",
                "detail": "",
                "state": "done",
            },
            {
                "key": "deps",
                "label": "Installing dependencies",
                "detail": "uv sync",
                "state": "running",
            },
        ]

    def test_c_copies_the_whole_replay_command(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        copied: list[str] = []
        monkeypatch.setattr(
            guided, "_copy_to_clipboard", lambda text: copied.append(text) or True
        )
        replay = "uvx aegis-stack init demo --components " + "x" * 200  # shown cut
        run_guided_init_flow(
            "demo",
            "3.13",
            ui=GuidedSelectionUI(keys=[*_BLANK, "f", "\r", "c", "\r"]),
            builder=lambda plan, reporter: "/tmp/demo",
            replay_command=lambda plan: replay,
        )

        assert copied == [replay]

    def test_a_failed_build_carries_what_it_printed(self) -> None:
        def builder(plan: BuildPlan, reporter: BuildReporter) -> object:
            print("partial progress line")
            raise RuntimeError("uv sync exploded")

        ui = GuidedSelectionUI(keys=[*_BLANK, "f", "\r"])
        with pytest.raises(GuidedBuildError) as failed:
            run_guided_init_flow("demo", "3.13", ui=ui, builder=builder)

        assert failed.value.log == "partial progress line\n"
        assert isinstance(failed.value.__cause__, RuntimeError)

    def test_the_receipts_replay_command_is_one_line(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("COLUMNS", "60")
        stack = (["database[postgres]", "scheduler[postgres]"], ["ai[rag]"], "3.13")
        _print_replay("demo", *stack)

        lines = capsys.readouterr().out.splitlines()
        assert f"   {build_replay_command('demo', *stack)}" in lines


# What a screen shows ------------------------------------------------------

_WORKER = COMPONENTS["worker"]
_ADD = [_Choice("yes", "Add"), _Choice("no", "Skip")]
_HOSTS = [
    _Choice("container", "Local container"),
    _Choice("neon", "Neon", docs_url=_NEON_DOCS_URL),
]


def _shown(
    choices: list[_Choice],
    cursor: int = 0,
    context: PluginSpec | None = None,
    note: str | None = None,
    width: int = 100,
) -> list[str]:
    """The lines of one question's screen."""
    console = Console(width=width, record=True, file=io.StringIO())
    ui = GuidedSelectionUI(keys=[], console=console)
    console.print(ui._body("Pick one", choices, cursor, context, False, note=note))
    return [line.strip() for line in console.export_text().splitlines()]


@pytest.mark.parametrize(
    ("choices", "cursor", "context", "width", "url"),
    [
        (_ADD, 0, _WORKER, 100, "https://docs.aegis-stack.io/components/worker/"),
        (_ADD, 0, dataclasses.replace(_WORKER, docs_path=""), 100, None),
        # Neon's page shows while Neon is the choice in focus.
        (_HOSTS, 0, None, 100, None),
        (
            _HOSTS,
            1,
            None,
            100,
            "https://docs.aegis-stack.io/components/database/neon/",
        ),
        # Too narrow for it: the page above, whole. A terminal links only the
        # address it can see.
        (_HOSTS, 1, None, 40, "https://docs.aegis-stack.io/components/"),
    ],
)
def test_a_screen_shows_its_docs_page(
    choices: list[_Choice],
    cursor: int,
    context: PluginSpec | None,
    width: int,
    url: str | None,
) -> None:
    text = " ".join(_shown(choices, cursor, context, width=width))

    assert [w for w in text.split() if "://" in w] == ([url] if url else [])
    assert "…" not in text


@pytest.mark.parametrize(
    ("width", "url"),
    [
        (100, _NEON_DOCS_URL),
        (40, "https://docs.aegis-stack.io/components/"),
        (30, "https://docs.aegis-stack.io/"),
    ],
)
def test_an_address_is_cut_to_a_page_above_it(width: int, url: str) -> None:
    assert _fit_url(_NEON_DOCS_URL, width) == url


def test_a_wide_label_gives_the_address_its_own_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """These letters take two cells each, so the label is wider than its length."""
    real = guided._g

    def wide(key: str, default: str, **kwargs: object) -> str:
        label = "ドキュメント:"
        return label if key == "screen.docs" else real(key, default, **kwargs)

    monkeypatch.setattr(guided, "_g", wide)
    lines = _shown(_ADD, context=_WORKER, width=40)

    assert "https://docs.aegis-stack.io/components/" in lines
    assert "…" not in "".join(lines)


def test_an_address_is_plain_text() -> None:
    """A terminal that sees an OSC 8 link stops linking addresses itself, and
    one that cannot draw it then shows no link at all."""
    drawn = io.StringIO()
    console = Console(width=80, file=drawn, force_terminal=True)
    ui = GuidedSelectionUI(keys=[], console=console)
    console.print(ui._body("PostgreSQL host", _HOSTS, 1, None, False))

    assert "\x1b]8;" not in drawn.getvalue()
    assert _NEON_DOCS_URL in drawn.getvalue()


def test_a_note_is_under_its_question() -> None:
    lines = [line for line in _shown(_HOSTS, note="Shared by everything") if line]

    assert lines[:2] == ["Pick one", "Shared by everything"]


def test_only_neon_has_a_page_among_the_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    ui = GuidedSelectionUI(keys=[])
    offered: list[_Choice] = []
    monkeypatch.setattr(
        ui, "_select", lambda prompt, choices, **_: offered.extend(choices) or 0
    )
    ui.choose_postgres_provider("this project")

    pages = {choice.value: choice.docs_url for choice in offered if choice.docs_url}
    assert pages == {"neon": _NEON_DOCS_URL}
    docs = Path(__file__).parents[2] / "docs"
    assert (docs / "components/database/neon.md").is_file()


@pytest.mark.parametrize(
    ("asks", "note"),
    [
        (methodcaller("choose_scheduler_backend"), "One datastore per project"),
        (
            methodcaller("choose_database_engine", "Database"),
            "One datastore per project",
        ),
        (
            methodcaller("choose_postgres_provider", "Scheduler"),
            "One database per project",
        ),
        (methodcaller("configure_ai", "ai"), "One datastore per project"),
    ],
)
def test_choosing_a_database_says_it_is_for_the_whole_project(
    asks: methodcaller, note: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui = GuidedSelectionUI(keys=[])
    notes: list[str | None] = []
    monkeypatch.setattr(
        ui, "_select", lambda *_, note=None, **__: notes.append(note) or 0
    )
    monkeypatch.setattr(ui, "_multi_select", lambda *_, **__: [])
    asks(ui)

    [said] = filter(None, notes)
    assert said.startswith(note)


def test_the_sidebar_groups_components_and_services() -> None:
    # Tall enough for every part: a short one drops the oldest.
    console = Console(width=100, height=80, record=True, file=io.StringIO())
    keys = [*_AI, "right", "\r", *_NEXT, "n", "n"]
    ui = GuidedSelectionUI(keys=keys + _DECLINE_ALL, console=console)
    run_guided_selection(ui)
    console.print(ui._sidebar())

    lines = [line.strip() for line in console.export_text().splitlines()]
    shown = [line for line in lines if line]
    assert shown[:5] == ["COMPONENTS", "Backend", "✓", "Frontend", "✓"]
    # The database AI brought is a component, though a service's screen did it.
    services = shown.index("SERVICES")
    assert shown.index("Database") < services < shown.index("AI")
