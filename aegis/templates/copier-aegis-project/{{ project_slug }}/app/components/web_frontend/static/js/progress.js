// The bar along the top, drawn with this script by ``page_progress``
// (components/macros/feedback.html): on while htmx has a request out, from
// a click on a link that loads another page here until that page replaces
// this one, and while anything wears the mark this tag names
// (``data-mark``: a section whose data a live stream brings, written by
// ``loading_note``). The mark's name is the server's (``PAGE_LOADING``).

// A link htmx took, a new tab, another site, a download or an anchor
// replaces no page here, so it never starts the bar.
function navigates(event) {
  const modified = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
  if (event.button !== 0 || modified || event.defaultPrevented) return false;
  const link = event.target.closest && event.target.closest('a[href]');
  if (!link || link.target || link.hasAttribute('download')) return false;
  return link.origin === window.location.origin && !link.getAttribute('href').startsWith('#');
}

// Mounted in a page; required in node (tests), only ``navigates`` is used.
(() => {
  if (typeof document === 'undefined' || !document.currentScript) return;
  const tag = document.currentScript;
  const bar = tag.previousElementSibling;
  const marked = `[${tag.dataset.mark}]`;
  let requestsOut = 0;
  let leaving = false;

  function sync() {
    const on = leaving || requestsOut > 0 || document.querySelector(marked) !== null;
    bar.classList.toggle('is-loading', on);
  }

  document.addEventListener('click', (event) => {
    if (!navigates(event)) return;
    leaving = true;
    sync();
  });
  // Counted down when the request ends, not on htmx:afterRequest: that
  // fires on the element that sent it, and one a live frame swapped out
  // while its request was out is no longer in the page.
  document.body.addEventListener('htmx:beforeRequest', (event) => {
    requestsOut += 1;
    sync();
    event.detail.xhr.addEventListener('loadend', () => {
      requestsOut -= 1;
      sync();
    }, { once: true });
  });
  // The page's first paint, and every swap after it (a stream's included).
  document.body.addEventListener('htmx:load', sync);
  // Back to this page from the browser's cache: nothing is loading.
  window.addEventListener('pageshow', () => {
    leaving = false;
    sync();
  });
})();

if (typeof module !== 'undefined') module.exports = { navigates };
