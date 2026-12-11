"""The profile editor's voice search (``designer``) as Flet dropdowns: a
checklist's ticked option as a value, and the accent checklist as one
dropdown of languages and their accents."""

from typing import Any

# The search's filters were sent (``finder.SENT``): a cleared one stays so.
SENT = "filtered"


def ticked(options: list[dict[str, Any]], named: bool = False) -> str:
    """A checklist's first ticked option, as a dropdown's value."""
    found = next((o for o in options if o["checked"]), None)
    if found is None:
        return ""
    return f"{found['name']}:{found['value']}" if named else found["value"]


def accent_choices(options: list[dict[str, Any]]) -> dict[str, str]:
    """The accent checklist as one dropdown: each language (all its
    accents), its accents indented under it."""
    return {"": "Any"} | {
        f"{o['name']}:{o['value']}": f"    {o['label']}"
        if o["indent"]
        else f"{o['label']} (all)"
        for o in options
    }


def accent_picked(value: str) -> dict[str, list[str]]:
    """An accent dropdown's value as the filters it sets: a language, or
    one accent."""
    name, _, picked = value.partition(":")
    return {"language": [], "accent_of": []} | ({name: [picked]} if picked else {})
