"""A table's rows in the page (static/js/app.js): filtered, marked and kept as
the reader left them when a live table sends itself again."""

import json

from tests.test_formatting import MATCH_CASES
from tests.web.node import run_app_js


def test_a_row_opened_stays_open_when_its_table_re_sends_itself() -> None:
    """Transactions re-sends its table every second: the statement a click
    opened stays open, by the row's key; one shut, or new, stays shut."""
    out = run_app_js(
        """
        require(APP_JS);
        // A row ``opens_rows`` opens (or shuts) before the click reaches the page.
        const row = (key, open) => {
          const attrs = open ? { 'data-open': '' } : {};
          return { dataset: { row: key }, attrs, hasAttribute: (k) => k in attrs,
                   setAttribute: (k, v) => { attrs[k] = v; } };
        };
        const at = (target) => ({ target: { closest: (sel) => (sel === 'tr.log-row[data-row]' ? target : null) } });
        fire('click', at(row('41', true)));
        fire('click', at(row('42', false)));
        const again = [row('41', false), row('42', false), row('43', false)];
        const table = { querySelectorAll: (sel) => (sel === 'tr.log-row[data-row]' ? again : []) };
        fire('htmx:load', { detail: { elt: table } });
        console.log(JSON.stringify(again.map((r) => 'data-open' in r.attrs)));
        """
    )

    assert out == [True, False, False]


def test_a_table_sent_again_stays_where_it_was_scrolled_to() -> None:
    """In any order; one of other rows (a new search) starts at its top."""
    out = run_app_js(
        """
        require(APP_JS);
        const box = (names) => ({ scrollTop: 0, scrollLeft: 0, matches: (sel) => sel === '[data-keeps-scroll]',
          closest: () => ({ id: 'held' }), contains: () => false,
          querySelectorAll: () => names.map((name) => ({ cells: [{ textContent: name }] })) });
        const resent = (names) => {
          const again = box(names);
          fire('htmx:load', { detail: { elt: { querySelectorAll: (sel) =>
            (sel === '[data-keeps-scroll]' ? [again] : []) } } });
          return again.scrollTop;
        };
        const read = box(['a', 'b']);
        read.scrollTop = 40;
        fire('scroll', { target: read });
        console.log(JSON.stringify([resent(['b', 'a']), resent(['c', 'd'])]));
        """
    )

    assert out == [40, 0]


def test_an_open_menu_stays_open_when_its_table_re_sends_itself() -> None:
    """A download's progress redraws its table: the row menu that was open
    is open again, by its key; one that was closed stays closed."""
    shut = [False, False, False]
    out = run_app_js(
        """
        require(APP_JS);
        const menu = (key, open) => ({ dataset: { dropdown: key }, open, lastElementChild: { style: {} },
          matches: () => true, parentElement: null, setAttribute() { this.open = true; } });
        const resent = () => {
          const again = [menu('a', false), menu('b', false), menu('', false)];
          fire('htmx:load', { detail: { elt: { querySelectorAll: (sel) =>
            (sel === 'details[data-dropdown]' ? again : []) } } });
          return again.map((m) => m.open);
        };
        global.document.documentElement = { clientWidth: 400 };
        const drawn = (m) => Object.assign(m.lastElementChild, { classList: { contains: () => true },
          getBoundingClientRect: () => ({ top: 0, bottom: 9, left: 20, right: 90 }) }) && m;
        window.innerHeight = 800;
        const opened = drawn(menu('b', true));
        opened.getBoundingClientRect = () => ({ top: 0 });
        fire('toggle', { target: opened });
        const reopened = resent();
        opened.open = false;
        fire('toggle', { target: opened });
        console.log(JSON.stringify([reopened, resent()]));
        """
    )

    assert out == [[False, True, False], shut]


def test_a_scroll_button_brings_its_target_into_view() -> None:
    """A ``data-scroll-to`` button scrolls to the element its selector names
    (a list's first or last row); a click elsewhere scrolls nothing."""
    out = run_app_js(
        """
        const shown = [];
        document.querySelector = (sel) => ({
          closest: () => null, scrollIntoView: (how) => shown.push([sel, how.block]) });
        require(APP_JS);
        const button = { dataset: { scrollTo: '#rows > tr:last-child' } };
        fire('click', { target: { closest: (sel) => (sel === '[data-scroll-to]' ? button : null) } });
        fire('click', { target: { closest: () => null } });
        console.log(JSON.stringify({ shown }));
        """
    )

    assert out["shown"] == [["#rows > tr:last-child", "nearest"]]


