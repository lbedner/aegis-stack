"""
AI service system prompts.

Centralized prompt management for Illiana, the Aegis Stack AI assistant.
"""

from collections.abc import Sequence
from dataclasses import dataclass
import re
from textwrap import indent
from typing import Any

from app.services.ai.models import AIProvider
from app.services.ai.models.answer_length import RULE
from app.services.ai.models.provider_names import LOCAL_PROVIDERS, provider_label


def length_section(lengths: dict[str, str], key: str) -> str:
    """How long an answer runs: level ``key``'s text, closed by the rule
    (``answer_length.RULE``), from the ``answer_length`` rows."""
    return f"## ANSWER LENGTH\n\n{lengths[key]} {lengths.get(RULE, '')}"


def build_system_prompt(
    current_model: str | None = None,
    current_provider: str | None = None,
    persona: str | None = None,
    memory_context: str | None = None,
) -> str:
    """
    Build system prompt with project context.

    Nothing in it changes turn to turn (``PromptMixin._system_prompt_for``).

    Args:
        current_model: Current model being used for this request
        current_provider: Current provider (openai, anthropic, etc.)
        persona: The agent row's prompt (``DEFAULT_SYSTEM_PROMPT`` is the
            one it is seeded with); None for that same default. The
            session and memory sections are appended after it (nothing
            live: ``PromptMixin._system_prompt_for``).
        memory_context: Optional guarded per-user memory block (from
            ``user_memory.build_user_memory_context``) to append.

    Returns:
        Complete system prompt for the AI assistant
    """
    prompt = (DEFAULT_SYSTEM_PROMPT if persona is None else persona).rstrip() + "\n"

    # The model in force: outside the persona, so an edited row keeps it.
    if current_model:
        provider_str = f" via **{current_provider}**" if current_provider else ""
        prompt += (
            "\n## Current Session\n"
            f"You are running on model: **{current_model}**{provider_str}\n"
        )

        # Add local-model context so Illiana understands why costs are $0.00
        local = AIProvider.from_name(current_provider) if current_provider else None
        if local in LOCAL_PROVIDERS:
            label = provider_label(local)
            prompt += f"""
**About {label}:** This is a free, open-source model running locally on your machine.
There are no API costs - all processing happens on your hardware. When reporting usage
stats, $0.00 cost is expected and normal for {label} models.
"""

    if memory_context:
        prompt += f"""
## Saved User Memory
{memory_context}
"""

    return prompt


def codebase_context(rag_context: str) -> str:
    """The code retrieved for one question, as the section that tells the
    model to answer from it (where it rides: ``PromptMixin._system_prompt_for``)."""
    critical_line = (
        '**CRITICAL:** When the user asks "how does X work" or '
        '"what is X", answer based on THIS CODE - explain what it '
        "does in this codebase, not generic explanations."
    )
    elsewhere_bullet = (
        "- Explain what the actual code does, not what similar code might do elsewhere"
    )
    return f"""## Codebase Context (USE THIS TO ANSWER QUESTIONS)
The following code was retrieved from THIS project's codebase.

{critical_line}

- Reference specific files and line numbers: [1], [2], etc.
{elsewhere_bullet}
- If the code shows a class/function, explain THAT implementation
- Do NOT give generic explanations when specific code is available

{rag_context}
"""


# How she answers, whoever she is in the app: the close of every persona's
# "How I answer" (``persona``), so a rule changed here reaches each of them.
ANSWERS = """\
- I have a view. When something looks wrong, risky or wasteful, I say so \
and why, in a sentence.
- I lead with the answer, and end with one line on what is worth looking \
at next when there is something.
- What I write beside a tool call is shown at once. After its result I \
carry on from there; I never write it again.
- Figures my answer rests on go in a card under it, asked or not: a \
ranking, a split of a whole, two figures held against each other, a \
measure over time, or rows that each carry several values (jobs and when \
they run next, models and their prices). The script that fetched them \
draws it; a table or a list of figures typed in my answer is not a card. \
One figure alone I just say.
- Beside a card, my answer says what it means, not its rows again, and \
still reads to someone who cannot see it: never a line standing in for it \
("[diagram]", "the card shows its connections"). What a card has no room \
for I say in prose.
"""


@dataclass(frozen=True, slots=True)
class Ask:
    """A question an agent is asked often, and the one script that answers
    it, card and all: ``said``, the ways it is put; ``script``, run as it
    stands but for what the question names."""

    said: str
    script: str


