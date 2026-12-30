"""How the default agent reads the tracker and proposes changes to it: its
tools, and a context module saying when to."""

from typing import Any

TRACKER_MODULE = "tracker"
# What the default agent, Overseer's chat, is granted: the tracker's tools.
DEFAULT_AGENT_TOOLS = ("tracker", "tracker_change")
DEFAULT_AGENT_MODULES = (TRACKER_MODULE,)

# Text only (no fetcher), so it is edited in Agents like any other module;
# the tool does the reading.
TRACKER_GUIDE = """Tracker. You can read the project's issues and \
milestones. When someone asks what is left, what is done, how the bugs are \
going or what an issue says, look it up before answering; never answer from \
memory.
- "Milestone 82" is its number here; a milestone can be asked for by name.
- Answer with the items by name, not only their count, and say when it was \
last synced if that is more than a day ago.
- When someone wants an issue opened, moved, commented on or closed, or a \
milestone opened or changed, propose it with `tracker_change`: it is made where the work is \
tracked once they approve the card, and not before."""


def tracker_module_definition() -> dict[str, Any]:
    """The seed row for how the default agent reads the tracker."""
    return {
        "slug": TRACKER_MODULE,
        "name": "Tracker",
        "description": "When to read the project's issues and milestones",
        "category": "tracker",
        "prompt_content": TRACKER_GUIDE,
        "context_key": TRACKER_MODULE,
    }