def test_the_volumes_bars_are_picked_by_a_drag_and_marked_while_in_view() -> None:
    """A drag covers every bar from its first to its last, whichever way it
    ran. A bar is in view when its time overlaps the oldest to the newest
    line showing; with no line showing, none is."""
    out = run_app_js(
        """
        const { spanned, inView } = require(APP_JS);
        const bars = ['a', 'b', 'c', 'd'];
        const timed = [[0, 10], [10, 20], [20, 30], [30, 40]].map(([f, t]) => ({ dataset: { from: String(f), to: String(t) } }));
        console.log(JSON.stringify({
          seen: inView(timed, 12, 25).map((b) => b.dataset.from),
          none: inView(timed, null, null).length,
          forward: spanned(bars, 'b', 'd'),
          backward: spanned(bars, 'd', 'b'),
        }));
        """
    )
    assert out["forward"] == out["backward"] == ["b", "c", "d"]
    assert out["seen"] == ["10", "20"] and out["none"] == 0


def test_each_list_narrows_and_any_tick_in_it_keeps() -> None:
    """The Logs filters on the page (``data-facets``): a list with nothing
    ticked keeps every row; one with ticks keeps a row any of them matches
    (a service, a container or an application service); every list must
    keep it. A row holding several values for one (a voice's models,
    space-separated) is kept by a tick on any of them, whole.

    The volume above them (``ui_logs._volume``'s twin) recounts what is
    kept: each bar its rows by tone; one before the window is left out,
    one after it lands in the last bar."""
    out = run_app_js(
        """
        const { kept, volumeOf } = require(APP_JS);
        const row = { level: 'error', service: 'worker', container: 'w-1', app_service: 'ai',
                      model: 'tts-1 gpt-4o-mini-tts' };
        const of = (name) => row[name];
        const bars = [{ from: 0, to: 10 }, { from: 10, to: 20 }];
        const rows = [
          { at: -5, tone: 'error' }, { at: 5, tone: 'error' }, { at: 12, tone: 'warn' },
          { at: 15, tone: '' }, { at: 25, tone: 'muted' },
        ];
        console.log(JSON.stringify({
          nothing: kept([], of),
          oneOf: kept([[['level', 'error'], ['level', 'critical']]], of),
          missed: kept([[['level', 'info']]], of),
          anySource: kept([[['service', 'redis'], ['app_service', 'ai']]], of),
          everyList: kept([[['level', 'error']], [['service', 'redis']]], of),
          anyOfItsOwn: kept([[['model', 'gpt-4o-mini-tts']]], of),
          partOfOne: kept([[['model', 'tts']]], of),
          volume: volumeOf(bars, rows),
        }));
        """
    )

    assert out == {
        "nothing": True,
        "oneOf": True,
        "missed": False,
        "anySource": True,
        "everyList": False,
        "anyOfItsOwn": True,
        "partOfOne": False,
        "volume": [
            {"error": 1, "warn": 0, "other": 0, "total": 1},
            {"error": 0, "warn": 1, "other": 2, "total": 3},
        ],
    }


def test_a_filter_marks_the_same_matches_as_the_server() -> None:
    """The client-side filter's highlighter is ``split_matches``' twin, held
    to one table (``MATCH_CASES``)."""
    asked = json.dumps([(text, query) for text, query, _ in MATCH_CASES])
    found = run_app_js(
        f"""
        const {{ splitMatches }} = require(APP_JS);
        console.log(JSON.stringify({asked}.map((asked) => splitMatches(...asked))));
        """
    )

    assert [[tuple(run) for run in runs] for runs in found] == [
        runs for *_, runs in MATCH_CASES
    ]


def test_a_clicked_name_is_found_by_its_column_in_the_source() -> None:
    """Overseer > Code asks where a name is by line and column: the column
    counts the line's source only, never its number."""
    out = run_app_js(
        """
        const { sourceColumn } = require(APP_JS);
        // Line 8 of a file: its number, then ``    store.put(2)`` token by token.
        const text = (s, number = false) => ({ length: s.length, parentElement: { closest: () => number } });
        const nodes = [text('8', true), text('    '), text('store'), text('.'), text('put'), text('(2)')];
        global.NodeFilter = { SHOW_TEXT: 4 };
        document.createTreeWalker = () => { let i = -1; return { nextNode: () => nodes[++i] || null }; };
        const at = (node) => sourceColumn({}, { contains: (n) => n === node });
        console.log(JSON.stringify([at(nodes[4]), at(nodes[2]), at({})]));
        """
    )

    assert out == [10, 4, None]
