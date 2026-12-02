"""The keyword leg of a search, beside the vectors.

An embedding finds chunks about a subject and does poorly on an exact
name: ask for a function, a setting or a file and a loosely related chunk
can outrank the one that spells it. So the names a question spells out
are looked for as written, in the same collection (Chroma's own document
filter: no second index to keep), and a chunk that holds one is ranked
ahead of the vectors' (``shaping.ranked``), its score still how near it
is. A question in plain words names nothing and is the vectors' alone.
"""

import asyncio
import re
from typing import Any

from .models import SearchResult
from .shaping import found

# The chunks holding a name that a search reads: the nearest of them.
LIMIT = 50

# Something quoted (backticks or double quotes), or a word.
_SPELLED = re.compile(r'[`"]([^`"\s]+)[`"]|([A-Za-z_][\w./-]*)')


def _is_code(word: str) -> bool:
    """A word no sentence has: an underscore, a digit or a dot inside it,
    or a capital inside a word with small letters (``camelCase``,
    ``HTTPException``). An acronym alone (``API``) is a plain word, and so
    is one joined by a hyphen or a slash (``read-only``, ``and/or``)."""
    if not re.search(r"[A-Za-z]{2}", word):
        return False
    humped = re.search(r"[a-z]", word) and re.search(r"[A-Z]", word[1:])
    return bool(re.search(r"[_\d.]", word) or humped)


def names(query: str) -> list[str]:
    """The names ``query`` spells out, each once, as they come: whatever
    is quoted, and each word that looks like code."""
    found: dict[str, None] = {}
    for quoted, word in _SPELLED.findall(query):
        word = word.rstrip("./-")
        if quoted or _is_code(word):
            found[quoted or word] = None
    return list(found)


async def held(
    collection: Any, query: str, where: dict[str, Any] | None, vector: list[float]
) -> dict[str, SearchResult]:
    """The chunks of ``collection`` (within ``where``) that hold a name
    ``query`` spells out, by id, each saying which (``matched``): the
    nearest ``LIMIT`` of them to ``vector``, in one read for all the names."""
    spelled = names(query)
    if not spelled:
        return {}
    holds: list[dict[str, Any]] = [{"$contains": name} for name in spelled]
    hits = found(
        await asyncio.to_thread(
            collection.query,
            query_embeddings=[vector],
            n_results=LIMIT,
            where=where,
            where_document=holds[0] if len(holds) == 1 else {"$or": holds},
            include=["documents", "metadatas", "distances"],
        )
    )
    for hit in hits.values():
        hit.matched = [name for name in spelled if name in hit.content]
    return hits
