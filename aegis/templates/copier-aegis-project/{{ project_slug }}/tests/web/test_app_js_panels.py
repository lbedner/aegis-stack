"""What opens over a page (static/js/app.js): the drawer, the dialog, menus,
tabs and folds, and what closes each."""

from tests.web.node import run_app_js


def test_what_lies_over_a_side_chat_closes_alone() -> None:
    """Escape, or a click beside it, closes the drawer or the modal and not
    the side chat it was opened from; a click on the page itself still
    reaches the page. A decided batch leaves nothing unsaved to hold it."""
    out = run_app_js(
        """
        const spot = (...marks) => ({ closest: (sel) => (marks.includes(sel) ? {} : null), matches: (sel) => marks.includes(sel) });
        const panel = (id) => ({ id, open: false, dataset: {}, contains: () => false, querySelector: () => null,
                                 close() { this.open = false; } });
        const drawer = panel('drawer'), modal = panel('dialog');
        document.getElementById = (id) => ({ drawer, dialog: modal })[id] || null;
        require(APP_JS);
        // Whether the sheet under it (a side chat's own listeners) hears the event.
        const heard = (name, event) => { let on = true; fire(name, { stopPropagation: () => { on = false; }, preventDefault: () => {}, ...event }); return on; };
        const escape = () => heard('keydown', { key: 'Escape', target: spot() });
        const out = { alone: escape() };
        drawer.open = true;
        out.escape = [escape(), drawer.open];
        drawer.open = true;
        out.scrim = [heard('click', { target: spot('[data-scrim]') }), drawer.open];
        drawer.open = true;
        out.page = [heard('click', { target: spot() }), drawer.open];
        modal.open = true;
        out.modal = escape();
        modal.open = false;
        drawer.open = true; drawer.dataset.dirty = '1';
        fire('htmx:afterSwap', { detail: { target: {}, elt: { matches: (sel) => sel === '[data-change-batch]', closest: () => drawer } } });
        out.decided = drawer.dataset.dirty ?? null;
        console.log(JSON.stringify(out));
        """
    )

    assert out == {
        "alone": True,
        "escape": [False, False],
        "scrim": [False, False],
        "page": [True, False],
        "modal": False,
        "decided": None,
    }


def test_clicking_off_closes_unless_something_is_unsaved() -> None:
    """Light dismiss: a click outside (or Escape) closes a panel, a row
    click switches to that item, and typed-but-unsaved work holds it open
    with a toast, as does a step deep (its Back): a click off would lose
    the way back. The X still closes on purpose."""
    out = run_app_js(
        """
        const toasts = [];
        window.dispatchEvent = (e) => toasts.push(e.detail && e.detail.text);
        htmx.ajax = () => Promise.resolve();
        const { outsideClick, dismiss } = require(APP_JS);
        function panel(dirty, deep) {
          let closed = false;
          return { open: true, dataset: { param: 'post', ...(dirty ? { dirty: '1' } : {}) },
                   contains: (t) => t.inside === true, close: () => { closed = true; },
                   querySelector: (sel) => (deep && sel === '[data-dialog-back]' ? {} : null),
                   get closed() { return closed; } };
        }
        const at = (spot) => ({ inside: spot === 'inside',
          closest: (sel) => (spot === 'row' && sel.includes('[href*="post="]') ? {} : null)
                            || (spot === 'modal' && sel === 'dialog[open]' ? {} : null) });
        const clean = panel(false), dirty = panel(true);
        const results = {
          clean_outside: outsideClick(clean, at('outside')),
          dirty_outside: outsideClick(dirty, at('outside')),
          clean_row: outsideClick(clean, at('row')),
          dirty_row: outsideClick(dirty, at('row')),
          inside: outsideClick(clean, at('inside')),
          modal: outsideClick(clean, at('modal')),
        };
        dismiss(dirty); results.dirty_closed = dirty.closed; results.toasts = toasts.length;
        dismiss(clean); results.clean_closed = clean.closed;
        const deep = panel(false, true);
        dismiss(deep); results.deep_closed = deep.closed; results.deep_toast = toasts.at(-1);
        console.log(JSON.stringify(results));
        """
    )
    assert out == {
        "clean_outside": "close",
        "dirty_outside": "hold",
        "clean_row": "ignore",
        "dirty_row": "hold",
        "inside": "ignore",
        "modal": "ignore",
        "dirty_closed": False,
        "toasts": 1,
        "clean_closed": True,
        "deep_closed": False,
        "deep_toast": "Use Back, or × to close",
    }


