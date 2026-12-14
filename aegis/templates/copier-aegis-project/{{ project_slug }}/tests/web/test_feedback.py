"""Pattern 6, feedback: toasts, empty states, error banners.

Toasts are driven by the ``HX-Trigger`` response header. A route says
``with_toast(response, "Saved")``; htmx raises a ``toast`` DOM event; the
region in the base layout shows it. No reload, no storage.
"""

import json

import pytest
from starlette.responses import Response

from app.components.web_frontend.rendering import (
    PAGE_LOADING,
    close_dialog,
    dialog_done,
    go_to,
    hx_dialog,
    hx_dialog_post,
    navigate,
    templates,
    with_toast,
)
from tests.web.dom import none, one, select, text, triggers


class TestWithToast:
    def test_sets_the_trigger_header(self) -> None:
        response = with_toast(Response(), "Saved")
        assert json.loads(response.headers["HX-Trigger"]) == {
            "toast": {"text": "Saved", "tone": "ok"}
        }

    def test_error_tone(self) -> None:
        response = with_toast(Response(), "Nope", tone="error")
        assert json.loads(response.headers["HX-Trigger"])["toast"]["tone"] == "error"

    def test_merges_with_an_existing_trigger(self) -> None:
        """A route may already be triggering another event; both must
        survive in the one header htmx reads."""
        response = Response()
        response.headers["HX-Trigger"] = json.dumps({"count-changed": {"n": 3}})
        with_toast(response, "Saved")
        triggers = json.loads(response.headers["HX-Trigger"])
        assert triggers["count-changed"] == {"n": 3}
        assert triggers["toast"]["text"] == "Saved"


class TestToastRegion:
    @pytest.fixture
    def page(self, shell: str) -> str:
        return shell

    def test_present_outside_the_content_area(self, page: str) -> None:
        """Lives in the base layout, not the swap target, so it survives
        section navigation and stays fixed to the viewport."""
        one(page, "#toasts")
        none(one(page, "main#app-content"), "#toasts")

    def test_is_a_polite_live_region(self, page: str) -> None:
        assert one(page, "#toasts").get("aria-live") == "polite"

    def test_listens_for_the_toast_event(self, page: str) -> None:
        assert one(page, "#toasts").get("@toast.window") is not None
        # In the top layer, so a modal dialog never hides one.
        assert one(page, "#toasts").get("popover") == "manual"

    def test_reload_snackbar_is_gone(self, page: str) -> None:
        for banned in ("appFlashSnackbar", "__app_snackbar", 'x-data="snackbar()"'):
            assert banned not in page, banned


def render(source: str, **context: object) -> str:
    return templates.env.from_string(
        '{% from "components/macros/feedback.html" import empty_state, error_banner, page_progress %}'
        + source
    ).render(**context)


class TestEmptyState:
    def test_names_what_is_missing_and_what_to_do(self) -> None:
        html = render('{{ empty_state("No accounts yet", "Add one to begin.") }}')
        assert text(one(html, "h2")) == "No accounts yet"
        assert "Add one to begin." in text(one(html, "div"))

    def test_hint_is_optional(self) -> None:
        html = render('{{ empty_state("Nothing here") }}')
        assert text(one(html, "h2")) == "Nothing here"
        none(html, "p")


class TestErrorBanner:
    def test_renders_nothing_without_errors(self) -> None:
        assert render("{{ error_banner([]) }}").strip() == ""
        assert render("{{ error_banner(none) }}").strip() == ""

    def test_lists_every_error_as_an_alert(self) -> None:
        html = render(
            '{{ error_banner(["Amount is required", "Date is in the future"]) }}'
        )
        banner = one(html, '[role="alert"]')
        assert [text(li) for li in select(banner, "li")] == [
            "Amount is required",
            "Date is in the future",
        ]


class TestCloseDialog:
    def test_fires_after_settle_not_before_the_swap(self) -> None:
        """A plain HX-Trigger would close the dialog and then the swap into
        #dialog-body would re-open it, empty."""
        response = close_dialog(Response())
        assert "HX-Trigger" not in response.headers
        assert json.loads(response.headers["HX-Trigger-After-Settle"]) == {
            "dialog:close": None
        }

    def test_stacks_with_a_toast(self) -> None:
        response = close_dialog(with_toast(Response(), "Saved"))
        fired = triggers(response)
        assert "dialog:close" in fired and fired["toast"]["text"] == "Saved"


class TestNavigate:
    def test_sets_hx_location_for_the_content_area(self) -> None:
        response = navigate(Response(), "/accounts/3")
        assert json.loads(response.headers["HX-Location"]) == {
            "path": "/accounts/3",
            "target": "#app-content",
        }

    def test_closes_the_dialog_before_htmx_follows_the_location(self) -> None:
        """HX-Location is followed instead of swapped, so an after-settle
        close would never fire; the plain trigger is processed first."""
        response = navigate(Response(), "/accounts/3")
        assert json.loads(response.headers["HX-Trigger"]) == {"dialog:close": None}


