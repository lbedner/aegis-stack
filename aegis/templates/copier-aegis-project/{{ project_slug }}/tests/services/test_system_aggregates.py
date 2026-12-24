"""What the twin holds of each outside system, as figures
(``system.outside``): its parts by kind, its tables by schema, its
functions by auth and by whether they still run, its crons by schedule.
One call answers what a walk of the system's nodes would."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.aggregates import declared
from app.components.database import outside as kept_outside
from app.core.ontology.model import (
    AppNode,
    Edge,
    EdgeKind,
    FunctionNode,
    TableNode,
)

NODES = [
    TableNode(name="public.users"),
    TableNode(name="public.orders"),
    TableNode(name="llm.agents"),
    TableNode(name="public.active_users", view=True),
    FunctionNode(name="send-sms", type="edge-function", auth="service-role"),
    FunctionNode(name="tts", type="edge-function", auth="none", schedule="0 * * * *"),
    FunctionNode(name="voice-onboarding", type="edge-function", active=False),
    FunctionNode(name="add_points", type="rpc", auth="required"),
    FunctionNode(name="nightly", type="cron", schedule="0 4 * * *"),
    FunctionNode(name="hourly", type="cron", schedule="0 * * * *"),
    FunctionNode(name="also-nightly", type="cron"),
    AppNode(name="coach"),
]


async def test_each_outside_system_in_figures(outside_db: AsyncSession) -> None:
    calls = [
        Edge(source="app:coach", target=f"function:{name}", kind=EdgeKind.CALLS)
        for name in ("send-sms", "add_points")
    ]
    # The job that reads the system in calls it too, and is no app.
    reader = Edge(source="job:twin", target="external:shop", kind=EdgeKind.CALLS)
    await kept_outside.keep("shop", NODES, [reader, *calls])

    read = await declared()["system.outside"].read(outside_db, None)
    # A system, then its own figures: keyed a figure first, then the
    # system, a script ranked the one system where it meant its apps, on
    # a call and in most replays (2026-12-19).
    found = read.systems["shop"]

    assert found.by_kind == {
        "table": 4,
        "edge-function": 3,
        "rpc": 1,
        "cron": 4,  # the three, and the edge function with a schedule
        "app": 1,
    }
    assert found.tables_by_schema == {"public": 3, "llm": 1}
    assert found.views == 1
    assert found.functions_by_auth == {
        "edge-function": {"service-role": 1, "none": 1, "unset": 1},
        "rpc": {"required": 1},
        # A cron's figures are every cron's: the scheduled edge function's
        # too, as ``by_kind`` counts it.
        "cron": {"unset": 3, "none": 1},
    }
    assert found.retired == {"edge-function": 1}
    # A cron is whatever runs on a schedule: an edge function with one of
    # its own is one too. Counted as crons alone, fifty crons were said to
    # run on fifty-two schedules (2026-12-19); the two figures add up.
    assert found.crons_by_type == {"cron": 3, "edge-function": 1}
    assert found.crons_by_schedule == {
        "0 4 * * *": 1,
        "0 * * * *": 2,
        "unset": 1,
    }
    # Asked which app uses the most functions, she counted an app node's
    # edges (cut at a hundred); asked which functions nobody calls, no
    # list was whole enough to say (2026-12-16).
    assert found.calls_by_app == {"coach": 2}
    assert found.uncalled == {"edge-function": 2, "cron": 4}


async def test_with_nothing_read_there_are_no_systems(outside_db: AsyncSession) -> None:
    found = await declared()["system.outside"].read(outside_db, None)

    assert found.systems == {}


def test_the_map_names_every_figure_by_its_key() -> None:
    """She guessed a figure's key (``found.get("shop")``), printed the
    whole answer in a second script to find it, and drew its card in a
    third from figures typed back in (2026-12-16): the map named what each
    figure counts, never what it is called."""
    import re

    from app.core.ontology.summary import outside_reads
    from app.services.system.outside_figures import OutsideFigures, SystemFigures

    named = set(re.findall(r"[a-z]+(?:_[a-z]+)*", outside_reads("hq")))

    assert not set(SystemFigures.model_fields) - named - {"retired"}
    assert set(OutsideFigures.model_fields) <= named
    assert "retired and uncalled (each by type)" in outside_reads("hq")


def test_a_script_sees_each_aggregates_figures_by_name() -> None:
    """The tool was typed ``Listed | BaseModel``, an empty shape to a
    script, under text saying each read's shape is typed and not to print
    one to look: asked for a ranking, the first script printed the whole
    answer in nine turns of eleven (2026-12-19). Its return names every
    aggregate's own figures, and its text says which is which."""
    from typing import get_args, get_type_hints

    from app.core.tools import get_tool, load_tools
    from app.services.system.outside_figures import OutsideFigures

    load_tools()
    tool = get_tool("aggregate")
    assert tool is not None
    served = tool.served  # as a script is handed it, wrappers and all
    assert OutsideFigures in get_args(get_type_hints(served)["return"])
    assert "system.outside: OutsideFigures" in (served.__doc__ or "")
