"""Her pages in a call (``domains.pages``), turn by turn: what her tile
shows while she is listening (``card.Card.update``). What the meeting
shows is read on the bot's beat (``run._Pulse``), so a change made
anywhere (the terminal, the API, Overseer, her voice) is on her tile by
the next one, starting from its first page."""

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from app.services.meetings.models import PagesShown

Read = Callable[[], PagesShown | None]


class Page(BaseModel):
    """The page her tile shows now: which of how many."""

    model_config = ConfigDict(frozen=True)

    title: str
    text: str
    at: int
    of: int


class Turns:
    """The meeting's pages in turn (``read``: the last read of them), each
    for its seconds from the moment they changed; one page is held still."""

    def __init__(self, read: Read) -> None:
        self.read = read
        self.key: tuple[object, ...] | None = None
        self.since = 0.0

    def now(self, at: float) -> Page | None:
        """The page at ``at`` (the loop's clock), if the meeting has any."""
        shown = self.read()
        if (key := _key(shown)) != self.key:
            self.key, self.since = key, at
        if shown is None:
            return None
        turn = int((at - self.since) // shown.seconds) % len(shown.pages)
        page = shown.pages[turn]
        return Page(title=page.title, text=page.text, at=turn + 1, of=len(shown.pages))


def _key(shown: PagesShown | None) -> tuple[object, ...] | None:
    """What makes a change of pages: which, in what order, how long each."""
    if shown is None:
        return None
    return (shown.seconds, *((p.id, p.title, p.text) for p in shown.pages))
