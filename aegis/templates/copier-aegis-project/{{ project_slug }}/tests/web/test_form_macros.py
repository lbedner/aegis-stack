"""Form macros: fields that post what they hold, choices, buttons."""

import pytest

from app.components.web_frontend.rendering import templates
from tests.web.dom import none, one, select, text

IMPORT = (
    '{% from "components/macros/form.html" '
    "import action, hidden_fields, primary_button, range_chips, select_field %}"
)


def render(source: str, **context: object) -> str:
    return templates.env.from_string(IMPORT + source).render(**context)


class TestSelectField:
    """The Alpine dropdown binds with ``x-model`` only, so inside a plain
    ``<form hx-post>`` the chosen value was never sent."""

    SOURCE = "{{ select_field('account', 'accounts', name=name) }}"

    def test_a_named_field_posts_its_value(self) -> None:
        field = one(render(self.SOURCE, name="account_id"), 'input[type="hidden"]')
        assert field.get("name") == "account_id"
        assert field.get(":value") == "account"

    def test_an_unnamed_field_stays_script_only(self) -> None:
        none(render(self.SOURCE, name=None), 'input[type="hidden"]')


class TestRangeChips:
    def test_one_exclusive_radio_row(self) -> None:
        html = render("{{ range_chips(((7, '7d'), (30, '1m'), (9999, 'All')), 30) }}")
        chips = select(html, "fieldset label")
        assert [text(c) for c in chips] == ["7d", "1m", "All"]
        radios = select(html, 'input[type="radio"]')
        assert {r.get("name") for r in radios} == {"days"}
        assert [r.get("value") for r in radios if r.get("checked") is not None] == [
            "30"
        ]
        assert "sr-only" in radios[0].get("class")  # the pill is the label

    def test_a_multiple_row_is_a_checklist_of_ticks(self) -> None:
        html = render(
            "{{ range_chips(((10, '10'), (9, '9s'), (8, '8s')), [9, 8],"
            " field='score', aria='Score', multiple=True) }}"
        )
        one(html, "fieldset[data-checklist]")
        none(html, 'input[type="radio"]')
        boxes = select(html, 'input[type="checkbox"]')
        assert {b.get("name") for b in boxes} == {"score"}
        assert [b.get("value") for b in boxes if b.get("checked") is not None] == [
            "9",
            "8",
        ]


class TestHiddenFields:
    SOURCE = "{{ hidden_fields(pairs) }}"

    def test_a_list_sends_its_name_once_per_item(self) -> None:
        """A dialog carries the ticked rows as ``transaction_ids=1&...=2``;
        an empty list sends nothing, so an unset flag is never posted."""
        pairs = [("transaction_ids", [1, 2]), ("show_account", []), ("q", "Gas")]
        sent = [
            (i.get("name"), i.get("value"))
            for i in select(render(self.SOURCE, pairs=pairs), "input")
        ]
        assert sent == [
            ("transaction_ids", "1"),
            ("transaction_ids", "2"),
            ("q", "Gas"),
        ]


def test_a_toggle_action_shows_when_it_is_on() -> None:
    """Wrap, Pause: a pressed action reads as on, as a pressed chip does."""
    html = render('{{ action("Wrap", \'aria-pressed="true"\') }}')
    assert "action" in one(html, "button").get("class").split()  # input.css


def test_a_primary_button_is_as_tall_as_an_action() -> None:
    """Save stands as tall as Read pages: one button height, whichever
    macro drew it."""
    html = render(
        '{{ primary_button("Save") }}{{ action("Read pages", "", "primary") }}'
    )
    save, read = select(html, "button")

    def size(button: object) -> set[str]:
        classes = (button.get("class") or "").split()  # type: ignore[attr-defined]
        return {
            c for c in classes if c.startswith(("text-xs", "text-sm", "py-", "px-"))
        }

    assert size(save) == size(read)


def test_a_filled_button_is_the_pages_one_action() -> None:
    """Make it: the accent as its fill, as tall as every other button."""
    html = render(
        '{{ primary_button("Make it", filled=True) }}{{ primary_button("Save") }}'
    )
    made, save = (set((b.get("class") or "").split()) for b in select(html, "button"))
    assert "btn-primary" in made and "btn-outline" not in made
    assert "btn-outline" in save
    assert {c for c in made if c.startswith(("btn-xs", "btn-sm"))} == {
        c for c in save if c.startswith(("btn-xs", "btn-sm"))
    }


class TestButtonType:
    """A button macro takes ``type`` as its argument, never in ``attrs``:
    the second ``type`` is one the browser ignores."""

    def test_type_is_the_macros_argument(self) -> None:
        html = render("{{ action('Go', 'data-write', type='submit') }}")
        assert one(html, "button").get("type") == "submit"

    @pytest.mark.parametrize(
        "source",
        [
            """{{ action('Go', 'type="submit" data-write') }}""",
            """{{ primary_button('Go', attrs='type="submit"') }}""",
            """{% from "components/macros/layout.html" import menu_item %}{{ menu_item('Go', 'type="submit"') }}""",
        ],
    )
    def test_type_in_attrs_is_refused(self, source: str) -> None:
        with pytest.raises(ValueError, match="type="):
            render(source)
