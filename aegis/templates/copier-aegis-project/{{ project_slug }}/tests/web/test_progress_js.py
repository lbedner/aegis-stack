"""The bar along the top (static/js/progress.js, drawn by ``page_progress``),
run in node: on while htmx has a request out, while a link loads the next
page, and while anything wears the mark its tag names. The mark's name is
the server's (``PAGE_LOADING``); the script holds none of its own."""

from pathlib import Path

from tests.web.node import EVENTS, run

PROGRESS_JS = Path("app/components/web_frontend/static/js/progress.js")
WEB = Path("app/components/web_frontend")

# The tag the macro writes, with the bar just before it; ``marked`` stands
# in for the page, ``fire`` for its events. The mark is a made-up name, so
# a script that spelled its own would not see it.
STUBS = (
    EVENTS
    + """
const classes = new Set();
const bar = { classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } };
let marked = false;
global.window = { location: { origin: 'http://app' }, addEventListener: on };
global.document = {
  addEventListener: on,
  body: { addEventListener: on },
  currentScript: { dataset: { mark: 'data-made-up' }, previousElementSibling: bar },
  querySelector: (sel) => (sel === '[data-made-up]' && marked ? {} : null),
};
require(PROGRESS_JS);
const seen = [];
const look = () => seen.push(classes.has('is-loading'));
"""
)


def _run(steps: str) -> list[bool]:
    return run(
        STUBS + steps + "\nconsole.log(JSON.stringify(seen));", PROGRESS_JS=PROGRESS_JS
    )


def test_it_runs_while_part_of_the_page_is_still_on_its_way() -> None:
    """A section that renders before its data (``loading_note``, the
    Container section's first read) keeps the bar going until it lands."""
    assert _run(
        "marked = true; fire('htmx:load', {}); look();"
        "marked = false; fire('htmx:load', {}); look();"
    ) == [True, False]


def test_it_stops_when_a_request_ends_even_if_its_sender_was_swapped_out() -> None:
    """A live frame can swap out the element that sent a request while it
    is out: htmx's ``afterRequest`` then fires on a detached element and
    never bubbles here, so the bar counts the request down on ``loadend``."""
    assert _run(
        "const ends = [];"
        "const xhr = { addEventListener: (n, fn) => { if (n === 'loadend') ends.push(fn); } };"
        "fire('htmx:beforeRequest', { detail: { xhr } }); look();"
        "ends.forEach((fn) => fn()); look();"
    ) == [True, False]


NAVIGATES_HARNESS = """
const { navigates } = require(PROGRESS_JS);
const link = (more = {}) => ({ origin: 'http://app', target: '',
  getAttribute: () => more.href || '/overseer/components/cache',
  hasAttribute: (name) => name in more, ...more });
const click = (to, more = {}) => ({ button: 0, defaultPrevented: false,
  target: { closest: () => to }, ...more });
global.window = { location: { origin: 'http://app' } };
console.log(JSON.stringify({
  link: navigates(click(link())),
  new_tab: navigates(click(link(), { metaKey: true })),
  other_site: navigates(click(link({ origin: 'http://elsewhere' }))),
  target_blank: navigates(click(link({ target: '_blank' }))),
  download: navigates(click(link({ download: '' }))),
  anchor: navigates(click(link({ href: '#top' }))),
  htmx_took_it: navigates(click(link(), { defaultPrevented: true })),
  not_a_link: navigates(click(null)),
}));
"""


def test_only_a_click_that_leaves_the_page_starts_it() -> None:
    """A link that loads another page here starts it; htmx shows its own
    requests, and a new tab, another site, a download (which replaces no
    page, so the bar would run for good) or an anchor leave it alone."""
    assert run(NAVIGATES_HARNESS, PROGRESS_JS=PROGRESS_JS) == {
        "link": True,
        "new_tab": False,
        "other_site": False,
        "target_blank": False,
        "download": False,
        "anchor": False,
        "htmx_took_it": False,
        "not_a_link": False,
    }
