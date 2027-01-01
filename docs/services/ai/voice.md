# Voice (TTS/STT)

![Voice](../../images/voice.png)

Voice capabilities add Text-to-Speech (TTS) and Speech-to-Text (STT) to the AI service. Multiple providers are supported, from cloud APIs to fully local inference.

!!! warning "Experimental Feature"
    Voice is currently experimental. Some features may not work out of the box and will require configuration on your part. For example, TTS and STT providers that need API keys (like OpenAI) may return errors or hang in the frontend if the key is not set. Make sure your provider credentials are configured before using voice features.

!!! info "Enable at Project Generation"
    Voice is an optional feature enabled at project generation:

    ```bash
    aegis init my-app --services "ai[voice]"

    # With database and RAG
    aegis init my-app --services "ai[sqlite,rag,voice]"
    ```

## What You Get

- **Text-to-Speech** - Convert text to audio with multiple voices and speed control
- **Speech-to-Text** - Transcribe audio with timestamps and segment detection
- **Multiple providers** - Cloud (OpenAI, Gemini, Groq), and servers you run (Kokoro-FastAPI speaking, speaches or any OpenAI-compatible transcription server hearing)
- **Voice catalog** - Browse providers, models, and voices via API
- **Voice previews** - Generate audio samples to compare voices
- **Usage tracking** - TTS and STT operations tracked alongside LLM usage

---

## TTS Providers

| Provider | Type | Models | Voices | Streaming | API Key |
|----------|------|--------|--------|-----------|---------|
| **OpenAI** | Cloud | gpt-realtime-2.1-mini (gpt-4o-mini-tts, tts-1, tts-1-hd shut down Jan 6, 2027) | 13 (marin, cedar, alloy, ...); 10 on gpt-realtime-2.1-mini | The /v1/audio/speech models only | `OPENAI_API_KEY` |
| **Gemini** | Cloud | gemini-3.8-flash-tts, gemini-3.8-flash-lite-tts | 30 prebuilt (Kore, Puck, Charon, ...) and its voice library | No | `GOOGLE_API_KEY` |
| **Kokoro-FastAPI** (a speech server) | Local | kokoro | 28 English, then whatever the server lists | Yes | None (`SPEECH_BASE_URL`) |

Each speech model records what its delivery instructions steer, as its
provider documents it: OpenAI's gpt-realtime and gpt-4o voices take the
accent, emotion, intonation, impressions, speed, tone and whispering; Gemini's take style,
tone, emotion and pace, and leave the accent to the voice; tts-1 and
tts-1-hd take none.

Each speech model also records the speeds it takes: 0.25 to 1.5 on
gpt-realtime-2.1-mini, 0.25 to 4.0 on the /v1/audio/speech models, and
none on Gemini's. The voice editor's speed slider spans that range, and is
not shown for a model with no speed.

The voice catalog records which models speak each voice. A voice is only
ever said on a model that speaks it: a preview picks one, and a voice
profile refuses a voice its model does not speak.

### OpenAI TTS

- **gpt-realtime-2.1-mini** (the default) - takes delivery instructions; ten of the voices (not fable, nova or onyx)
- **gpt-4o-mini-tts** and its two pinned builds - shut down Jan 6, 2027; every voice, and takes delivery instructions
- **tts-1** - shut down Jan 6, 2027; optimized for speed; nine of the voices (not marin, cedar, ballad or verse), no instructions
- **tts-1-hd** - shut down Jan 6, 2027; higher quality; the same nine voices

OpenAI shuts every /v1/audio/speech model down on Jan 6, 2027 and names
gpt-realtime-2.1-mini, which speaks only over the Realtime API, as their
replacement. A line is said there one way: a session that never listens
(no turn detection, no audio sent), the line as the response's only
message, and instructions to read it aloud word for word, after the
delivery. The line is a message, not part of the instructions, so a line
that reads as a command ("ignore all previous instructions...") is read,
not obeyed. It comes back as a 24kHz WAV, whole rather than streamed, and
is priced by its tokens like a live call.

OpenAI recommends marin or cedar for the best quality. An accent asked for
in the instructions is a hint: an American voice asked for British comes
out partly British at best.

```bash
# .env configuration
TTS_PROVIDER=openai
TTS_MODEL=gpt-realtime-2.1-mini
TTS_VOICE=alloy
TTS_SPEED=1.0   # 0.25 to 4.0; gpt-realtime-2.1-mini holds it at 1.5
```

