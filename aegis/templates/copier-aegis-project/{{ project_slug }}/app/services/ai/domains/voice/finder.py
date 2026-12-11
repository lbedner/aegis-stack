"""The Voice step's search, as the page's other big lists search (the model
catalog): the voices narrowed by provider, gender, tone and accent, and by
text, the first ``LIMIT`` of them listed and how many matched; and each
filter's options, as its checklist offers them. Accents come grouped by
language, the way Logs groups a page's containers: a language ticked takes
every accent of it.

Opened (no filter sent yet), the search is for voices like the chosen
one: its provider and accent (its gender and tone too would often leave
none).
"""

from typing import Any

from .overview import Frozen
from .traits import TONE_FAMILIES
from .tts import server

# Each filter by the name it rides in the query as, and the voice's field.
FILTERS = {
    "provider": "provider",
    "gender": "gender",
    "family": "family",
    "language": "language",
    "accent_of": "accent",
}
# A filter sent: the form says so, so a filter cleared stays cleared (an
# unticked checklist sends nothing).
SENT = "filtered"
LIMIT = 50


class VoiceChoice(Frozen):
    """A voice as the designer offers it: who it sounds like (``detail``,
    as a line), its tone family and its accent's language."""

    id: str
    name: str
    provider: str
    provider_name: str
    gender: str
    tone: str
    family: str | None
    accent: str | None = None
    language: str | None = None
    detail: str
    description: str = ""

    @property
    def clonable(self) -> bool:
        """Whether it can be cloned on Qwen (``server.clone_of``)."""
        return server.clone_of(self.id) is not None


class FilterOption(Frozen):
    """One option of a filter's checklist (an accent indented under its
    language)."""

    name: str
    value: str
    label: str
    checked: bool
    indent: bool = False


class Finding(Frozen):
    """The search as drawn: its text, what each filter holds, each filter's
    options, the voices it keeps (the first ``LIMIT``, the chosen one left
    out: it is pinned above them) and how many matched."""

    q: str
    filters: dict[str, list[str]]
    options: dict[str, list[FilterOption]]
    cards: list[VoiceChoice]
    matched: int
    limit: int = LIMIT


def _asked(query: Any) -> dict[str, list[str]] | None:
    """What each filter holds in ``query`` (a request's query, or a plain
    mapping); None when none was sent."""
    if not query or SENT not in query:
        return None

    def values(name: str) -> list[str]:
        if hasattr(query, "getlist"):
            return [v for v in query.getlist(name) if v]
        found = query.get(name) or []
        return [found] if isinstance(found, str) else list(found)

    return {name: values(name) for name in FILTERS}


# What the search opens on: the chosen voice's own of these.
OPENED_ON = ("provider", "accent_of")


def _picked(query: Any, chosen: VoiceChoice | None) -> dict[str, list[str]]:
    """The filters: the query's, else (opened) the chosen voice's provider
    and accent."""
    asked = _asked(query)
    if asked is not None:
        return asked
    own = {name: getattr(chosen, FILTERS[name], None) for name in OPENED_ON}
    return {name: [own[name]] if own.get(name) else [] for name in FILTERS}


def _fits(
    v: VoiceChoice, filters: dict[str, list[str]], q: str, skip: str = ""
) -> bool:
    """Whether ``v`` is kept by every filter but ``skip``, and by ``q``."""
    for name in ("provider", "gender", "family"):
        if name != skip and filters[name] and getattr(v, name) not in filters[name]:
            return False
    accents, languages = filters["accent_of"], filters["language"]
    if skip != "accent" and (accents or languages):
        if v.accent not in accents and v.language not in languages:
            return False
    text = f"{v.name} {v.detail} {v.description}".lower()
    return not q or q.lower() in text


def _option(
    name: str, value: str, label: str, filters: dict[str, list[str]], **more: Any
) -> FilterOption:
    return FilterOption(
        name=name, value=value, label=label, checked=value in filters[name], **more
    )


