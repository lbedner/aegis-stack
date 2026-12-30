"""The shared macros as data: every public macro in the macro files, with
its signature and the comment above it read from the source, and an
example that is both shown and rendered, so the code on screen is the
code that produced the preview beside it.

The Overseer's Patterns page renders it; a test fails when a public macro
has no example here.
"""

from functools import lru_cache
import re
from textwrap import dedent
from typing import NamedTuple

from markupsafe import Markup

from app.core.log import logger

from .rendering import templates

FILES = {
    "layout": "components/macros/layout.html",
    "feedback": "components/macros/feedback.html",
    "form": "components/macros/form.html",
    "table": "components/macros/table.html",
}

# Macros that act on the whole page (a second #dialog or toast region, an
# out-of-band swap, a live request) are shown as code only.
CODE_ONLY = frozenset(
    {
        "dialog",
        "drawer",
        "drawer_sync",
        "confirm",
        "toast_region",
        "oob",
        "pager",
        "interactive_head",
        "chat_scripts",
        "interactive_body",
        "page_progress",
    }
)

# An optional comment directly above ``{% macro name(...) %}``.
_MACRO = re.compile(
    r"(?:\{#(?P<doc>(?:(?!#\}).)*)#\}\s*)?"
    r"\{%-?\s*macro\s+(?P<signature>(?P<name>\w+)\(.*?\))\s*-?%\}",
    re.DOTALL,
)