def test_a_dropdown_at_the_foot_of_the_window_opens_above() -> None:
    """The Deployments "More" menu ran off the bottom of the window; one
    that fits below still opens below."""
    out = run_app_js(
        """
        window.innerHeight = 800;
        document.documentElement = { clientWidth: 400 };
        const { placeDropdown } = require(APP_JS);
        // A menu 200px tall under a button whose top is at ``top``.
        function opened(top) {
          const menu = { style: {}, classList: { contains: (c) => c === 'left-0' },
            getBoundingClientRect() {
              const up = this.style.bottom === '100%';
              const at = up ? top - 200 : top + 30;
              return { top: at, bottom: at + 200, left: 20, right: 220 };
            } };
          return { open: true, lastElementChild: menu,
                   getBoundingClientRect: () => ({ top }) };
        }
        const foot = opened(700), head = opened(100);
        placeDropdown(foot); placeDropdown(head);
        console.log(JSON.stringify({ foot: foot.lastElementChild.style.bottom,
                                     head: head.lastElementChild.style.bottom }));
        """
    )
    assert out == {"foot": "100%", "head": ""}


def test_a_dropdown_its_table_would_cut_off_is_placed_on_the_window() -> None:
    """A last row's menu opened into the part its table clips, under or
    over (``pinDropdown``): placed on the window, where it already was and
    as wide; one that fits is left alone. A scroll of what holds it shuts
    it, one beside it does not."""
    out = run_app_js(
        """
        window.innerHeight = 800;
        document.documentElement = { clientWidth: 1000 };
        global.getComputedStyle = (el) => ({ overflowX: el.overflow || 'visible', overflowY: 'visible' });
        const { placeDropdown, unpin } = require(APP_JS);
        // A menu 80px tall under the last row of a table whose scroll box ends
        // at ``foot``; the page around it clips nothing.
        function opened(foot) {
          const page = {};
          const box = { overflow: 'auto', parentElement: page,
            getBoundingClientRect: () => ({ top: 100, bottom: foot, left: 0, right: 1000 }) };
          const menu = { style: {}, classList: { contains: (c) => c === 'right-0' },
            getBoundingClientRect: () => ({ top: 230, bottom: 310, left: 700, right: 900, width: 200, height: 80 }) };
          return { open: true, lastElementChild: menu, parentElement: box,
                   removeAttribute() { this.open = false; },
                   getBoundingClientRect: () => ({ top: 200 }) };
        }
        const cut = opened(240), whole = opened(400);
        placeDropdown(cut); placeDropdown(whole);
        const shut = opened(240);
        placeDropdown(shut); shut.open = false; placeDropdown(shut);
        const of = (d) => { const s = d.lastElementChild.style; return [s.position, s.top, s.left, s.width]; };
        // What holds a placed menu scrolls (or the window is resized): it shuts.
        const held = opened(240);
        placeDropdown(held);
        unpin({ contains: () => false });
        const beside = held.open;
        unpin({ contains: (el) => el === held });
        console.log(JSON.stringify({ cut: of(cut), whole: of(whole), shut: of(shut),
                                     beside, scrolled: held.open }));
        """
    )
    assert out["cut"] == ["fixed", "230px", "700px", "200px"]
    assert out["whole"] == ["", "", "", ""]
    assert out["shut"] == ["", "", "", ""]
    assert (out["beside"], out["scrolled"]) == (True, False)


def test_a_dropdown_closes_on_a_click_off_it_or_on_an_entry() -> None:
    """One listener for every menu (a thousand-row table has a menu a
    row): a click elsewhere or on one of its entries closes it; its own
    button and a heading in it do not."""
    out = run_app_js(
        """
        const { closesDropdown } = require(APP_JS);
        const menu = { contains: (t) => t.inside };
        const at = (spot) => ({ inside: spot !== 'outside',
          closest: (sel) => (spot === 'entry' && sel.includes('[role="menu"] button') ? {} : null) });
        console.log(JSON.stringify(['outside', 'entry', 'button', 'heading']
          .map((spot) => closesDropdown(menu, at(spot)))));
        """
    )

    assert out == [True, True, False, False]