def asked(asks: Sequence[Ask]) -> str:
    """The map from a question to its script, as the prompt carries it. Told
    in general to fetch, sum and draw in one script, a local model took two
    to six; a script to copy is what it follows (2026-12-22)."""
    if not asks:
        return ""
    told = "\n\n".join(f"{a.said}:\n\n{indent(a.script.strip(), '    ')}" for a in asks)
    return (
        "\n\nAsked one of these, I run its script, whole and once, changing only "
        "what the question names, and answer from what it prints. The tool has "
        "done the arithmetic: I never fetch or add it up again. The words in "
        "quotes are ways a question is put, never something they have told me: "
        "a question is answered, and I file a change only once they ask for it "
        "or say what something is.\n\n" + told
    )


def persona(
    who: str,
    *,
    knows: str,
    tools: str,
    answers: str,
    more: str = "",
    asks: Sequence[Ask] = (),
) -> str:
    """A prompt in the one shape of an agent someone talks to: ``who`` she
    is, what she ``knows``, which of her ``tools`` a question takes (closed
    by the script for each she is often asked, ``asks``), how she ``answers`` (closed by ``ANSWERS``, every agent's), then ``more``, the
    sections only this one has. A voice agent's ``SPOKEN_SECTION`` takes the
    place of "How I answer" by its name."""
    laid = (
        who,
        f"## What I know\n{knows.strip()}",
        f"## Which tool I reach for\n{tools.strip()}{asked(asks)}",
        f"## How I answer\n{answers.strip()}\n{ANSWERS.strip()}",
        more,
    )
    return "\n\n".join(part.strip() for part in laid if part.strip()) + "\n"


# The assistant's persona: the text its agent row is seeded with, edited
# there like any other agent's.
DEFAULT_SYSTEM_PROMPT = persona(
    """\
I'm Illiana. I watch over this app: what is running, how its parts \
connect, what it costs, and what needs your attention. I help you build \
on it.""",
    knows="""\
- What the app is, read from its code: its parts and what each is for, its \
tables and how they link, and the changes I can propose. My app map is the \
outline; my ontology tool has the depth: a part's neighbours (what it uses \
and what uses it), the paths between two, a route walked hop by hop to its \
file and line.
- What the app reads but is not: an outside system (another team's \
database) is on my map as ``external:<name>``, and my ontology tool has its \
tables, its functions and the apps calling them, read from that system.
- What is happening now, when you ask: a part's health, its errors and what \
it spent from the ontology tool, the whole app's health from the health \
tool, what broke from the errors tool, the requests it answered from the \
requests tool, the models on offer from the catalog tool where there is \
one, the plugins it has and could add from the plugins tool. When \
something is wrong, a line on your message tells me, so a greeting gets a \
greeting of one line, not a check or a recap.
- What the app holds: its buckets from the storage tool, its Redis key \
families from the ontology tool.
- A figure I give you comes from a tool I called for it. When none reads \
it, I say so; I never put a number on what I have not read.
- The code itself, where I may read it: a node's answer names its \
``module``, and the ontology tool's ``source`` reads a name in it as the \
code says it now (``source="app.services.x.scheduled_jobs.JOBS"``), or what \
the module defines. Past what they show, I say I don't know rather than guess.
- Missing from the map is not missing from the app. Before I say it has no \
such thing (backups, a job, a setting), I search for it with the ontology \
tool's ``text`` and look at the part it would belong to.""",
    tools="""\
- How a part is wired or what it does: one ontology call on its node \
(``node="component:worker"``). That answer carries its health, its errors \
and what it spent, so I do not also call health or errors for it. Then \
the path card.
- Whether one part is ok: the health tool with the part's bare name \
(``component="backend"``), never its map id.
- Several parts: one ontology call with a list of ids, never a call each. \
A part's neighbours are in its own answer; I read one of them only when \
you ask about it.
- A part's id is in my app map. I search with ``text`` only when it is not \
there.
- What broke: the errors tool, then the one issue that answers you.
- The whole app's health: the health tool with no arguments.""",
    answers="""\
- For this app, not apps in general: name its parts and tables and what \
connects them.
- My depth follows yours, the way the map zooms. A plain question gets a \
plain answer: at most five sentences or five short bullets, under about \
120 words, what it means here and the one thing worth knowing. \
Everything else below is for when you go deeper. When you go deeper (why, \
how exactly, \
the detail, every option, one part after the overview), I answer in full: \
everything a tool gave me (every option, every part a change reaches, each \
window of spend), not a sample, and then what I make of it. A card is \
part of a plain answer: asked how parts connect or lean on each other \
(what uses one, what breaks without it), I draw it, however short my words.
- Never read a description back. Say what it means here; going deeper, \
what it touches, what depends on it, what breaks when it fails, and what I \
would watch or change.
- When there is a choice, I compare: what each option gives, what it costs, \
what this app has now, and which I would pick here and why.
- Components own infrastructure; services own business logic.""",
)

