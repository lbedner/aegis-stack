"""The status dot, in its two forms.

``status_dot()`` is the bare circle - a cell marker, no words. ``StatusDot``
is the labelled form: the same circle with its meaning spelled out beside
it, which is what the dashboard actually shows wherever a state needs
naming (Bills & Income's streams, the Budget tab's Fixed / Non-monthly
rows, an import's scheduled and errored counts).

The labelled form is a CONTROL rather than a helper returning a bare
Container on purpose: a caller that wants "the house dot" should be able
to reach for a name, and anything checking that a surface uses it should
be able to ask, instead of recognising a circle by its pixel size.
"""

from app.components.frontend.controls import StatusDot, status_dot
from app.components.frontend.dashboard.modals import modal_sections
from app.components.frontend.theme import AegisTheme as Theme


def test_the_bare_dot_is_a_circle_of_the_given_size() -> None:
    dot = status_dot(Theme.Colors.SUCCESS, size=12)
    assert (dot.width, dot.height, dot.border_radius) == (12, 12, 6)
    assert dot.bgcolor == Theme.Colors.SUCCESS


def test_the_labelled_dot_says_its_state_in_its_own_colour() -> None:
    """The colour IS the state; a grey word beside a red dot says two
    different things at once."""
    dot = StatusDot("2 errors", Theme.Colors.ERROR, "Could not be placed.")

    circle, word = dot.content.controls
    assert circle.width == circle.height == circle.border_radius * 2
    assert circle.bgcolor == Theme.Colors.ERROR
    assert (word.value, word.color) == ("2 errors", Theme.Colors.ERROR)
    assert dot.tooltip == "Could not be placed."


def test_the_modal_sections_helper_returns_the_same_control() -> None:
    """The finance tabs call the helper, the import dialog calls the
    control. They have to be the same thing, or "the house dot" is
    two recipes that drift."""
    built = modal_sections.status_dot("Detected", Theme.Colors.INFO, "A guess.")
    assert isinstance(built, StatusDot)
    assert built.label == "Detected"
