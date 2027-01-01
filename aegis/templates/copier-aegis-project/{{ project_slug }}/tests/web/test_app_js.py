"""The page as a whole (static/js/app.js, run in node): re-read after a direct
API action, its place kept or let go as the address changes, its link marked
in the sidebar."""

from tests.web.node import run_app_js


def test_closing_a_drawer_cleans_up_its_contents() -> None:
    out = run_app_js(
        """
        const body = { innerHTML: 'stream' };
        const drawer = { id: 'drawer', dataset: { dirty: 'true', param: 'run' },
                         querySelector: () => body };
        const swaps = [];
        htmx.swap = (target, content, options) => {
          swaps.push([target === body, content, options.swapStyle]);
          target.innerHTML = content;
        };
        window.location.href = 'http://app/overseer?run=123&keep=yes';
        global.history = { state: null, replaceState: (_, __, url) => { window.location.href = url.href; } };
        require(APP_JS);
        fire('close', { target: drawer });
        body.innerHTML = 'another stream';
        drawer.dataset.dirty = 'true';
        window.location.href = 'http://app/overseer?run=456&keep=yes';
        fire('close', { target: drawer });
        console.log(JSON.stringify([swaps, body.innerHTML, drawer.dataset.dirty ?? null, window.location.href]));
        """
    )

    assert out == [
        [[True, "", "innerHTML"], [True, "", "innerHTML"]],
        "",
        None,
        "http://app/overseer?keep=yes",
    ]


def test_a_finished_action_reloads_the_same_url_query_and_all() -> None:
    out = run_app_js(
        """
        window.location.pathname = '/overseer/components/storage/browse';
        window.location.search = '?bucket=demo-files&prefix=invoices%2F';
        const requested = [];
        htmx.ajax = (verb, url) => requested.push(url);
        require(APP_JS);
        fire('htmx:afterRequest',
          { detail: { elt: { dataset: { apiDone: 'File deleted' } }, successful: true } });
        console.log(JSON.stringify(requested));
        """
    )
    assert out == [
        "/overseer/components/storage/browse?bucket=demo-files&prefix=invoices%2F"
    ]


def test_a_live_stream_swap_has_no_target_and_breaks_nothing() -> None:
    """The SSE extension's swaps raise ``htmx:afterSwap`` without a
    ``target``; the swap handlers must let them pass."""
    out = run_app_js(
        """
        require(APP_JS);
        fire('htmx:afterSwap', { detail: { elt: {} } });
        console.log('true');
        """
    )

    assert out is True


def test_the_sidebar_marks_the_page_it_leads_to() -> None:
    """The sidebar stays put across navigation, so the current mark moves
    to the link whose page holds the new address (a section under it
    included), and only the home link for the home page itself."""
    out = run_app_js(
        """
        const { markCurrent } = require(APP_JS);
        const link = (href) => {
          const attrs = {};
          return { attrs, getAttribute: () => href,
                   setAttribute: (k, v) => { attrs[k] = v; },
                   removeAttribute: (k) => { delete attrs[k]; } };
        };
        const links = ['/overseer', '/overseer/services/payment', '/overseer/services/ai'].map(link);
        links[2].attrs['aria-current'] = 'page';
        markCurrent(links, '/overseer/services/payment/transactions');
        console.log(JSON.stringify(links.map((l) => l.attrs['aria-current'] || null)));
        """
    )

    assert out == [None, "page", None]


def test_a_new_page_opens_at_its_top_and_a_control_on_it_keeps_its_place() -> None:
    """A link swaps only what is right of the sidebar, so the window, and on
    a wide screen the box the page scrolls in (issue 714), kept the last
    page's scroll: a new page now opens at its top. A pager, a
    filter or a chart's window changes only the query, and keeps its
    place; an address naming a place on the page (``#disk``) shows it."""
    opened = ["/overseer/components/database", "/overseer/components/server"]
    out = run_app_js(
        """
        const scrolled = [];
        window.scrollTo = (x, y) => scrolled.push(window.location.pathname + window.location.search);
        const inner = [];
        document.getElementById = (id) => (id === 'app-content' ? { scrollTo: () => inner.push(window.location.pathname) } : null);
        require(APP_JS);
        const go = (path, search = '', hash = '') => {
          fire('htmx:beforeHistorySave', {});
          Object.assign(window.location, { pathname: path, search, hash });
          fire('htmx:pushedIntoHistory', {});
        };
        window.location.pathname = '/overseer/components/scheduler';
        go('/overseer/components/database');
        go('/overseer/components/database', '?window=7');
        go('/overseer/resources', '', '#disk');
        go('/overseer/components/server');
        console.log(JSON.stringify([scrolled, inner]));
        """
    )

    assert out == [opened, opened]
