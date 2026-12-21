"""How much a listing tool gives, and the word it leaves when there was
more: cut with nothing said, a reader took the ones shown for all of them
(a node's edges, 2026-12-16)."""

# The most a caller may raise a list to (``ontology``'s ``limit``): a script
# that filters a list and prints its answer needs all of it.
from app.core.ontology.summary import MAX_LIMIT as MAX_LIMIT

# The most a listing tool returns (an ``ontology`` call's nodes and edges,
# requests, plugins, a bucket's files); each says when there were more.
MAX_NODES = 100


NARROW = (
    "shown: narrow with `text`, matched in the id and the description "
    f"(`table:public.`, `security`), or raise `limit` (at most {MAX_LIMIT}) in a"
    " script that filters them."
)
HELD_LAST = (
    "edges shown, what it holds last: `total` counts each kind, `limit` (at"
    f" most {MAX_LIMIT}) gives more."
)
NEWEST = "shown, the newest: name a `route` for one route's."
WALKED = "hops shown, in the order walked."
SOME_CUT = (
    "of these nodes' edges are cut: count from each one's `total`, or raise"
    f" `limit` (at most {MAX_LIMIT})."
)


def held(asked: int, most: int) -> int:
    """A caller's count, held between one and ``most``: one below, a slice
    counted from the end; one above, the whole list."""
    return max(1, min(asked, most))


def said(note: str | None, more: str) -> str:
    """``note`` with ``more`` after it."""
    return " ".join(filter(None, (note, more)))


def cut(note: str | None, total: int, limit: int, shown: str = NARROW) -> str | None:
    """``note``, saying so when a list of ``total`` stops at ``limit``: cut
    with nothing said, a reader took the first hundred for all of them."""
    if total <= limit:
        return note
    return said(note, f"{limit} of {total} {shown}")