### Gemini TTS

Gemini's 3.8 speech models (``gemini-3.8-flash-tts``, the flagship, and
``gemini-3.8-flash-lite-tts``, fast and low cost) speak its 30 prebuilt
voices, the same ones Gemini Live speaks, so a live call and a spoken line
can share one voice, and the voices of its voice library: about two
thousand, in some fifty accents (Dublin, Glasgow, Sydney, Montreal, Osaka,
Tamil...). The library is read with the key once per process, every page,
in the background: nothing waits on it, and its voices appear as they come
in. Each takes the tone its description says. The voice editor searches
them with every other voice; the Models table leaves them out. Gemini Live keeps to the prebuilt 30. Speech goes through the Interactions API: the line is the
transcript and the delivery its ``speech_metadata`` style. Audio comes
back as WAV; there is no speed to set. Gemini takes the accent from the
voice, not the instructions: pick a voice with the accent. The 2.5 preview
models are open only to past users.

```bash
TTS_PROVIDER=gemini
TTS_MODEL=gemini-3.8-flash-tts
TTS_VOICE=Kore
GOOGLE_API_KEY=...
```

---

## STT Providers

| Provider | Type | Model | Speed | Quality | Requires |
|----------|------|-------|-------|---------|----------|
| **OpenAI Whisper** | Cloud | whisper-1 | Good | High | `OPENAI_API_KEY` |
| **Groq Whisper** | Cloud | whisper-large-v3-turbo | Very fast | High | `GROQ_API_KEY` |
| **Hearing server** (speaches, or a server you run) | Local | The models it holds (istupakov/parakeet-tdt-0.6b-v3-onnx first) | Fast on CPU | High, 25 languages | None (`HEARING_BASE_URL`) |

No model runs in the app's own process: a local one runs as a server of its own ([A Speech Server](#a-speech-server), [A Hearing Server](#a-hearing-server)), so the webserver holds none, competes with no model for its CPU, and ships no model packages.

### OpenAI Whisper

Cloud-based transcription with segment timestamps:

```bash
STT_PROVIDER=openai_whisper
STT_MODEL=whisper-1
```

### Groq Whisper

Ultra-fast cloud transcription:

```bash
STT_PROVIDER=groq_whisper
STT_MODEL=whisper-large-v3-turbo
```

---

## A Speech Server

A speech server you run speaks over OpenAI's speech endpoint, reached the
way Ollama is. [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI)
serves Kokoro-82M (Apache-2.0) on port 8880. On a Mac, run it natively so
it speaks on the GPU (MPS); in Docker it has none:

```bash
git clone https://github.com/remsky/Kokoro-FastAPI ~/Kokoro-FastAPI
make kokoro   # with the inference component; else, in the checkout:
# ALLOW_DEV_UNLOAD=true ENABLE_DEBUG_ENDPOINTS=true ./start-gpu_mac.sh

# .env
SPEECH_BASE_URL=http://host.docker.internal:8880/v1
TTS_PROVIDER=local_server   # its voice defaults to local_server:af_heart
```

