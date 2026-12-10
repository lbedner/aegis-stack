"""GPT-Live as a call runs it: Pydantic AI's model, and the one session
option of OpenAI's it has no setting for."""

import functools
from typing import Any

from app.services.ai.domains.voice.live_engines import is_gpt_live, split_model

# How long GPT-Live's voice waits on its backend before it is asked for a
# word of its own ("Sure, I'll pull it up"): OpenAI's
# ``acknowledgement_delay_ms``, 0 unless set. Asked at once, it opened a
# call with a greeting of its own ahead of the backend's ("Hi again - what
# Hi, good to have you back", 2026-11-29). A quick answer comes alone; a
# long look still gets its word. The most OpenAI takes: a session asking
# for more than 800 is refused, and the call never connects.
ACKNOWLEDGE_AFTER_MS = 800


@functools.cache
def _patient_live() -> type:
    """``PatientLive``, built on first use: Pydantic AI's GPT-Live model
    imports openai, which a process that never places a GPT-Live call
    must not pay for (#1208)."""
    from pydantic_ai.realtime.openai_live import OpenAILiveModel

    class PatientLive(OpenAILiveModel):
        """GPT-Live, slow to fill a wait (``ACKNOWLEDGE_AFTER_MS``).

        ``_session_config`` is Pydantic AI's own (2.66 to 2.77 have no setting
        for the delay): when it has one, set it in ``session_settings`` and
        delete this class."""

        def _session_config(self, **kwargs: Any) -> dict[str, Any]:
            config = super()._session_config(**kwargs)
            config["delegation"]["acknowledgement_delay_ms"] = ACKNOWLEDGE_AFTER_MS
            return config

    return PatientLive


def for_call(model: str) -> Any:
    """What a call hands Pydantic AI for ``model`` (its model string):
    GPT-Live as ``PatientLive``, any other model by that string."""
    if not is_gpt_live(model):
        return model
    provider, name = split_model(model)
    return _patient_live()(name, provider=provider)
