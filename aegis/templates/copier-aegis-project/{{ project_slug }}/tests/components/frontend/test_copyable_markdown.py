"""Read-only markdown in the dashboard can be copied.

Schemas and migration bodies render as fenced code in a Flet markdown
control, and selecting text inside one is fiddly to impossible. The
thing a reader wants is the CREATE TABLE statement or the migration
body, so the copy has to hand over the RAW source, not the fenced
markdown that was built to display it.

One control owns that, so no modal grows its own copy logic.
"""

from types import SimpleNamespace

import flet as ft
import pytest

from app.components.frontend.controls.markdown import CODE_THEME, copyable_markdown
from tests.components.frontend._fakes import FakePage
from tests.components.frontend._tree import found

SCHEMA = "CREATE TABLE user (\n    id INTEGER NOT NULL\n);"
RENDERED = f"```sql\n{SCHEMA}\n```"


@pytest.mark.parametrize(
    ("value", "copy_text", "copied"),
    [(RENDERED, SCHEMA, SCHEMA), ("# Just markdown", None, "# Just markdown")],
    ids=["fenced", "plain"],
)
def test_the_button_copies_the_raw_source_and_says_so(
    value: str, copy_text: str | None, copied: str
) -> None:
    """Pasting ```sql into a SQL client is useless, and a button with no
    feedback gets pressed twice."""
    page = FakePage()
    control = copyable_markdown(value, copy_text=copy_text)

    (button,) = found(control, ft.IconButton)
    button.on_click(SimpleNamespace(page=page))

    assert page.clipboard == copied
    assert len(page.opened) == 1


def test_the_body_is_the_house_markdown_and_still_selectable() -> None:
    """The dashboard renders in either mode, so code is coloured by theme
    role, never by one mode's named highlight theme."""
    control = copyable_markdown(RENDERED, copy_text=SCHEMA)

    (body,) = found(control, ft.Markdown)
    assert body.value == RENDERED
    assert body.code_theme is CODE_THEME
    assert body.md_style_sheet is not None
    assert body.selectable is True