class TestGoTo:
    def test_replaces_the_target_with_its_twin_from_the_page(self) -> None:
        """The page answers with its whole shell; swapping that into the
        target nests a second sidebar inside the first. Selecting the
        target out of the answer is the ``hx_replace`` recipe."""
        response = go_to("/overseer/services/blog/posts", "Saved", "#overseer-main")
        assert json.loads(response.headers["HX-Location"]) == {
            "path": "/overseer/services/blog/posts",
            "target": "#overseer-main",
            "select": "#overseer-main",
            "swap": "outerHTML",
        }
        assert triggers(response)["toast"]["text"] == "Saved"


class TestOobMacro:
    def test_marks_a_sibling_out_of_band(self) -> None:
        html = render(
            '{% from "components/macros/feedback.html" import oob %}'
            '{% call oob("count", tag="p") %}3 left{% endcall %}'
        )
        element = one(html, "p#count")
        assert element.get("hx-swap-oob") == "true" and text(element) == "3 left"


class TestDialogHelpers:
    """One definition of how the modal is opened, posted to, and finished."""

    def test_open_and_post_attributes_name_the_one_body(self) -> None:
        opener = one(f"<button {hx_dialog('/accounts/new')}></button>", "button")
        assert opener.get("hx-get") == "/accounts/new"
        assert opener.get("hx-target") == "#dialog-body"

        form = one(f"<form {hx_dialog_post('/accounts/new')}></form>", "form")
        assert form.get("hx-post") == "/accounts/new"
        assert form.get("hx-target") == "#dialog-body"
        # A dialog's form is a column in the wide modal, whichever form.
        assert form.get("data-narrow") is not None

    def test_the_swap_is_stated_so_it_cannot_be_inherited(self) -> None:
        """htmx inherits ``hx-swap`` from ancestors. An opener inside a
        form that swaps ITSELF outerHTML borrowed that and replaced
        #dialog-body with the dialog's content, so every later open
        failed against an element that no longer existed - "I can't open
        a new one until I refresh"."""
        opener = one(f"<button {hx_dialog('/accounts/new')}></button>", "button")
        assert opener.get("hx-swap") == "innerHTML"

        form = one(f"<form {hx_dialog_post('/accounts/new')}></form>", "form")
        assert form.get("hx-swap") == "innerHTML"

    def test_an_opener_can_carry_more(self) -> None:
        html = (
            f"""<button {hx_dialog("/x", 'hx-include="[name=k]:checked"')}></button>"""
        )
        assert one(html, "button").get("hx-include") == "[name=k]:checked"

    def test_done_closes_says_and_navigates(self) -> None:
        response = dialog_done("/accounts/3", "Added Ally.")
        assert json.loads(response.headers["HX-Location"])["path"] == "/accounts/3"
        fired = json.loads(response.headers["HX-Trigger"])
        assert "dialog:close" in fired and fired["toast"]["text"] == "Added Ally."


class TestSelectField:
    """The Alpine dropdown binds with ``x-model`` only, so inside a plain
    ``<form hx-post>`` the chosen value was never sent."""

    SOURCE = (
        '{% from "components/macros/form.html" import select_field %}'
        "{{ select_field('account', 'accounts', name=name) }}"
    )

    def test_a_named_field_posts_its_value(self) -> None:
        field = one(render(self.SOURCE, name="account_id"), 'input[type="hidden"]')
        assert field.get("name") == "account_id"
        assert field.get(":value") == "account"

    def test_an_unnamed_field_stays_script_only(self) -> None:
        none(render(self.SOURCE, name=None), 'input[type="hidden"]')


class TestRangeChips:
    def test_one_exclusive_radio_row(self) -> None:
        html = render(
            '{% from "components/macros/form.html" import range_chips %}'
            "{{ range_chips(((7, '7d'), (30, '1m'), (9999, 'All')), 30) }}"
        )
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
            '{% from "components/macros/form.html" import range_chips %}'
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


def _layer(html: str, css: str) -> int:
    """The z-index a Tailwind class gives an element (``z-50``, ``z-[60]``)."""
    import re

    classes = one(html, css).get("class")
    return int(re.search(r"\bz-\[?(\d+)\]?", classes).group(1))


def test_a_toast_shows_over_the_side_drawer() -> None:
    """A save from inside the drawer says so in a toast; a toast under the
    drawer (both sit at the right edge) reads as a save that did nothing."""
    env = templates.env
    toasts = env.from_string(
        '{% from "components/macros/feedback.html" import toast_region %}{{ toast_region() }}'
    ).render()
    drawer = env.from_string(
        '{% from "components/macros/layout.html" import drawer %}{{ drawer() }}'
    ).render()
    assert _layer(toasts, "#toasts") > _layer(drawer, "#drawer")


def test_the_bar_sends_the_mark_its_script_reads() -> None:
    script = one(render("{{ page_progress() }}"), "script[data-mark]")
    assert script.get("data-mark") == PAGE_LOADING
    # The script finds the bar as the element just before it.
    assert "aegis-page-progress" in (script.getprevious().get("class") or "")


class TestHiddenFields:
    SOURCE = (
        '{% from "components/macros/form.html" import hidden_fields %}'
        "{{ hidden_fields(pairs) }}"
    )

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
