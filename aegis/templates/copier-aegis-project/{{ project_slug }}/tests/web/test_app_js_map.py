"""Which of the map's nodes stay lit (static/js/app.js): the one hovered and
its neighbours, through each live frame, until the pointer leaves."""

from tests.web.node import run_app_js


def test_what_stays_lit_when_the_rest_of_the_map_dims() -> None:
    """Hovering a node: it and every node a line joins it to. A dry path's
    parts (``?lit=``): they alone, and with them the lines between two of
    them (``applyMapFocus``)."""
    out = run_app_js(
        """
        const { mapFocus, pathFocus } = require(APP_JS);
        const lines = [{ from: 'service_auth', to: 'database' },
                       { from: 'service_payment', to: 'outside:Stripe' },
                       { from: 'service_documents', to: 'database' }];
        console.log(JSON.stringify({
          hovered: [...mapFocus(lines, 'database')].sort(),
          path: [...pathFocus('service_blog,database')].sort(),
        }));
        """
    )

    assert out == {
        "hovered": ["database", "service_auth", "service_documents"],
        "path": ["database", "service_blog"],
    }


def test_a_live_frame_swaps_in_already_focused() -> None:
    """A live frame's nodes take the hovered focus as they are swapped in,
    before they paint: on ``htmx:load``, after the settle delay, each frame
    showed its dimmed nodes lit and faded them back, a flicker a second."""
    out = run_app_js(
        """
        const dimmed = {};
        const node = (key) => ({ dataset: { node: key },
                                 toggleAttribute: (name, on) => { dimmed[key] = on; } });
        const nodes = [node('database'), node('service_auth'), node('worker')];
        const lines = [{ dataset: { from: 'service_auth', to: 'database' },
                         toggleAttribute: () => {} }];
        const map = { querySelectorAll: (s) => (s.startsWith('path') ? lines : nodes) };
        const root = { dataset: { hover: 'database' }, querySelector: () => map };
        document.getElementById = (id) => (id === 'overview-stack' ? root : null);
        require(APP_JS);
        fire('htmx:afterSwap', { detail: { elt: {} } });
        console.log(JSON.stringify(dimmed));
        """
    )

    assert out == {
        "database": False,
        "service_auth": False,
        "worker": True,
    }


def test_a_maps_focus_follows_the_pointer_and_nothing_holds_it() -> None:
    """A node lights while hovered and lets go when the pointer leaves it,
    the window included; a click holds nothing, so nothing stays dimmed."""
    out = run_app_js(
        """
        const root = { dataset: {}, querySelector: () => null };
        document.getElementById = (id) => (id === 'overview-stack' ? root : null);
        require(APP_JS);
        const node = { dataset: { node: 'database' } };
        const over = (sel) => (sel === '[data-map] [data-node]' ? node : sel === '[data-map]' ? {} : null);
        const seen = [];
        const focus = () => root.dataset.pinned || root.dataset.hover || '';
        fire('mouseover', { target: { closest: over } }); seen.push(focus());
        // A click holds nothing: off the node, nothing stays lit.
        fire('click', { target: { closest: over } });
        fire('mouseover', { target: { closest: (sel) => (sel === '[data-map]' ? {} : null) } });
        seen.push(focus());
        // Out of the window straight from a node: no mouseover follows to clear it.
        fire('mouseover', { target: { closest: over } });
        fire('mouseout', { relatedTarget: null });
        seen.push(focus());
        console.log(JSON.stringify(seen));
        """
    )

    assert out == ["database", "", ""]