EXAMPLES: dict[str, dict[str, str]] = {
    "layout": {
        "sidebar_icon": """
            <span class="inline-flex gap-3 text-aegis-muted">
              {{ sidebar_icon("database") }}{{ sidebar_icon("worker") }}
              {{ sidebar_icon("scheduler") }}{{ sidebar_icon("cache") }}
            </span>""",
        "card": """
            {% call card("Queue health", subtitle="Last hour") %}
              <p class="text-sm text-aegis-muted">Any content goes in the body.</p>
            {% endcall %}""",
        "stat_tile": """
            <dl class="grid grid-cols-2 gap-3">
              {{ stat_tile("Waiting", "1,204") }}
              {{ stat_tile("Net rate", "-18/min", negative=True, caption="Falling behind") }}
            </dl>""",
        "progress": """
            <div class="space-y-3">
              {{ progress(0.35, label="Used") }}
              {{ progress(0.8, "warn", size="h-2") }}
              {{ progress(0.97, "error", size="h-2") }}
            </div>""",
        "progress_said": """
            {{ progress_said(0.6, "6 of 10", label="6 of 10 closed") }}""",
        "resource_bar": """
            {% set memory = {"metadata": {"percent_used": 62.5}, "status": {"value": "healthy"}} %}
            {{ resource_bar("Memory", memory, "2.5 GB of 4 GB") }}""",
        "chart_panel": """
            {{ chart_panel("catalog-demo", "Jobs per hour", "bar", {
              "labels": ["09:00", "10:00", "11:00", "12:00"],
              "series": [{"label": "Done", "values": [120, 180, 150, 210]}],
            }) }}""",
        "chart": """
            {{ chart("catalog-bare", "line", {
              "labels": ["Mon", "Tue", "Wed"],
              "series": [{"label": "Calls", "values": [4, 9, 6]}],
              "format": "count",
            }, height="h-40", label="Calls this week") }}""",
        "chart_data": """
            {# What a live stream re-sends for chart_panel(..., live=...). #}
            {{ chart_data("catalog-demo", {"labels": [1, 2], "series": [{"label": "Done", "values": [3, 4]}]}) }}""",
        "dialog": """
            {# Mounted once by base.html; content arrives via hx_dialog(...). #}
            {{ dialog() }}""",
        "drawer": """
            {# Mounted once by base.html; a list opens it with drawer_sync. #}
            {{ drawer() }}""",
        "drawer_sync": """
            {# In a list: the open item's partial, or none to close it. #}
            {{ drawer_sync("/partials/overseer/documents/12/drawer", "document") }}""",
        "avatar": """
            <span class="inline-flex items-center gap-3">
              {{ avatar("Anthropic") }} {{ avatar("OpenAI") }} {{ avatar("Groq") }}
            </span>""",
        "theme_toggle": "{{ theme_toggle() }}",
        # A layout's <head>, not a page's: shown here as it renders (the
        # theme script, the theme's faces if any, the stylesheet).
        "appearance_head": "{{ appearance_head(default_theme) }}",
        "interactive_head": """
            {# In a layout's <head>, before its own head blocks. #}
            {{ interactive_head() }}""",
        "interactive_body": """
            {# At the end of a layout's <body>, after interactive_head in its head. #}
            {{ interactive_body() }}""",
        "chat_scripts": """
            {# After app.js, wherever a chat mount shows. #}
            {{ chat_scripts() }}""",
        "modal_scrim": """
            <div x-data="{ open: false }">
              <button type="button" class="chip" @click="open = true">Open</button>
              <div x-show="open" x-cloak class="fixed inset-0 z-50 flex items-center justify-center px-4">
                {{ modal_scrim() }}
                <div class="relative bg-aegis-card border border-aegis-border rounded-lg p-6 text-sm">
                  Click outside to close.
                </div>
              </div>
            </div>""",
        "popover_panel": """
            <span class="relative inline-block"
                  x-data="{ open: false, show() { this.open = true }, hide() { this.open = false } }"
                  @mouseenter="show()" @mouseleave="hide()">
              <span class="text-sm underline decoration-dotted">Hover me</span>
              {% call popover_panel() %}The one tooltip shell.{% endcall %}
            </span>""",
        "hover_hint": """
            <p class="text-sm">Queue empties in
              {% call hover_hint("Drain", "Waiting jobs over the net rate.") %}4 min{% endcall %}
            </p>""",
        "hint_panel": """
            <span class="group relative inline-block">
              <span class="text-sm underline decoration-dotted">Hover me</span>
              {% call hint_panel("", "left-0 top-full pt-1.5 group-hover:block") %}Shown on hover by CSS alone, so a live frame cannot close it.{% endcall %}
            </span>""",
        "info_tooltip": """
            {% call info_tooltip() %}<p>Any markup can go in the body.</p>{% endcall %}""",
        "badge": """
            <span class="flex flex-wrap gap-4 text-sm">
              {{ badge("Healthy", "ok") }} {{ badge("Degraded", "warn") }}
              {{ badge("Failing", "error") }} {{ badge("Idle", "muted") }}
              {{ badge("Active", "accent") }}
            </span>""",
        "status_dot": """
            <span class="flex items-center gap-3">
              {{ status_dot("healthy") }} {{ status_dot("warning") }}
              {{ status_dot("unhealthy") }}
            </span>""",
        "health_badge": """
            <span class="flex flex-wrap items-center gap-4 text-sm">
              {{ health_badge("healthy") }} {{ health_badge("warning") }}
              {{ health_badge("unhealthy") }}
            </span>""",
        "menu_item": """
            {% set on_click %}@click="$dispatch('toast', { text: 'Clicked', tone: 'ok' })"{% endset %}
            {% call dropdown("Actions", align="left") %}
              {{ menu_item("Retry", on_click) }}
              {{ menu_item("Open", url="#") }}
              {{ menu_item("Delete", "", danger=True) }}
            {% endcall %}""",
        "menu_heading": """
            {% set on_click %}@click="$dispatch('toast', { text: 'Clicked', tone: 'ok' })"{% endset %}
            {% call dropdown("Export", align="left") %}
              {{ menu_heading("Download", "arrow-down-tray") }}
              {{ menu_item("CSV", on_click) }}
              {{ menu_heading("Copy", "copy") }}
              {{ menu_item("Markdown", on_click) }}
            {% endcall %}""",
        "pick_menu": """
            {% call pick_menu("users", "catalog-pick-tables", "Find a table") %}
              {{ menu_heading("public", tag="p", count=2) }}
              {% call pick_item("users", url="#", attrs='aria-current="page"', mono=True) %}<span class="text-aegis-muted">42</span>{% endcall %}
              {% call pick_item("orders", url="#", mono=True) %}<span class="text-aegis-muted">7</span>{% endcall %}
            {% endcall %}""",
        "pick_item": """
            {% call pick_menu("Alloy", "catalog-pick-voices", "Find a voice", name="voice_q") %}
              {{ menu_heading("OpenAI", tag="p", count=2) }}
              {% call pick_item("Alloy", attrs='aria-current="true"') %}<span class="text-aegis-muted">neutral</span>{% endcall %}
              {{ pick_item("Echo") }}
            {% endcall %}""",
        "dropdown": """
            {% set on_click %}@click="$dispatch('toast', { text: 'Clicked', tone: 'ok' })"{% endset %}
            <span class="flex items-center gap-3">
              {% call dropdown("Actions", align="left") %}
                {{ menu_item("Retry", on_click) }}
                {{ menu_item("Pause", "") }}
              {% endcall %}
              {% call dropdown(align="left", options=True) %}
                {{ menu_item("Remove", on_click, danger=True) }}
              {% endcall %}
            </span>""",
        "dialog_title": """
            {{ dialog_title("Remove user", "They lose access at once. Their history stays.") }}""",
        "dialog_back": """
            {{ dialog_back("/overseer/patterns") }}""",
        "confirm": """
            {{ confirm("Remove user?", "They lose access at once.", "/api/v1/users/42") }}""",
        "page_header": """
            {% call page_header("Worker", "3 queues, all healthy") %}
              {{ figures([{"label": "Waiting", "value": "1,204"}]) }}
            {% endcall %}""",
        "figures": """
            {{ figures([
              {"label": "Done today", "value": "18,420"},
              {"label": "Failed", "value": "12", "negative": True},
            ]) }}""",
        "stats_strip": """
            {{ stats_strip([
              {"label": "Waiting", "value": "1,204", "caption": "oldest 3 min"},
              {"label": "Running", "value": "48"},
              {"label": "Done", "value": "18,420", "tone": "ok"},
            ]) }}""",
        "chart_dot": """
            <span class="inline-flex items-center gap-4 text-sm">
              <span class="inline-flex items-center gap-2">{{ chart_dot(1) }} Ada</span>
              <span class="inline-flex items-center gap-2">{{ chart_dot(4) }} Grace</span>
              <span class="inline-flex items-center gap-2">{{ chart_dot(7) }} Linus</span>
            </span>""",
        "fold": """
            {% call fold("More options") %}
              <p class="text-aegis-muted">What most can leave folded.</p>
            {% endcall %}""",
        "fold_mark": """
            <details open class="text-sm">
              <summary class="list-none cursor-pointer flex items-center gap-2">{{ fold_mark() }} Two quotes</summary>
              <p class="pl-5 text-aegis-muted">Open: the mark turns down.</p>
            </details>""",
        "ranked_rows": """
            {{ ranked_rows([
              {"label": "load_test", "count": "3 workers", "value": "1,204", "ratio": 1.0},
              {"label": "system", "count": "1 worker", "value": "310", "ratio": 0.26},
            ]) }}""",
        "segment_bar": """
            {{ segment_bar([
              {"label": "Ollama", "value": "4.2 GB", "ratio": 0.84, "dot": 1},
              {"label": "Kokoro-FastAPI", "value": "812.0 MB", "ratio": 0.16, "dot": 2},
              {"label": "llama.cpp", "value": "Not reported", "ratio": 0},
            ], "Memory the engines report", "5.0 GB") }}""",
        "tab_bar": """
            {% call tab_bar("Example tabs") %}
              {{ tab_item("Overview", active=True, href="#macro-tab_bar") }}
              {{ tab_item("History", href="#macro-tab_bar") }}
            {% endcall %}""",
        "tab_item": """
            {% call tab_bar("Example tabs") %}
              {{ tab_item("Overview", href="#macro-tab_item") }}
              {{ tab_item("History", active=True, href="#macro-tab_item") }}
            {% endcall %}""",
        "section_tabs": """
            {{ section_tabs([
              {"label": "Profiles", "url": "#macro-section_tabs", "active": True},
              {"label": "Models", "url": "#macro-section_tabs"},
            ], "Example tabs") }}""",
        "tab_button": """
            {% set card = "rounded border border-aegis-border p-3 text-left text-sm aria-selected:border-aegis-teal aria-selected:bg-aegis-teal/5" %}
            <div data-tabs="example-cards" class="space-y-3">
              <div role="tablist" class="grid grid-cols-2 gap-3">
                {% call tab_button("overview", "overview", classes=card) %}
                  Overview
                {% endcall %}
                {% call tab_button("details", "overview", classes=card) %}
                  Details
                {% endcall %}
              </div>
              {% call tab_panel("overview", "overview", classes="text-sm") %}Overview panel.{% endcall %}
              {% call tab_panel("details", "overview", classes="text-sm") %}Details panel.{% endcall %}
            </div>""",
        "tabbed": """
            {% call tabbed("example", [("notes", "Notes"), ("transcript", "Transcript")]) %}
              {% call tab_panel("notes", "notes") %}<p class="text-sm">The notes.</p>{% endcall %}
              {% call tab_panel("transcript", "notes") %}<p class="text-sm">The transcript.</p>{% endcall %}
            {% endcall %}""",
        "tab_panel": """
            {% call tabbed("example-panel", [("one", "One"), ("two", "Two")], "two") %}
              {% call tab_panel("one", "two") %}<p class="text-sm">Hidden until picked.</p>{% endcall %}
              {% call tab_panel("two", "two") %}<p class="text-sm">Shown first.</p>{% endcall %}
            {% endcall %}""",
        "chip": """
            <div class="flex gap-1.5">
              {{ chip("1h", href="#macro-chip") }}
              {{ chip("24h", active=True, href="#macro-chip") }}
              {{ chip("7d", href="#macro-chip") }}
            </div>""",
        "lazy": """{{ lazy("/partials/overseer/runs/abc123/log", 'data-run-log-of="abc123"', "Loading…") }}""",
        "copy_button": """{{ copy_button("redis://localhost:6379/0") }}""",
        "goto": """{{ goto("/overseer/ai/evals", "All runs") }}""",
        "command": """<p class="flex items-center gap-2">{{ command("make serve") }}</p>""",
        "sparkline": """{{ sparkline("0.0,20.0 30.0,8.0 60.0,14.0 90.0,2.0 120.0,10.0", extra="w-40 h-6") }}""",
        "copy_icon": """<span class="group inline-flex items-center gap-1.5">redis://localhost:6379/0{{ copy_icon("redis://localhost:6379/0", "opacity-0 group-hover:opacity-100") }}</span>""",
        "code_block": """
            {{ code_block("SELECT id, email FROM user LIMIT 10;", caption="users.sql", lang="sql") }}""",
        "highlighted": """
            {{ highlighted("Traceback (most recent call last):\\n  File \\"app.py\\", line 3, in run\\nValueError: bad", "pytb", wrap=True) }}""",
        "facts": """
            {{ facts([("Engine", "taskiq 0.12.6"), ("Processes", 2), ("Queues", ["system", "load_test"])]) }}""",
        "stat_row": """
            {{ stat_row([("Processes", 2), ("Concurrency", 50), ("Timeout", "300s")]) }}""",
        "timeline": """
            {{ timeline([{"when": "12:00:05", "what": "Read app/main.py"}, {"when": "12:00:09", "what": "dropped", "detail": "after 4s", "error": True}]) }}""",
    },
    "feedback": {
        "page_progress": """
            {# Mounted once by the shell (interactive_body). #}
            {{ page_progress() }}""",
        "loading_note": """
            {# Replaced by the section's first live frame; the bar runs until then. #}
            {{ loading_note("Reading the container...") }}""",
        "toast_region": """
            {# Mounted once by base.html. A route raises a toast with
               with_toast(response, "Saved"); a page with $dispatch('toast', ...). #}
            {{ toast_region() }}""",
        "empty_state": """
            {{ empty_state("No jobs yet", "Enqueue one from the CLI to see it here.") }}""",
        "error_banner": """
            {{ error_banner(["Email is already registered.", "Password is too short."]) }}""",
        "oob": """
            {# Sent beside a swapped row; htmx puts it wherever #queue-count is. #}
            {% call oob("queue-count") %}1,204{% endcall %}""",
    },
    "form": {
        "hidden_fields": """
            {# Unseen: what the form carries along (the filters a dialog keeps). #}
            {{ hidden_fields({"q": "Gas", "days": 30}.items()) }}""",
        "check_option": """
            {{ check_option("section", "receipts", "Receipts", checked=True, count=12) }}""",
        "control": """<input type="text" placeholder="A bare control" class="{{ control('input') }}">""",
        "button_classes": """
            <span class="flex gap-2">
              <button type="button" class="{{ button_classes() }}">Save</button>
              <button type="button" class="{{ button_classes('default') }}">Cancel</button>
            </span>""",
        "primary_button": """
            {% set on_click %}@click="$dispatch('toast', { text: 'Clicked', tone: 'ok' })"{% endset %}
            {{ primary_button("Save", attrs=on_click) }}""",
        "submit_button": """
            <form x-data="{ loading: false }"
                  @submit.prevent="loading = true; setTimeout(() => loading = false, 1500)">
              {{ submit_button("Sign in", "Signing in") }}
            </form>""",
        "select": """
            {{ select("queue", [{"id": "system", "name": "system"}, {"id": "load_test", "name": "load_test"}], label="Queue") }}""",
        "date_input": """{{ date_input("since", "2026-09-01", label="Since") }}""",
        "checkbox": """{{ checkbox("failed_only", True, "Failed only") }}""",
        "search_input": """{{ search_input("catalog", placeholder="Search keys") }}""",
        "filter_input": """{{ filter_input("#catalog-demo-rows", placeholder="Filter rows") }}""",
        "file_button": """
            {{ file_button("catalog-demo-file", "Add picture", "image/png,image/jpeg") }}
            {{ file_button("catalog-demo-files", "Choose files", submit=False, multiple=True) }}""",
        "form_section": """
            {% call form_section("Files", "optional") %}
              {{ file_button("catalog-demo-section-files", "Choose files", submit=False, multiple=True) }}
            {% endcall %}""",
        "form_footer": """{{ form_footer("Save") }}""",
        "cancel_button": """{{ cancel_button() }}""",
        "wizard": """
            <form x-data="{}">
            {% call wizard([("Name", None), ("Review", None)]) %}
              {% call wizard_step(0) %}{% call field("Name") %}{{ text_input("name", placeholder="policies") }}{% endcall %}{% endcall %}
              {% call wizard_step(1) %}<p class="text-sm">All set.</p>{% endcall %}
              {{ form_footer("Make it", wizard=True) }}
            {% endcall %}
            </form>""",
        "wizard_step": """
            <form x-data="{}">
            {% call wizard([("One", None)]) %}
              {% call wizard_step(0) %}<p class="text-sm">The step at hand.</p>{% endcall %}
            {% endcall %}
            </form>""",
        "field": """
            {% call field("Email", error="Enter a valid address") %}
              {{ text_input("email", "ops@") }}
            {% endcall %}""",
        "text_input": """{{ text_input("name", placeholder="Display name") }}""",
        "money_input": """{{ money_input("amount", "12.50") }}""",
        "number_input": """{{ number_input("speed", 1.25, step=0.05, min=0.25, max=4) }}""",
        "textarea": """{{ textarea("notes", rows=3, placeholder="Notes") }}""",
        "select_field": """
            <div x-data="{ queue: 'system' }" class="w-48">
              {{ select_field("queue", "[{value: 'system', label: 'system'}, {value: 'load_test', label: 'load_test'}]") }}
            </div>""",
        "password_input": """
            {{ password_input("password", placeholder="Password", required=False) }}""",
        "or_divider": "{{ or_divider() }}",
        "human_check": """{{ human_check("1x00000000000000000000AA") }}""",
        "honeypot": "{{ honeypot() }}",
        "no_autofill": """{{ text_input("api_key", placeholder="Paste a key", attrs=no_autofill()) }}""",
        "range_chips": """{{ range_chips([(1, "1d"), (7, "7d"), (30, "30d")], 7) }}""",
        "slider": """{{ slider("speed", 1.0, 0.5, 2.0, 0.05, "Speed") }}""",
        "checklist": """{{ checklist("example-services", "service", "Services", [{"value": "redis", "label": "Cache", "checked": True}, {"value": "worker", "label": "Worker", "checked": False, "count": 3}]) }}""",
        "range_form": """{{ range_form([(1, "1d"), (7, "7d"), (30, "30d")], 7, "/overseer", "#overseer-main") }}""",
        "action": """
            {% set on_click %}@click="$dispatch('toast', { text: 'Clicked', tone: 'ok' })"{% endset %}
            <div class="flex flex-wrap gap-2">
              {{ action("Retry", on_click, "primary") }}
              {{ action("Pause", "", "warn") }}
              {{ action("Delete", "", "danger") }}
              {{ action("Details", "") }}
              {{ action("Download", "download", href="#") }}
            </div>""",
    },
    "table": {
        "data_table": """
            {% set columns = [
              {"key": "queue", "label": "Queue", "sort": True},
              {"key": "state", "label": "State", "kind": "status"},
              {"key": "waiting", "label": "Waiting", "kind": "int", "align": "right", "sort": True, "first": "descending"},
            ] %}
            {{ data_table(columns, [
              {"queue": "system", "state": {"label": "Healthy", "tone": "ok"}, "waiting": 3},
              {"queue": "load_test", "state": {"label": "Backed up", "tone": "warn"}, "waiting": 1204},
            ]) }}""",
        "table_row": """
            <table class="w-full text-sm"><tbody>
              {{ table_row([{"key": "queue", "label": "Queue"}, {"key": "waiting", "label": "Waiting", "kind": "int", "align": "right"}],
                           {"queue": "system", "waiting": 3}) }}
            </tbody></table>""",
        "sort_arrows": """
            <table><tr><th aria-sort="descending">
              <button type="button" class="rows-sort caps">Waiting{{ sort_arrows() }}</button>
            </th></tr></table>""",
        "dense_cell": """
            <table class="text-xs"><tr><td class="{{ dense_cell() }}">system</td></tr></table>""",
        "dense_heading": """
            <table class="text-xxs"><tr><th class="{{ dense_heading() }}">Queue</th></tr></table>""",
        "dense_head": """
            <table class="text-xxs"><thead class="{{ dense_head() }}"><tr><th>Queue</th></tr></thead></table>""",
        "pager": """
            {{ pager({"start": 26, "end": 50, "total": 80, "prev": "?page=1", "next": "?page=3"}, "#jobs") }}""",
    },
}