def test_a_line_in_a_hidden_tab_shows_its_tab_and_a_reread_keeps_it() -> None:
    """A note's line in the transcript shows the Transcript tab first; when
    the view re-reads itself (a meeting while the bot is in), the tab picked
    stays picked; something outside any tab changes nothing."""
    out = run_app_js(
        """
        const { revealTab } = require(APP_JS);
        // A view's tabs (layout.html's ``tabbed``): its buttons and its panels.
        const view = (shown) => {
          const tabs = { dataset: { tabs: 'meeting' }, matches: () => true };
          // Each button and panel is this view's own: no tabs nested between.
          const inTabs = (sel) => (sel === '[data-tabs]' ? tabs : null);
          const buttons = ['notes', 'transcript'].map((key) => {
            const attrs = {};
            return { dataset: { tab: key }, attrs, setAttribute: (k, v) => { attrs[k] = v; }, closest: inTabs };
          });
          const panels = ['notes', 'transcript'].map((key) => (
            { dataset: { tabPanel: key }, hidden: key !== shown, parentElement: tabs, closest: inTabs }));
          tabs.querySelectorAll = (sel) => (sel.includes('tablist') ? buttons : sel === '[data-tabs]' ? [] : panels);
          tabs.querySelector = (sel) => panels.find((p) => sel.includes(`"${p.dataset.tabPanel}"`));
          return { tabs, buttons, panels };
        };
        const first = view('notes');
        revealTab({ closest: (s) => (s === '[data-tab-panel]' ? first.panels[1] : null) });
        revealTab({ closest: () => null });
        const reread = view('notes');
        fire('htmx:load', { detail: { elt: reread.tabs } });
        console.log(JSON.stringify({
          hidden: first.panels.map((p) => p.hidden),
          selected: first.buttons.map((b) => b.attrs['aria-selected']),
          kept: reread.panels.map((p) => p.hidden),
        }));
        """
    )

    assert out == {
        "hidden": [True, False],
        "selected": ["false", "true"],
        "kept": [True, False],
    }


def test_a_line_linked_to_in_a_fold_opens_every_fold_around_it() -> None:
    """A link to a line inside folds opens
    each fold it sits in, so the line is there to land on."""
    out = run_app_js(
        """
        const { revealTab } = require(APP_JS);
        // A line two folds deep: each fold it sits in opens, nothing above them.
        const page = { closest: () => null };
        const outer = { open: false, parentElement: page };
        const inner = { open: false, parentElement: { closest: (s) => (s === 'details' ? outer : null) } };
        revealTab({ closest: (s) => (s === 'details' ? inner : null) });
        console.log(JSON.stringify([inner.open, outer.open]));
        """
    )

    assert out == [True, True]


def test_a_refusal_that_is_not_a_form_is_said_never_swapped_in() -> None:
    """A 422 swaps for its re-rendered form; one in JSON (a service's
    refusal) would blank the part of the page it targets."""
    out = run_app_js(
        """
        const toasts = [];
        window.dispatchEvent = (e) => toasts.push(e.detail && e.detail.text);
        require(APP_JS);
        const reply = (type, body) => ({ status: 422, responseText: body,
          getResponseHeader: (h) => (h.toLowerCase() === 'content-type' ? type : null) });
        const json = { xhr: reply('application/json', '{"detail": "No agent called x"}'),
                       elt: { dataset: {} }, shouldSwap: true };
        const form = { xhr: reply('text/html; charset=utf-8', '<form></form>'),
                       elt: { dataset: {} }, shouldSwap: true };
        fire('htmx:beforeSwap', { detail: json });
        fire('htmx:beforeSwap', { detail: form });
        console.log(JSON.stringify({ json: json.shouldSwap, form: form.shouldSwap, toasts }));
        """
    )
    assert out == {"json": False, "form": True, "toasts": ["No agent called x"]}


def test_a_drawer_for_an_item_no_longer_there_closes() -> None:
    """Deleted from that very drawer, or a stale link: the drawer closes
    (its parameter leaves the address) and stays closed once the load is
    over, no error; any other failure says so."""
    out = run_app_js(
        """
        let closed = false;
        const toasts = [];
        window.dispatchEvent = (e) => toasts.push(e.detail && e.detail.text);
        const drawer = { open: true, dataset: {}, querySelector: () => null,
                         show() { this.open = true; }, close() { this.open = false; closed = true; } };
        document.getElementById = (id) => (id === 'drawer' ? drawer : null);
        require(APP_JS);
        const failed = (target, status) => fire('htmx:responseError',
          { detail: { elt: { dataset: {} }, target: { id: target }, xhr: { status } } });
        // htmx resolves its promise on any status, after the error event.
        htmx.ajax = () => { failed('drawer-body', 404); return Promise.resolve(); };
        const link = { dataset: { drawerParam: 'run', drawerUrl: '/overseer/runner/runs/9' } };
        fire('htmx:load', { detail: { elt: { querySelector: () => link } } });
        failed('overseer-main', 500);
        setTimeout(() => console.log(JSON.stringify({ closed, open: drawer.open, toasts })), 0);
        """
    )
    assert out == {"closed": True, "open": False, "toasts": ["Request failed (500)"]}