def _accents(
    voices: list[VoiceChoice], filters: dict[str, list[str]]
) -> list[FilterOption]:
    """The accents of the voices the provider filter keeps, each language
    first (English leads) and its accents indented under it."""
    spoken: dict[str, set[str]] = {}
    for v in voices:
        if v.accent and v.language and _fits(v, filters, "", skip="accent"):
            spoken.setdefault(v.language, set()).add(v.accent)
    options: list[FilterOption] = []
    for language in sorted(spoken, key=lambda lang: (lang != "English", lang)):
        options.append(_option("language", language, language, filters))
        options += [
            _option("accent_of", accent, accent, filters, indent=True)
            for accent in sorted(spoken[language])
        ]
    return options


def find(voices: list[VoiceChoice], chosen: VoiceChoice | None, query: Any) -> Finding:
    """The search ``query`` asks for (opened: the chosen voice's filters)."""
    filters = _picked(query, chosen)
    q = str((query or {}).get("q") or "").strip()
    providers = {v.provider: v.provider_name for v in voices}
    genders = sorted({v.gender for v in voices})
    options = {
        "provider": [_option("provider", p, n, filters) for p, n in providers.items()],
        "gender": [_option("gender", g, g.title(), filters) for g in genders],
        "family": [
            _option("family", key, label, filters)
            for key, (label, _) in TONE_FAMILIES.items()
        ],
        "accent": _accents(voices, filters),
    }
    # An accent or language the other filters leave no voice of is not
    # offered, so it cannot be seen to clear: it is let go, not kept
    # narrowing the list to nothing.
    offered = {o.value for o in options["accent"]}
    for name in ("accent_of", "language"):
        filters[name] = [value for value in filters[name] if value in offered]
    mine = chosen.id if chosen else None
    kept = [v for v in voices if v.id != mine and _fits(v, filters, q)]
    return Finding(
        q=q, filters=filters, options=options, cards=kept[:LIMIT], matched=len(kept)
    )


class Blend(Frozen):
    """The voice step's blend rows for a voice its server mixes: the voice
    they are drawn for, and each part with its weight as the server spells
    it. Parts are added from the list (``addable``)."""

    of: str
    parts: list[tuple[str, str]]

    @property
    def room(self) -> bool:
        """Whether another part fits (up to ``BLEND_SLOTS``)."""
        return len(self.parts) < server.BLEND_SLOTS

    def addable(self, voice_id: str) -> bool:
        """Whether ``voice_id`` can join: it fits, its server is the blend's,
        and it is not a part already."""
        on = server.blender(self.of)
        return (
            self.room
            and server.blender(voice_id) is on
            and server.served_as(voice_id) not in dict(self.parts)
        )


def blend_for(voice_id: str) -> Blend | None:
    """The blend rows for ``voice_id``; None where its server mixes none."""
    if server.blender(voice_id) is None:
        return None
    mix = server.parts(server.served_as(voice_id))
    return Blend(of=voice_id, parts=[(v, server.weight(w)) for v, w in mix])


def mixed(form: Any) -> str | None:
    """The voice a form's blend rows make, where they were drawn for the
    voice it holds (``blend_of``): a voice just picked is that voice. A
    part dropped (``blend_drop``) leaves; a voice added (``blend_add``)
    joins, by 1."""
    voice = str(form.get("voice") or "")
    spoken = server.blender(voice)
    if spoken is None or voice != form.get("blend_of"):
        return None
    drop = str(form.get("blend_drop") or "")
    mix = []
    for slot in range(server.BLEND_SLOTS):
        if (name := str(form.get(f"mix{slot}") or "")) and str(slot) != drop:
            # Read as the server's own spelling is: a bad weight is 1.
            mix += server.parts(f"{name}({form.get(f'weight{slot}') or 1})")
    added = str(form.get("blend_add") or "")
    if server.blender(added) is spoken:
        mix += server.parts(server.served_as(added))
    mix = mix[: server.BLEND_SLOTS]
    return spoken.prefix + server.blended(mix) if mix else None


def voice_from(form: Any) -> str:
    """The voice a form picks: its blend rows' mix (``mixed``), else the
    voice it holds; cloned on Qwen where its Clone was pressed."""
    voice = mixed(form) or str(form.get("voice") or "")
    return (form.get("clone") and server.clone_of(voice)) or voice