class MacroEntry(NamedTuple):
    name: str
    signature: str
    doc: str
    example: str
    preview: Markup | None
    error: str | None


def _render(imports: str, example: str) -> tuple[Markup | None, str | None]:
    """An example's HTML, or what went wrong rendering it."""
    try:
        return Markup(templates.env.from_string(imports + example).render()), None
    except Exception as exc:  # noqa: BLE001 - shown on the entry, logged here
        logger.warning("Macro example failed to render", error=str(exc))
        return None, str(exc)


def _source(path: str) -> str:
    source, _, _ = templates.env.loader.get_source(templates.env, path)  # type: ignore[union-attr]
    return source


def catalog(section: str) -> list[MacroEntry]:
    """Every public macro in the section's file, in source order.

    Built once per process until an input changes: the macro files (they
    import each other) and this section's examples are the cache key, so
    an edited macro shows on the next load without a restart.
    """
    sources = tuple(_source(path) for path in FILES.values())
    return _catalog(section, sources, tuple(sorted(EXAMPLES[section].items())))


@lru_cache(maxsize=16)
def _catalog(
    section: str, sources: tuple[str, ...], examples: tuple[tuple[str, str], ...]
) -> list[MacroEntry]:
    path = FILES[section]
    source = sources[list(FILES).index(section)]
    found = [m for m in _MACRO.finditer(source) if not m["name"].startswith("_")]
    imports = f'{{% from "{path}" import {", ".join(m["name"] for m in found)} %}}'
    entries = []
    for match in found:
        name = match["name"]
        example = dedent(dict(examples).get(name, "")).strip()
        preview, error = (
            (None, None) if name in CODE_ONLY else _render(imports, example)
        )
        if not example:
            error = "No example yet"
        doc = " ".join((match["doc"] or "").split())
        entries.append(
            MacroEntry(name, match["signature"], doc, example, preview, error)
        )
    return entries
