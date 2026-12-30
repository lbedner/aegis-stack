"""htmx, the optional web frontend, beside the Flet one every stack has.

It is typed FRONTEND, not infrastructure, and each place that offers, lists or
previews a stack's parts says so.
"""

import pytest
from rich.console import Console

from aegis.cli.build_plan import BuildPlan
from aegis.cli.guided import GuidedSelectionUI
from aegis.cli.interactive import get_interactive_infrastructure_components
from aegis.commands.components import components_command
from aegis.commands.init import _show_config_and_confirm
from aegis.core.dependency_resolver import DependencyResolver
from aegis.core.template_generator import TemplateGenerator
from aegis.i18n import t


def _plan() -> BuildPlan:
    return BuildPlan(
        project_name="t",
        components=["backend", "frontend", "worker", "htmx"],
        services=[],
        scheduler_backend="memory",
    )


def _row(out: str, label: str) -> str:
    return next(line for line in out.splitlines() if label in line)


def test_it_is_offered_and_listed_as_a_frontend(
    capsys: pytest.CaptureFixture[str],
) -> None:
    offered = [spec.name for spec in get_interactive_infrastructure_components()]
    assert "htmx" in offered

    components_command()
    listed = capsys.readouterr().out
    infrastructure, frontends = listed.split(t("components.frontend_title"))
    assert "  htmx " in frontends
    assert "  htmx " not in infrastructure


def test_a_plan_files_each_part_once_and_the_core_nowhere() -> None:
    assert (_plan().frontend, _plan().infrastructure) == (["htmx"], ["worker"])


@pytest.mark.parametrize("guided", [False, True])
def test_a_preview_does_not_call_it_infrastructure(
    guided: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    if guided:
        Console(width=100).print(GuidedSelectionUI(keys=[])._review_body(_plan(), None))
    else:
        parts = ["worker", "htmx"]
        _show_config_and_confirm(
            "t", parts, [], TemplateGenerator("t", parts), yes=True
        )
    out = capsys.readouterr().out
    assert "worker" in _row(out, "Infrastructure:")
    assert "htmx" not in _row(out, "Infrastructure:")
    assert "htmx" in _row(out, "Web frontend:")


def test_a_preview_without_it_has_no_line_for_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    generator = TemplateGenerator("t", ["worker"])
    _show_config_and_confirm("t", ["worker"], [], generator, yes=True)
    assert "Web frontend:" not in capsys.readouterr().out


def test_it_brings_deploy() -> None:
    """Overseer's container stats and logs come through deploy's socket proxy."""
    assert set(DependencyResolver.resolve_dependencies(["htmx"])) == {"htmx", "deploy"}
