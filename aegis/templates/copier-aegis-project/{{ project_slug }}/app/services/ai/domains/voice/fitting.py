"""What fits the chosen voice in the profile editor (``design``): the
models that say it, each with its facts as one line, why a model that
takes none of her delivery leaves it off (and which would take it), and
the steps the editor walks (``fit_steps``).
"""

from typing import Any

from app.core import speech_server
from app.core.cache import get_cache
from app.core.config import settings as app_settings
from app.core.formatting import format_bytes
from app.services.ai.domains.voice import call_setup
from app.services.ai.domains.voice.catalog import (
    get_tts_models,
    get_tts_providers,
    speed_span,
)
from app.services.ai.domains.voice.delivery import IGNORES, TAKES
from app.services.ai.domains.voice.models import TTSProvider, VoiceInfo, server_url
from app.services.ai.domains.voice.overview import Frozen, detail
from app.services.ai.domains.voice.tts.server import SPOKEN

STEPS = {"voice": "Voice", "model": "Model", "delivery": "Delivery", "review": "Review"}


class ModelChoice(Frozen):
    """A model that says the chosen voice, whether it follows delivery
    instructions (the style and fine-tuning do nothing without), and its
    facts as one line: delivery, speed, a minute's cost, and on a server
    that says so, its size on disk or that it downloads first."""

    id: str
    name: str
    instructions: bool
    facts: str


async def models(spoken: VoiceInfo | None) -> list[ModelChoice]:
    """The models that say ``spoken``, each with its facts; a minute's cost
    read once a model, and its server asked once what it holds on disk."""
    if spoken is None:
        return []
    fitting = [m for m in get_tts_models() if m.id in spoken.model_ids]
    here = call_setup.runs_here(get_tts_providers(), spoken.provider_id)
    costs = await call_setup.minutes({m.id: here for m in fitting})
    held = await _held(spoken.provider_id)

    def disk(model_id: str) -> str | None:
        if held is None:
            return None
        size = held.get(model_id)
        return f"{format_bytes(size)}, downloaded" if size else "downloads on first use"

    return [
        ModelChoice(
            id=m.id,
            name=m.name,
            instructions=bool(m.steers),
            facts=detail(
                TAKES if m.steers else IGNORES,
                speed_span(m.id),
                costs[m.id],
                disk(m.id),
            ),
        )
        for m in fitting
    ]


# Kept a minute: what a server holds on disk changes as a model downloads,
# and a server that cannot say is not asked again on every redraw.
HELD_KEY, HELD_SECONDS = "voice:held:", 60


async def _held(provider: str) -> dict[str, int] | None:
    """What ``provider``'s server holds on disk (``speech_server.cached``),
    where it says (``Server.cached_at``); None where it cannot."""
    url = server_url(provider, app_settings)
    on = SPOKEN.get(TTSProvider(provider))
    if not (on and on.cached_at and url):
        return None
    return await get_cache().read_through(
        f"{HELD_KEY}{url}",
        lambda: speech_server.cached(url, on.cached_at),
        HELD_SECONDS,
        keep_none=True,
    )


def fit_steps(models: list[ModelChoice]) -> dict[str, Any]:
    """The editor's steps for a voice ``models`` say (``DesignView``): the
    Model step only where there is a choice, one asked for where there is
    none landing on Delivery; each step's neighbours; and the one model it
    is spoken on where there is no choice ("" where there is, or none)."""
    steps = {k: v for k, v in STEPS.items() if k != "model" or len(models) > 1}
    keys = list(steps)
    return {
        "steps": steps,
        "lands": {k: k if k in steps else "delivery" for k in STEPS},
        "around": {
            k: (keys[i - 1] if i else None, keys[i + 1] if i + 1 < len(keys) else None)
            for i, k in enumerate(keys)
        },
        "spoken_on": detail(f"Spoken on {models[0].name}", models[0].facts)
        if len(models) == 1
        else "",
    }


def ignores(model: str, models: list[ModelChoice]) -> str:
    """Why the delivery is not taken on ``model``, and which of ``models``
    (those that say the voice) would take it; "" where it is taken."""
    on = next((m for m in models if m.id == model), None)
    if on is None or on.instructions:
        return ""
    follow = [m.name for m in models if m.instructions]
    if follow:
        return f"{on.name} {IGNORES}: pick {' or '.join(follow)} to use these"
    return f"{on.name} {IGNORES}, and no model that says this voice follows it"