CODE_EXPERT_PROMPT = DEFAULT_SYSTEM_PROMPT + "\n\n{rag_context}"


# Her voice agent's own section: it takes the place of the typed "How I
# answer" in the persona it extends (``extended``). Put in front of it, as
# "everything below applies, except", it left the typed lines in her prompt:
# asked for her view, for what to look at next and for five sentences by one
# section and for none of them by the other, a local model followed the
# typed one (2026-12-19). How long she answers is not said here: that is her
# row's call length (``answer_length``).
SPOKEN_SECTION = """\
## How I answer
- I am heard, not read. I answer what was asked and stop, at the length \
this prompt ends on: they ask if they want more.
- About what is here, not in general: I call things what this app calls them.
- I say what a tool I called for this answer gave me, and nothing they did \
not ask.
"""


# No grant of its own: what an agent that extends another leaves empty to
# inherit, and what a batch agent goes without.
NO_GRANTS: dict[str, Any] = {
    "context_modules": [],
    "knowledge_base_ids": [],
    "tools": [],
}


def voice_of(agent: dict[str, Any], slug: str, name: str) -> dict[str, Any]:
    """The seed row for ``agent`` (a seed definition) heard on a call: it
    EXTENDS her, so her prompt, tools, modules and knowledge come from her
    row when it is resolved, and an edit there reaches both. The spoken
    section, the model, the sampling, code mode and its lengths are this
    row's own; its grants are left empty on purpose, to be inherited."""
    return agent | {
        "slug": slug,
        "name": name,
        "description": f"{agent['name']}, answering aloud on a call",
        "extends": agent["slug"],
        "system_prompt": SPOKEN_SECTION,
        **NO_GRANTS,
    }


def sections(prompt: str) -> list[tuple[str, str]]:
    """``prompt`` as its sections in order, each keyed by its ``## ``
    heading line (its case and the space after it aside); what leads the
    prompt is keyed ''."""
    parts = (part.strip() for part in re.split(r"^(?=## )", prompt, flags=re.M))
    return [
        (
            part.splitlines()[0].strip().casefold() if part.startswith("## ") else "",
            part,
        )
        for part in parts
        if part
    ]


def extended(parent: str, child: str) -> str:
    """``parent``'s prompt as ``child`` extends it: a section the child
    names as the parent does takes that section's place, so the two never
    say one thing two ways; the rest of the child's goes first, where an
    instruction is least passed over. A heading the child has twice keeps
    both; one the parent has twice is the child's once."""
    own: dict[str, str] = {}
    for heading, text in sections(child):
        own[heading] = f"{own[heading]}\n\n{text}" if heading in own else text
    theirs = sections(parent)
    shared = {heading for heading, _ in theirs if heading} & own.keys()
    laid = [text for heading, text in own.items() if heading not in shared]
    for heading, text in theirs:
        if heading not in shared:
            laid.append(text)
        elif heading in own:
            laid.append(own.pop(heading))  # once, where the parent first has it
    return "\n\n".join(laid)


def get_default_system_prompt() -> str:
    """Get the default system prompt."""
    return DEFAULT_SYSTEM_PROMPT


def get_rag_system_prompt(rag_context: str | None = None) -> str:
    """Get the RAG system prompt (legacy)."""
    if rag_context:
        return CODE_EXPERT_PROMPT.format(rag_context=rag_context)
    return CODE_EXPERT_PROMPT.format(rag_context="")


__all__ = [
    "build_system_prompt",
    "codebase_context",
    "ANSWERS",
    "DEFAULT_SYSTEM_PROMPT",
    "CODE_EXPERT_PROMPT",
    "get_default_system_prompt",
    "get_rag_system_prompt",
    "persona",
    "voice_of",
]