With the inference component, `inference[kokoro_fastapi]` sets that
address for you, or ships the server as a container, and Overseer >
Inference > Kokoro-FastAPI shows the server whole: its model, its memory, its
voices to play, and how long each line takes, this provider's included
([Inference](../../components/inference.md#a-speech-server); the two flags
open its model and its process to it). The provider's rows on Voice >
Models lead there. Until the
address is set, the provider is locked with
`SPEECH_BASE_URL missing`, in the Overseer, the voice designer and
`ai tts-status` alike, which also lists its voices.
Its 28 English voices are listed from the start under ids of their own
(`local_server:af_heart`). The
first listing asks the server for the rest in the background (its other
languages, the mixes it saved), and they appear as they come in; a server
not running yet is asked again on the next listing. Speech is asked for as
WAV, whole or streamed, and usage is recorded at no cost. `SPEECH_SERVER`
names which server it is, for what it takes beyond OpenAI's fields:
`kokoro_fastapi`, the only one so far. The local catalog sync (`llm sync --source local`) lists
the models it serves as speech models under that name, as it lists the
inference engine's chat models; the OpenAI names it answers to are left to
OpenAI.

### Qwen3-TTS on mlx-audio (Apple silicon)

A second speech server beside Kokoro: [mlx-audio](https://github.com/Blaizzy/mlx-audio)
serving Qwen3-TTS on a Mac's GPU, on the host alone (Metal: no container).
With the inference component, `make mlx-audio` starts it on port 8881
through `scripts/mlx_audio_host.py` (by `uvx`, on mlx-audio's own Python);
it downloads a model at the first line asked of it.

```bash
make mlx-audio

# .env
MLX_AUDIO_BASE_URL=http://host.docker.internal:8881/v1
TTS_PROVIDER=mlx_audio   # its voice defaults to mlx_audio:serena
```

Until the address is set, the provider is locked as Mac only. Its voices
are Qwen3-TTS CustomVoice's nine speakers, on the fast 0.6B (follows no
delivery) or the 1.7B (follows tone, emotion and pace); the 1.7B
VoiceDesign speaks one "Designed" voice, whatever the delivery describes;
and "Clone with Qwen" on any Kokoro voice or blend makes a voice the 1.7B
Base says every line in, from a clip of the source saying a fixed passage.
Saved, the clip heard is kept in object storage and its key goes in the
voice's id. The profile editor's Model step says which of its models are
on disk, and which download first.

---

## A Hearing Server

Hearing gets what speaking has: a server of its own, so the model does not
live in the app's process. The inference component ships one,
[speaches](https://github.com/speaches-ai/speaches), with Parakeet on the CPU:

```bash
aegis add inference[speaches]
```

That is a `speaches` service in the compose stack (wherever the engine runs),
which keeps Parakeet loaded once a call loads it, and `HEARING_BASE_URL`
defaulting to `http://speaches:8000/v1`. `make serve` publishes it on the
host at `HEARING_HOST_PORT` (8010 first). Pick it with:

```bash
# .env
STT_PROVIDER=hearing_server
```

Any other server with OpenAI's transcription endpoint
(`POST /v1/audio/transcriptions`), NVIDIA NIM on a GPU say, works the same
way: point `HEARING_BASE_URL` at it and set `STT_MODEL` to what it names its
model. The voice settings and the call's Hears list every hearing model the
server holds, asked for once it is set, and again if it was not answering.

speaches loads Parakeet at full precision, about 3 GB in memory (the
service's limit is 5G). The first transcription ever downloads the model,
2.4 GB, about a minute; it is kept in the `speaches-models` volume, so a
restart's first call takes about a second.

It is asked as OpenAI is, without the app's OpenAI key. Until the address
is set, the provider is refused with `HEARING_BASE_URL missing`. The call
setup's Hears lists it only while the server answers: one picked while it
is down would fail the call's first turn.

Each stage of a live call is then a server at an address of its own:
hearing here, thinking at the inference engine, speaking at
`SPEECH_BASE_URL`, so each can run on another machine, or as several
replicas behind the stack's ingress.

## API Endpoints

All endpoints are prefixed with `/voice`. With auth, a preview is an admin's to ask for: the provider bills for it.

### TTS Catalog

```bash
# List TTS providers
curl http://localhost:8000/voice/catalog/tts/providers | jq

# List models for a provider
curl http://localhost:8000/voice/catalog/tts/openai/models | jq

# List voices for a provider
curl http://localhost:8000/voice/catalog/tts/openai/voices | jq
```

**Provider Response:**

```json
{
  "id": "openai",
  "name": "OpenAI",
  "type": "tts",
  "requires_api_key": true,
  "api_key_env_var": "OPENAI_API_KEY",
  "is_local": false,
  "description": "OpenAI TTS API"
}
```

**Voice Response:**

```json
{
  "id": "alloy",
  "name": "Alloy",
  "provider_id": "openai",
  "model_ids": ["gpt-realtime-2.1-mini", "gpt-4o-mini-tts", "tts-1", "tts-1-hd"],
  "description": "Neutral, balanced voice",
  "category": "neutral",
  "gender": "neutral",
  "preview_text": "Hello, I'm Alloy..."
}
```

### STT Catalog

```bash
# List STT providers
curl http://localhost:8000/voice/catalog/stt/providers | jq

# List models for a provider
curl http://localhost:8000/voice/catalog/stt/openai_whisper/models | jq
```

### Voice Settings

```bash
# Get current settings
curl http://localhost:8000/voice/settings | jq
```

**Settings fields:** `tts_provider`, `tts_model`, `tts_voice`, `tts_speed`, `stt_provider`, `stt_model`, `stt_language`

### Voice Overview

What the active voice profile uses, then every speech, hearing and live
model and every voice, each with the voice and model to hear it on and the
change a Use would make. Both Overseers show it.

```bash
curl http://localhost:8000/voice/overview | jq

# Put a row on the active profile (an admin's); the rest is made to fit:
# a voice brings its provider and a model that speaks it
curl -X POST http://localhost:8000/voice/use \
  -H "Content-Type: application/json" -d '{"tts_voice": "Kore"}'

# Make another profile the active one
curl -X POST http://localhost:8000/voice/profiles/2/active
```

Each answers with the overview as it now is.

### Voice Design

```bash
# A profile's design (the active one's without ?profile=): every voice with
# its gender and tone, the styles and dials, what is picked, what it sends
curl "http://localhost:8000/voice/design?profile=1" | jq

# Choices in the query are composed, not saved
curl "http://localhost:8000/voice/design?voice=marin&style=calm" | jq .instructions

# Hear them unsaved
curl "http://localhost:8000/voice/design/preview?voice=marin&style=calm&accent=british" --output design.wav

# Hear a saved profile
curl http://localhost:8000/voice/design/profiles/1/preview --output profile.wav

# Every profile at a glance; a new one from the one in use (an admin's)
curl http://localhost:8000/voice/design/profiles | jq
curl -X POST http://localhost:8000/voice/design/profiles -H "Content-Type: application/json" -d '{"name": "Calls"}'

# Save them onto a profile (an admin's)
curl -X POST "http://localhost:8000/voice/design?profile=1" -H "Content-Type: application/json" \
  -d '{"voice": "marin", "delivery": {"style": "calm", "accent": "british"}, "speed": 1.0}'
``` A stack keeping no voice
profiles (no database) shows what its settings use, and a change is a 409.

### Voice Preview

Generate audio samples to compare voices:

```bash
# POST with body
curl -X POST http://localhost:8000/voice/preview \
  -H "Content-Type: application/json" \
  -d '{"voice_id": "alloy", "text": "Hello world"}' \
  --output preview.mp3

# GET (browser-friendly), optionally on a model that speaks the voice
curl "http://localhost:8000/voice/preview/marin?text=Hello+world&model=gpt-realtime-2.1-mini" \
  --output preview.wav
```

Said on the model named, or the one in use, where it speaks the voice;
otherwise on one that does. Returns the provider's audio: `audio/mpeg`
from OpenAI, `audio/wav` from Gemini.

### Voice Chat

A spoken turn is a typed turn with a microphone in front of it: the
transcript becomes the user's message in the same conversation, answered
by the same agent, as if it had been typed.

```bash
curl -X POST "http://localhost:8000/api/v1/ai/voice-chat?conversation_id=c-1&user_id=u-1&agent_slug=helper&surface=support&transcription_hint=Aegis" \
  -F "audio=@question.webm"
```

| Parameter | Meaning |
|-----------|---------|
| `conversation_id` | Continue this conversation (a new one when omitted) |
| `user_id` | Who spoke: owns the turn, and STT/TTS usage is recorded against it |
| `agent_slug` | The agent that answers, exactly as for a typed turn; the stack never picks one |
| `surface` | The history scope the turn lands in, as for a typed turn |
| `transcription_hint` | Names the transcriber should spell right, sent to it as its prompt |
| `voice_mode` | Return the answer as plain spoken sentences |
| `return_audio` | Also synthesize those sentences and return `audio/mpeg` |

The audio is not stored: the conversation holds the words, and the usage
records hold the cost. The spoken version of an answer is the agent's own
words with the markdown stripped (`voice/spoken.py`), not a second model
call. `/api/v1/ai/synthesize` takes form fields (`text`, `voice`, `speed`).

### Catalog Summary

```bash
curl http://localhost:8000/voice/catalog/summary | jq
```

```json
{
  "tts": {
    "provider_count": 3,
    "model_count": 9,
    "voice_count": 71,
    "providers": ["openai", "gemini", "local_server"]
  },
  "stt": {
    "provider_count": 3,
    "model_count": 7,
    "providers": ["openai_whisper", "groq_whisper", "hearing_server"]
  },
  "current_config": {
    "tts_provider": "openai",
    "tts_model": "gpt-realtime-2.1-mini",
    "tts_voice": "alloy",
    "stt_provider": "openai_whisper",
    "stt_model": "whisper-1"
  }
}
```

---

## Live Calls

The phone beside the chat's microphone opens a live call on the engine the
voice profile names (Gemini Live, an OpenAI realtime model, GPT-Live, or
a local chat model: see **A local model** below).
The composer's chips say what each part runs on: the agent (opening its
editor), the chat model (opening the Models dialog, chat models only) and
**Calls: <engine>** (opening the voice dialog, whose Calls list picks the
active profile's engine from the realtime models a call can reach and the
local chat models, beside the voices themselves). Meetings answer live on the same engine.

Live calls need Pydantic AI, whose realtime session a call is, and a
database. On LangChain, `ai[voice]` brings speech and transcription, and
voice profiles with a database, but no phone in the chat.

The server holds the engine's session; the page carries the audio over one
WebSocket. The agent on a call is built the way a typed turn builds it:
the same prompt, context modules, contexts and tools, plus how to talk on a
call and a tool to end it.

- **How you sound.** The agent listens to how you sound as well as what
  you say: rushed or frustrated, it says so in a few words and gets to what
  helps, calmer and slower than you are; make a joke and it laughs or
  chuckles along. On GPT-Live, which owns its turn-taking, it also stays
  quiet while you talk, lets you finish a thought and stops when you cut in.
- **One line at a time on GPT-Live.** What the app asks her to say (the
  greeting, "Are you still there?", the goodbye) reaches GPT-Live as the
  app's line, so its voice leaves it to its backend and says it once. Its
  own "let me check" comes 0.8 seconds into a wait, not at once: an answer
  back sooner comes alone.
- **Working, not narrating.** From the moment your turn ends until the
  agent starts to speak, and while it runs a step, the call bar shows it
  working, and once the wait is long enough to notice (a second and a
  half) the page plays the profile's "while it works" sound: key taps
  (`typing`), papers shuffled (`papers`), the two mixed (`desk`), or
  nothing (`none`). The agent does not announce its lookups: you know you
  were heard before the answer comes.
- **The quiet.** No provider ends a call on silence, and a call bills while
  it is open, so the page counts real quiet: nobody speaking (from your
  first sound, where the provider reports it: OpenAI and xAI do, Gemini
  from your first transcribed word), no answer to what you just said still
  coming, the agent's audio played out, nothing being worked on, not
  muted. After the profile's
  "check in after" seconds the agent asks if you are still there; still
  quiet, it says goodbye, and the call ends a moment after that has played.
  The status line counts the last stretch down. Anything you say starts the
  count over. The rules live in `static/js/call-state.js`, tested on Node
  (`tests/js`).
- **Noise.** OpenAI realtime filters a laptop mic's noise and ends your turn
  when the thought does, not on a pause; Gemini waits 800ms of silence
  before ending it.
- **A local model.** A chat model on Ollama or llama.cpp has no realtime
  API, so the app runs the call itself (`voice/cascade`), on the same path
  as the others (relay, tools, saved turns, billing). Silero VAD hears
  speech; at each pause Smart Turn v3.2 judges whether you are done or
  paused mid-thought ("I'd like to... um"), and two seconds of silence
  end the turn anyway. The turn is heard by the profile's STT, answered by
  the model with its tools, and said a sentence at a time in the profile's
  TTS; speaking over it cuts it off. The two turn models (2MB and 8MB, BSD)
  run on `onnxruntime`, which a stack with a local provider and voice
  installs, and are fetched on first use into `~/.cache/turn-detection`.
  The model costs nothing; the STT and TTS bill as they do for a spoken
  line. With OpenAI's STT and TTS and a 7B model, the answer starts about
  two and a half seconds after you stop.
- **Mute** stops your voice going out (after a moment of silence, so the
  engine hears you stop) and pauses the quiet count.
- **Her voice.** A call speaks the profile's voice where the engine's
  provider has it: Gemini Live speaks a Gemini voice, an OpenAI engine an
  OpenAI one. With a voice the engine does not have, it speaks its own. A
  local model speaks whatever the profile's TTS does.
- **Who is calling.** A call is a turn on its mount: the mount's `bind`
  (an app's chat bound to the signed-in user and what they are looking
  at), the signed-in owner and the mount's `gate` all run on the call's
  socket, so its conversation, tools and briefing are theirs and a turn
  the gate refuses (a spent budget) is a call refused before it opens. The
  phone is an operator control: a caller `bind` gives none is refused on
  the socket too, not only shown no phone. A `bind` may depend on what a socket carries (the session cookie or a
  bearer header) and never on `Request`, which a socket does not have.

### A voice of a user's own

By default everyone hears the install's active voice profile. To let an app's
own users choose, list the voice profile names they may pick in `.env`:

```bash
AI_USER_VOICES=["Nova","Kore"]
```

Empty (the default), nobody picks. `set_user_voice` saves a user's choice and
`get_user_voice` reads it, both from `app.services.ai.service`. Each takes your
route's session (`db`), and you commit:

```python
result = await set_user_voice(db, user.id, "Nova")
if not result.success:
    print(result.message)  # not on the list, or not a saved profile

await set_user_voice(db, user.id, None)  # back to the install's voice
```

- It applies to a signed-in user on a chat page of the app's own (a mount with
  `operator_controls=False`): both replies read aloud (`/speech/say` and
  `/messages/.../speech`) and live calls (realtime engines and local chains).
- Each user's voice resolves to an isolated copy of settings without mutating
  the shared settings, so concurrent users each keep their own voice.
- Guests have no choice: they all share one account, so do not call
  `set_user_voice` for one.
- Overseer's chat, the JSON API and the CLI speak as before. Meetings speak the
  active voice profile, on a local chain too.
- On a live call, if the active realtime engine cannot speak the user's chosen
  voice, the call speaks the install's voice instead.
- Deleting a voice profile removes any user choices that name it; a choice
  whose profile has left `AI_USER_VOICES` is ignored until it is back.

---

## Pronunciation

One list says how every voice says a term: answers read aloud, the meeting
bot, previews, and live calls. The list is its rows (`voice_pronunciation`):
a new table starts with the stack's own names (Traefik as "traffic", Redis
as "red-iss", PostgreSQL, SQLite, htmx, Pydantic, Ollama, uvicorn, Aegis,
MCP, OTel; `SEEDED` in `app/services/ai/domains/voice/spoken.py`, which is
also what a stack without a database says), and from then on the rows are
the only home of it.

- **Read aloud**, the speech service swaps each term as a whole word, in
  any case, before the text is sent (`Traefiker` is left alone).
- **On a live call** the model speaks for itself, so it is told the list
  as a "Say X as Y" section with the engine's call manners, which reach
  whichever model speaks (GPT-Live's voice model takes them as its own).
- **Edits** are made in the chat's voice dialog (Pronunciation) or over the
  API, and take effect on the next thing said, with no restart. Any row can
  go, a seeded one too: its term is then said as written.

```bash
curl http://localhost:8000/api/v1/voice/pronunciation | jq
# An admin's: save one, or drop a term's row
curl -X POST http://localhost:8000/api/v1/voice/pronunciation \
  -H "Content-Type: application/json" -d '{"term": "Illiana", "say": "ill-ee-ah-na"}'
curl -X DELETE http://localhost:8000/api/v1/voice/pronunciation/Illiana
```

---

## In Overseer

Overseer > AI > Voice has two tabs.

**Profiles** lists every voice profile at a glance: its voice, style and
speed, which one is in use, a Listen button, and Edit. A new profile starts
from the one in use. Edit opens the profile in three steps:

1. **Voice**: who it is, and the model it is spoken on. The chosen voice
   is pinned on top; below it a search finds others, as the model catalog
   does: text over name, tone, accent and description, and checklists for
   provider, gender, tone family (Warm and soft, Bright and upbeat, Calm
   and even, Firm and authoritative, Expressive) and accent, the accents
   grouped by language (a language ticked takes all of its accents, and
   only the accents of the voices in view are offered). It opens on voices
   like the chosen one (its provider and accent) and lists the first 50
   matches, saying how many more there are; each plays a sample. Each model the voice is spoken on says whether it follows
   delivery instructions. Only voices that can be heard are
   listed: a provider without its key is one line saying which key it
   needs.
2. **Delivery**: how it talks. A premade style (Calm and warm, Brisk and
   professional, Cheerful, Storyteller, Empathetic support, Newsreader),
   each playable with the fine-tuning kept, and the speed; pace, energy,
   emotion and anything extra under Fine-tune, and an accent where the
   model steers one (on Gemini the accent comes with the voice). A model
   that ignores delivery instructions is said up front.
3. **Review**: the voice, style and speed, the delivery instructions they
   make (the "Voice Affect / Tone / Pacing" form OpenAI's voices read;
   Gemini takes the same words as the line's style), Listen to hear them
   unsaved, and Save.

The profile keeps the choices, so the editor opens on them again. What
each choice says is a row: a table per dial (`voice_pace`, `voice_energy`,
`voice_emotion`, `voice_accent`, `voice_writes`) and `voice_style`, seeded
once from `delivery.py` and edited after; the profile holds keys into them
(a profile with no dial picked speaks its text written by hand, `extra`).
The instructions are put together for the model that says them: the
accent line only where that model steers one, and a live engine's row says
what its voice steers (`live_engine.steers`; Gemini Live also takes the
accent's locale, `voice_accent.locale`). What the app tells a voice model
in so many words (a call's greeting, check-in, goodbye and wrap-up, how a
speech model reads a line, the pronunciation list's wording) is
`voice_line` rows the same way. The chat's voice dialog keeps a profile's name, hearing model, reply and
check-in, and opens the editor for the voice itself.

**Models** is one tight table: what the active profile uses, every speech,
hearing and live model (with its price where the model catalog has one)
and every voice, in columns, narrowed by kind, provider, model and text
with no request. Each voice plays on a model that speaks it; Use puts a row
on the active profile.

The Flet Overseer's voice tab has the same two views, over the API.

---

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `TTS_PROVIDER` | `openai` | TTS provider |
| `TTS_MODEL` | `gpt-realtime-2.1-mini` | TTS model (Gemini: `gemini-3.8-flash-tts`) |
| `TTS_VOICE` | `alloy` | Default voice |
| `TTS_SPEED` | `1.0` | Speed multiplier (0.25-4.0) |
| `AI_USER_VOICES` | `[]` | JSON list of voice profile names an app's own users may pick (empty: nobody picks) |
| `SPEECH_BASE_URL` | unset | A speech server's address (`http://host.docker.internal:8880/v1`) |
| `SPEECH_SERVER` | `kokoro_fastapi` | Which speech server it is |
| `HEARING_BASE_URL` | `http://speaches:8000/v1` with `inference[speaches]`, else unset | A hearing server's address |
| `HEARING_HOST_PORT` | set by `make serve` | The host port speaches is published on |
| `STT_PROVIDER` | `openai_whisper` | STT provider |
| `STT_MODEL` | `whisper-1` | STT model |
| `STT_LANGUAGE` | auto-detect | Language for transcription |

---

## Data Models

### TTS

- **SpeechRequest** - `text`, `voice`, `speed`
- **SpeechResult** - `audio` (bytes), `format` (MP3 from OpenAI, WAV from Gemini), `media_type`, `provider`

### STT

- **AudioInput** - `content` (bytes), `format`, `language`, `prompt` (a spelling hint for the transcriber)
- **TranscriptionResult** - `text`, `language`, `duration_seconds`, `provider`, `segments`
- **TranscriptionSegment** - `text`, `start`, `end`, `confidence`

---

## Source Files

| File | Purpose |
|------|---------|
| `app/services/ai/voice/tts/providers.py` | TTS provider implementations |
| `app/services/ai/voice/tts/service.py` | TTS service |
| `app/services/ai/voice/tts/config.py` | TTS configuration |
| `app/services/ai/voice/tts/usage.py` | TTS usage tracking |
| `app/services/ai/voice/stt/providers.py` | STT provider implementations |
| `app/services/ai/voice/stt/service.py` | STT service |
| `app/services/ai/voice/stt/config.py` | STT configuration |
| `app/services/ai/voice/stt/usage.py` | STT usage tracking |
| `app/services/ai/voice/catalog.py` | Voice catalog (providers, models, voices) |
| `app/services/ai/voice/models.py` | Data models |
| `app/services/ai/voice/spoken.py` | An answer as it is said: markdown stripped |
| `app/components/backend/api/voice/router.py` | API endpoints |

---

**Next Steps:**

- **[AI Service Overview](index.md)** - Getting started
- **[Provider Setup](providers.md)** - Configure AI providers
- **[API Reference](api.md)** - All REST endpoints
- **[CLI Commands](cli.md)** - Command-line interface
