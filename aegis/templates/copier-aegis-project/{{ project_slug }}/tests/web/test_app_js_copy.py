"""The app's one copier (static/js/app.js): a button's own text, a file
fetched when pressed, or what the page shows."""

from tests.web.node import run_app_js

COPY = """
const toasts = [];
window.dispatchEvent = (e) => toasts.push(e.detail);
const written = [];
// Node ships its own read-only navigator; replace it outright.
Object.defineProperty(globalThis, 'navigator', {
  value: { clipboard: { writeText: async (t) => { written.push(t); } } },
  configurable: true,
});
require(APP_JS);
const press = (button) => fire('click', { target: {
  closest: (sel) => (sel.split(', ').some((one) => one.slice(1, -1) in button.marks)
    ? button : null) } });
"""


def test_any_copy_button_copies_its_text() -> None:
    """One copier for the whole app: a ``data-copy`` button's text goes to
    the clipboard, and a button with no tick of its own says so in a toast."""
    out = run_app_js(
        COPY
        + """
        press({ marks: { 'data-copy': 1 }, dataset: { copy: 'postgres://db' },
                querySelector: () => null });
        setTimeout(() => console.log(JSON.stringify({ written, toasts })), 0);
        """
    )
    assert out["written"] == ["postgres://db"]
    assert out["toasts"][-1]["tone"] == "ok"


def test_a_file_too_big_for_the_page_is_fetched_when_copied() -> None:
    """An export's whole text (``data-copy-url``) is read when pressed, so
    the dialog never carries thousands of rows on every tick; the clipboard
    takes the pending read, so the press still counts as the reader's on a
    browser that asks for one (Safari)."""
    out = run_app_js(
        COPY
        + """
        const asked = [];
        global.fetch = async (url) => { asked.push(url); return { text: async () => 'date,payee\\n' }; };
        global.Blob = class { constructor(parts) { this.text = async () => parts.join(''); } };
        global.ClipboardItem = class { constructor(items) { this.items = items; } };
        navigator.clipboard.write = async ([item]) => {
          written.push(await (await item.items['text/plain']).text());
        };
        press({ marks: { 'data-copy-url': 1 }, dataset: { copyUrl: '/transactions/export?format=csv' },
                querySelector: () => null });
        setTimeout(() => console.log(JSON.stringify({ asked, written })), 10);
        """
    )

    assert out == {
        "asked": ["/transactions/export?format=csv"],
        "written": ["date,payee\n"],
    }


def test_a_copy_from_the_page_takes_each_line_without_its_buttons() -> None:
    """A transcript copied from the page reads one line each, its label then
    its words, with the buttons among the words left out."""
    # A transcript on the page: each line's label and its words, one with a
    # button among them, as ``_macros.html``'s ``transcript`` draws them.
    out = run_app_js(
        COPY
        + """
        const said = (text, buttons = []) => ({ cloneNode: () => ({
          querySelectorAll: () => buttons.map((label) => ({ remove: () => {
            text = text.replace(label, ''); } })),
          get textContent() { return text; } }) });
        const lines = [
          { dataset: { copyLine: 'Ada [00:00]' }, querySelector: () => said('Hello. ') },
          { dataset: { copyLine: 'Grace [00:01]' },
            querySelector: () => said('Ship it scheduler', ['scheduler']) },
        ];
        document.querySelectorAll = (sel) =>
          (sel === '#meeting-transcript [data-copy-line]' ? lines : []);
        press({ marks: { 'data-copy-from': 1 }, dataset: { copyFrom: '#meeting-transcript' },
                querySelector: () => null });
        setTimeout(() => console.log(JSON.stringify(written)), 0);
        """
    )

    assert out == ["Ada [00:00]: Hello.\nGrace [00:01]: Ship it\n"]
