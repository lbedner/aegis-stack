"""The status table and the diagram skip a refresh that changes nothing.

The cards learned this first (see test_dashboard_card_reuse). These two
surfaces were still rebuilding wholesale on every cycle: the table
constructs a fresh ``DataTable``, and the diagram clears its canvas, its
node stack and its node map before redrawing.

Measured before this existed, with eighteen components reported twice
with identical statuses:

    status table : 231 controls,  1 survived the refresh
    diagram      : 173 controls, 11 survived

and the rendered text was identical both times. 392 control objects
discarded every thirty seconds, per connected session, to show exactly
what was already on screen.

Unlike the cards, these two are rebuilt as a whole rather than per
component, so the win here is skipping the cycle entirely when the
component set is unchanged - which in the steady state is every cycle.
"""

from __future__ import annotations

import pytest

from app.components.frontend.dashboard.diagram.diagram_view import DiagramView
from app.components.frontend.dashboard.status_overview import StatusOverviewPanel
from app.core.constants import ComponentName, ServiceName
from tests._fake_runtime import HOSTILE_VALUES, Answers
from tests._fake_runtime import component_status as st
from tests.components.frontend._tree import texts, walk


COMPONENTS = {
    "backend": st("backend"),
    "database": st("database", size="12 MB"),
    "redis": st("redis"),
}


def survivors(before: list[object], after: list[object]) -> int:
    return sum(1 for x in after if any(x is y for y in before))


View = StatusOverviewPanel | DiagramView


@pytest.fixture(params=[StatusOverviewPanel, DiagramView])
def view(request: pytest.FixtureRequest) -> View:
    """Each surface, drawn once."""
    surface: View = request.param()
    surface.update_components(COMPONENTS)
    return surface


class TestAnUnchangedRefreshIsSkipped:
    def test_the_controls_survive(self, view: View) -> None:
        """Identity is the property: Flet only sends a small diff when
        the objects it already knows about are still there."""
        before = list(walk(view))

        view.update_components(dict(COMPONENTS))
        after = list(walk(view))

        assert survivors(before, after) == len(after), (
            f"{type(view).__name__} rebuilt "
            f"{len(after) - survivors(before, after)} of {len(after)} controls "
            f"for a refresh that changed nothing"
        )

    def test_what_it_shows_is_unchanged(self, view: View) -> None:
        """Skipping the rebuild must not skip the content."""
        before = texts(view)

        view.update_components(dict(COMPONENTS))

        assert texts(view) == before


class TestAChangedRefreshStillRedraws:
    def test_a_status_flip_redraws(self, view: View) -> None:
        """The skip is an optimisation, not a freeze. A component going
        down has to reach the screen.

        Identity rather than text, because the diagram carries status as
        node colour and its rendered strings do not move at all.
        """
        before = list(walk(view))

        view.update_components(dict(COMPONENTS, redis=st("redis", "unhealthy")))

        assert survivors(before, list(walk(view))) < len(before)

    def test_the_table_shows_the_new_state_in_words(self) -> None:
        """The table does render status as text, so it must change."""
        view = StatusOverviewPanel()
        view.update_components(COMPONENTS)
        before = texts(view)

        view.update_components(dict(COMPONENTS, redis=st("redis", "unhealthy")))

        assert texts(view) != before

    def test_a_new_component_is_rendered(self, view: View) -> None:
        view.update_components(dict(COMPONENTS, worker=st("worker")))

        assert any("worker" in t.lower() for t in texts(view))

    def test_a_departed_component_leaves(self, view: View) -> None:
        remaining = {k: v for k, v in COMPONENTS.items() if k != "redis"}
        view.update_components(remaining)

        assert not any("redis" in t.lower() for t in texts(view))

    def test_metadata_alone_is_enough_to_redraw(self, view: View) -> None:
        """A component can change without changing status; the cached
        comparison has to see the whole payload, not just the state."""
        before = list(walk(view))

        view.update_components(dict(COMPONENTS, database=st("database", size="13 MB")))

        assert survivors(before, list(walk(view))) < len(before)


@pytest.mark.parametrize("hostile", HOSTILE_VALUES, ids=repr)
def test_a_value_of_the_wrong_type_costs_no_component_its_place(
    view: View, hostile: object
) -> None:
    """These two are drawn whole, so one component that raised would leave
    every other as it was."""
    names = [*ComponentName, *(f"service_{name}" for name in ServiceName)]
    board = {str(name): st(str(name)) for name in names}
    for status in board.values():
        status.metadata = Answers(hostile)

    view.update_components(board)

    assert any("worker" in text.lower() for text in texts(view))
