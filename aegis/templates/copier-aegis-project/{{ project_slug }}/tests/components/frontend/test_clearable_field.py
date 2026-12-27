"""The clear (x) affordance on search fields.

A search box with no way out makes you select-all-delete to see the
unfiltered list again - and on these tabs a stale query is invisible from
the results alone: an empty table reads as "nothing here" whether the
filter is wrong or the data really is empty. Confirmed on Bills & Income,
where "cap" at the default range showed Detected (0) for a bill that
existed.
"""

import flet as ft

from app.components.frontend.controls.form_fields import FormTextField


class TestClearable:
    def test_off_by_default(self) -> None:
        """Not every field wants it - a name or an amount is typed once,
        not narrowed repeatedly."""
        field = FormTextField(label="Payee name")
        assert field._clear_button is None

    def test_the_button_lies_over_an_input_that_measures_as_a_plain_one(self) -> None:
        """THE invariant. Put the button in the TextField's ``suffix``
        slot and it becomes part of the input's decoration: its 24px box
        sets the content row height and the typed text sits low - forever,
        not just while toggling. Overlaying keeps the input measuring
        itself as if the button were not there, so the input reserves the
        gutter itself or the text slides under it. An IconButton would bring
        Material's own geometry back; the glyph hides while there is nothing
        to clear.
        """
        plain = FormTextField(label="Payee name")._text_field
        field = FormTextField(label="Search payee", clearable=True)
        clearable, button = field._text_field, field._clear_button
        assert clearable.suffix is None and plain.suffix is None
        assert clearable.height == plain.height
        assert clearable.content_padding.right > plain.content_padding.right
        assert button is not None and not isinstance(button, ft.IconButton)
        assert button.on_click is not None
        assert field._clear_icon.opacity == 0.0

    def test_shown_once_there_is_something_to_clear(self) -> None:
        field = FormTextField(label="Search payee", value="cap", clearable=True)
        assert field._clear_icon.opacity == 1.0

    def test_the_slot_never_moves(self) -> None:
        """The glyph fades; the slot does not come and go. Toggling the
        suffix's own ``visible`` re-lays-out the input's content row, so
        the typed text jumped on the first keystroke and again on the
        last delete. Reported live, twice."""
        field = FormTextField(label="Search payee", clearable=True)
        slot = field._clear_button
        before = (slot.visible, slot.width, slot.right)
        field._text_field.value = "cap"
        field._sync_clear_button()
        assert (slot.visible, slot.width, slot.right) == before
        field._clear(None)
        assert (slot.visible, slot.width, slot.right) == before

    def test_clicking_it_while_empty_does_nothing(self) -> None:
        """The hit target is always mounted so the layout holds still, but
        an invisible glyph must not be clickable."""
        seen: list[str] = []
        field = FormTextField(
            label="Search payee",
            clearable=True,
            on_change=lambda e: seen.append(e.control.value or ""),
        )
        field._clear(None)
        assert seen == []

    def test_typing_reveals_it(self) -> None:
        field = FormTextField(label="Search payee", clearable=True)
        field._text_field.value = "cap"
        field._handle_change(
            ft.ControlEvent(
                target="",
                name="change",
                data="cap",
                control=field._text_field,
                page=None,
            )
        )
        assert field._clear_icon.opacity == 1.0

    def test_clearing_empties_the_field(self) -> None:
        field = FormTextField(label="Search payee", value="cap", clearable=True)
        field._clear(None)
        assert field.value == ""
        assert field._clear_icon.opacity == 0.0

    def test_clearing_notifies_the_owner(self) -> None:
        """The panel re-filters off on_change, so a clear that does not
        fire it empties the box and leaves the results filtered."""
        seen: list[str] = []
        field = FormTextField(
            label="Search payee",
            value="cap",
            clearable=True,
            on_change=lambda e: seen.append(e.control.value or ""),
        )
        field._clear(None)
        assert seen == [""]

    def test_it_never_drives_the_input_height(self) -> None:
        """A stock IconButton brings Material's ~48px hit box - taller than
        the input (40, or 36 compact). As a suffix that grows the content
        row and pushes the typed text off centre, which is what it did.
        """
        from app.components.frontend.controls.form_fields import _CLEAR_HIT_SIZE

        for compact, box in ((False, 40), (True, 36)):
            field = FormTextField(
                label="Search payee", value="chosen", clearable=True, compact=compact
            )
            assert field._clear_button.width == _CLEAR_HIT_SIZE
            assert _CLEAR_HIT_SIZE < box, f"clear button too tall for compact={compact}"


class TestStyledTextField:
    """The bare house input as a CONTROL: one class every inline text
    field uses, instead of each surface passing the kwargs recipe into
    a raw ft.TextField."""

    def test_wears_the_house_recipe_unless_the_call_says_otherwise(self) -> None:
        from app.components.frontend.controls.form_fields import input_field_kwargs
        from app.components.frontend.controls.inputs import StyledTextField

        field = StyledTextField(hint_text="Search models", text_size=15)
        recipe = input_field_kwargs("default", None)
        assert field.bgcolor == recipe["bgcolor"]
        assert field.border_color == recipe["border_color"]
        assert field.hint_text == "Search models"
        assert field.text_size == 15 != recipe["text_size"]

    def test_compact_pins_the_toolbar_height(self) -> None:
        from app.components.frontend.controls.inputs import StyledTextField

        assert StyledTextField(compact=True).height == 36
