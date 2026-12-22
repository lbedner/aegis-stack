# Inference

Local model serving: the engine's client, its health check, and a dashboard for the models loaded into memory.

```bash
aegis add inference                   # Ollama on the host (the default)
aegis add inference[docker]           # Ollama as a container in the compose stack
aegis add inference[llamacpp]         # llama.cpp's llama-server on the host
aegis add inference[llamacpp,docker]  # llama-server as a container
aegis add inference[splash]           # Splash on the host (Apple silicon)
aegis add inference[no_chat,embeddings]  # no chat model server: its other servers only
```

The AI service's local provider of the same name pulls the component in, so `aegis init --services "ai[ollama]"` (or `ai[llamacpp]`, `ai[splash]`) gets it without asking; a local provider needs the engine of its name. It also stands alone: a model server with no AI service still gets the client, the health check and the dashboard.

## Which engine

All sit behind one interface (`get_inference_engine()`), so the health check, the dashboards, the CLI and the catalog read each the same way.

| Engine | What it is | Pick it for |
|---|---|---|
| `ollama` (default) | Pulls, loads and frees many models on request. | Trying models; switching between several. |
| `llamacpp` | `llama-server`: a router over a folder of GGUFs (`make llama`) loads and frees them on request; started on one model, it offers no load or unload. | Chat that runs long tool loops. Its prompt cache rereads a shared prefix fast: a follow-up on a 12k-token prefix takes 0.6 s, where Ollama takes 4.6 s (measured on an M4 Max, the same GGUF). |
| `splash` | [Splash](https://github.com/incoai/splash): one model, on Apple silicon, started on it (`make splash`); load warms its model (a one-token completion), unload releases its weights. | Chat that runs long tool loops, on a Mac. It keeps a cached state every 32 tokens, so a turn's start rereads little: on real multi-turn chats over a 37k-token prompt, a median turn took 11.4 s where Ollama's MLX runner took 22.8 s (Qwen4-35B-A3B on a 48 GB M4 Max, 48 turns each). |

### Running Splash

Splash runs on Metal, so it is on the host whatever the placement, and has no compose service. `make splash` (`my-app inference splash`) serves `SPLASH_MODEL`, a Hugging Face `owner/repo[:variant]` it downloads at the first start, on `SPLASH_BASE_URL`'s port (default 8095; Splash's own default, 8000, is the app's).

```bash
brew install incoai/tap/splash
make splash
```

- **It is started accepting the name a container asks for the host by** (`--allowed-host host.docker.internal`). Started by hand without it, Splash answers the app 403.
- **`SPLASH_THINKING_TOKENS`** (default 512, `-1` for no cap) is the most a reply may think before it answers, sent with every request. Uncapped, 7 of 48 turns of the chats above thought until the reply limit and answered nothing; capped at 512, none did.
- **`make serve` starts it** where `INFERENCE_ENGINE` is `splash` and `splash` is installed, and `make stop` (or Ctrl-C on a foreground serve) stops it; its output goes to `.splash.log`. A Splash already serving on the port refuses a second one, so stop one started by hand first.
- **A model it is too old for is refused** before anything downloads, naming the release it needs (`splash --version` says which is installed) and `brew upgrade incoai/tap/splash`. The release each family needs is `NEEDS` on the engine's class, checked by the shared engine (`cannot_serve`).
- **`SPLASH_ARGS`** takes any further `splash serve` flags. It frees its weights after 10 idle minutes unless told otherwise (`--idle-release 30m`).
- **Load warms it, unload frees it.** Splash has no load call: load sends a one-token completion, which brings released weights back (seconds, from the SSD) so the next turn does not wait for them. Unload is Splash's own release, now rather than at the idle timeout; it refuses while a request is running.

### Running llama-server

On the host, `make llama` (`my-app inference llama`) serves every GGUF in `LLAMACPP_MODELS_DIR` (default `~/models`) as a router, with the flags chat needs. Ollama's models are linked in first when `OLLAMA_MODELS` (default `~/.ollama/models`) holds any, so one download serves both; `my-app inference link-ollama` links them without serving. It runs in the foreground: Ctrl-C stops it.

It holds one model at a time (`--models-max 1`): picking another frees the last, since two large ones at once can fail with "Compute error". `make llama-unload` (`my-app inference llama-unload`) frees the one it holds; the next chat turn loads its own again.

```bash
brew install llama.cpp
make llama
```

| Setting | Default | |
|---|---|---|
| `LLAMACPP_MODELS_DIR` | `~/models` | The folder it serves. |
| `LLAMACPP_BASE_URL` | port 8080 | Its port is the one it listens on. |
| `LLAMACPP_CONTEXT` | `32768` | `-c`. |
| `LLAMACPP_ARGS` | `-fa on -np 2 -kvu` | Further flags, as typed. |

To serve one model instead, start it by hand, and name the model with `--alias`, which is how the catalog shows it:

```bash
llama-server -hf ggml-org/Qwen3-1.7B-GGUF --alias qwen3:1.7b \
  --jinja -c 32768 -np 1 --metrics --port 8080
```

- `--jinja`: the model's chat template, which tool calls need.
- `-c`: the context. The catalog takes it from the server, and chat sizes its history to fit it.
- `-np 1` (or a few): context and prompt cache are per slot, so `-c 32768 -np 2` gives each slot 16k.
  With one slot, a long conversation's fold (its running summary, written on the worker as old turns leave the history) is a request of its own and replaces the chat's cached prompt, so the chat's next turn reads its prompt afresh: once per cut, not per turn. Give the `summarizer` agent row another model, or run a second slot, to keep the chat's cache.
- `--metrics`: Prometheus counters at `/metrics`.

To keep memory free on a GPU, add `--models-memory-margin <MiB>` to `LLAMACPP_ARGS`: the router unloads the least recently used model until a new one fits with that much to spare.

In docker, the `llamacpp` service is a router too:

- It serves every model in its download cache and in `/models/local` (the `llamacpp-models` volume), at `LLAMACPP_CONTEXT` (default 32768). Overseer > Inference loads and frees each one.
- It holds one model at a time (`--models-max 1`). The container's 8G holds one small model with its context, so loading another frees the last.
- On its first start it downloads `LLAMACPP_MODEL` (a Hugging Face `repo[:quant]`, default `ggml-org/Qwen3-1.7B-GGUF`) and loads it under that name, which is the `AI_MODEL` chat starts on.
- To add a `.gguf`: `docker compose cp <model.gguf> llamacpp:/models/local/`, then restart the service.

### Switching models

Each engine says how it moves to another model (`RESTARTS` on its class). Ollama and llama.cpp load one by name; Splash serves the one it was started on, so it is started again. Either way it is the one selection the app answers with, set by `my-app llm use <model>`, `POST /api/v1/llm/current` (`{"model_id": "<model>"}`), or Overseer: a load engine's Inference > Models tab loads one, and a restart engine's has Use on each model [on the machine](#finding-and-downloading-models). `llm reset` goes back to the `.env` model.

- **Ollama and llama.cpp** load the model on the next turn; `llm sync --source local` adds one pulled since to the catalog.
- **Splash** follows the selection from its host side: `make splash` (and `make serve`, which starts it) reads it every few seconds, and when it names a Splash model other than the one serving, stops Splash and starts it on that one. One that is not on the machine is [downloaded](#finding-and-downloading-models) first, while Splash keeps serving the last; where the download fails or is cancelled, it stays on that. The container never reaches into the host. While it loads, a turn says so ("loading", from `.splash.starting`, which the host side keeps until the model answers); once it answers, the catalog syncs it. A selection is `SPLASH_MODEL` unless one is stored, and outranks it.
- **A model the installed Splash is too old for is refused where it is selected**, catalogued or not, naming the release it needs: the host side writes the installed release to `.splash.version` for the container to check. `make splash` and `make serve` start on `SPLASH_MODEL` where the selection is too new, and refuse only when both are. After upgrading Splash, restart `make splash`. One that fails to start falls back to the model that last served, else `SPLASH_MODEL`, and is not tried again until it is selected anew.
- **While the database is down** (`make serve` starts Splash before it), the selection last read stands, kept in `.splash.selected`.

### Finding and downloading models

An engine with a model library (`library()` on its class; Splash has one) finds, downloads and removes models apart from the one it serves:

| | Overseer (Inference > Splash > Models) | CLI | API |
|---|---|---|---|
| What is on the machine | On this machine | `inference models` | `GET /api/v1/inference/models` |
| Find one | Get a model: Splash's own suggestions, or a search of Hugging Face, with when each was released and updated | `inference search <words>` | `GET /api/v1/inference/models/search?q=` |
| Download it | Download, with its progress | `inference download <model>` | `POST /api/v1/inference/models/fetch/<model>` |
| Stop that | Cancel | `inference cancel <model>` | `POST /api/v1/inference/models/cancel/<model>` |
| Serve it | Use | `llm use <model>` | `POST /api/v1/llm/current` |
| Delete it | Remove | `inference remove <model>` | `POST /api/v1/inference/models/remove/<model>` |

On Overseer, a row's actions are in the menu at its end, a heading sorts its table, and the models to get filter by publisher and by what fits this machine.

- **The model serving keeps serving** while another downloads, one at a time. Nothing switches until you use it, which then only loads it.
- **It happens on the host**, in the process `make splash` runs: it keeps what it has in `.splash.library`, and takes what the app asks from `.splash.ask`. With that process stopped there is no library, and the page says so.
- **Refused before it starts**: a download the disk has no room for (Splash's installer checks), one the installed Splash is too old for, and removing the model being served, selected, or fallen back to. One that needs more memory than the machine has is marked, not refused.
- **Splash's own installer does the work**, so a model comes with the draft Splash speeds it up with, and removing one keeps files another uses. A search finds MLX builds; the suggestions have GGUF ones too.

Ollama and llama.cpp have no library here: their Models tab lists what the server has, and `ollama pull` or a `.gguf` in `--models-dir` adds one.

### Switching engines

The engine holds nothing of the project's (its models live where it keeps them), so an installed component switches in place. The AI service's local provider moves with it, the placement stays, and everything that branches on the engine re-renders:

```bash
aegis add inference[llamacpp]   # an Ollama project, now on llama.cpp
aegis add inference[ollama]     # and back
```

Point `LLAMACPP_BASE_URL` in `.env` at the server if it is not on the default port.

### No chat model server

The chat model server is one of four the component runs, beside the [speech](#a-speech-server), [hearing](#a-hearing-server) and [embeddings](#an-embeddings-server) servers, and like them it can be left out. `no_chat` in its place makes a stack that chats with a hosted provider and still runs the others here:

```bash
aegis init my-app --components "inference[no_chat,embeddings]" --services "ai[anthropic,rag]"
```

`ai[anthropic,rag]` alone makes the same stack: RAG beside a provider with no embedding model [brings this](../services/ai/rag.md#a-stack-without-torch).

- **No engine's container, volume or settings** are rendered, and nothing waits on one.
- **The overview has no text row** (Overseer > Inference, `inference status` and the API); Ollama and llama.cpp are listed under what the app can add, and the health check reads as the other servers together.
- **A local AI provider is refused beside it**: `ai[ollama]` and `ai[llamacpp]` chat with the engine of their name.
- **It takes a chat model server later** the same way engines switch: `aegis add inference[ollama]`. Going the other way, `aegis add inference[no_chat]` is refused while a local AI provider is installed.

## Where it runs

| Placement | What ships | Reaches the engine at |
|---|---|---|
| `host` (default) | No container. The server runs where it already lives, with the host's GPU. | Ollama: `http://host.docker.internal:11434`; llama.cpp: `http://host.docker.internal:8080`; Splash: `http://host.docker.internal:8095`. `127.0.0.1` from the host. |
| `docker` | An `ollama` or `llamacpp` service in the compose stack, models in a volume. Splash stays on the host. | `http://ollama:11434`, `http://llamacpp:8080` |

Install Ollama from [ollama.com](https://ollama.com/) for host placement, then pull a model:

```bash
ollama pull llama3.1
```

## What you get

- **`app/components/inference/`**: `engine.py`, the one interface; `ollama.py`, `llamacpp.py` and `splash.py`, async clients for each server's models, running models, and load and unload (Ollama, a llama-server router, Splash); `activity.py`, an in-memory record of models moving in and out of memory.
- **Settings:** `INFERENCE_ENGINE`; `OLLAMA_BASE_URL`, `LLAMACPP_BASE_URL` (defaulted from the placement) or `SPLASH_BASE_URL`, `OLLAMA_BASE_URL_LOCAL` for CLI commands run on the host, `OLLAMA_HOST_PORT` / `LLAMACPP_HOST_PORT` for the port `make serve` publishes, `OLLAMA_API_KEY` for a server behind auth.
- **A health check** on the system status, named `inference`, with each engine under it by name (`ollama`, `llamacpp` or `splash`, `kokoro_fastapi` where a speech server is set, `speaches` where a hearing server is, and `embeddings` where an embeddings server is): reachable, installed and running models, VRAM in use.
- **Overseer > Inference** (with the htmx frontend):
    - **Overview:** a row per engine, with its job, whether it answers, what it holds, its memory and who runs on it (the agents whose model it serves, the voice that speaks or listens through it). One bar shows the memory the engines report together.
    - **Engines it lacks** are listed with the command or `.env` address that adds them, never an install button.
    - **A page per engine**, grouped by job in the menu: the text engine's Overview, Models (load and unload), Activity and (where it gives metrics) Performance, the speech server's Overview and Voices, and the hearing server's Overview. Container and Logs follow where the engines run in docker.
- **The same on the CLI and API:** `my-app inference status` and `GET /api/v1/inference` list every engine as the overview does; `my-app inference model load|unload MODEL` and `POST /api/v1/inference/model/{load|unload}/{model}` warm or free the text engine's model as Models does.
- **The text engine's own metrics**, where it serves `/metrics` (Splash, and llama.cpp started with `--metrics`); see below.
- **A dashboard card and modal**: installed models with load and unload, and an activity tab of recent loads and evictions.
- **The LLM catalog** lists the installed models when the AI service is present (`my-app llm sync --source local`).

Each engine reports memory its own way, and a row that reports none says why rather than show 0:

| Engine | Memory it reports |
|---|---|
| Ollama | Each loaded model's |
| llama.cpp | None (`/metrics` counts tokens and requests) |
| Splash | The whole engine's: weights, draft model and caches |
| Kokoro-FastAPI | Its whole process, with `ENABLE_DEBUG_ENDPOINTS` on |

### Engine metrics

Splash and llama-server write Prometheus figures at `/metrics`. The app reads them into one shape (`app/components/inference/metrics.py`, `EngineMetrics`), each engine naming the series it writes (`METRICS` on its class), and leaves out a figure an engine does not give:

- **Overseer > Inference > the text engine:** its Overview adds six headline figures (writing and reading speed, time to the first word, prompt cache hits, drafts kept, requests waiting), the rates over the last 5 minutes from the counters the sampler keeps, "idle" where nothing ran; a Performance tab, only where the engine gives metrics, says first whether the engine is healthy or what is wrong (GPU failing, memory pressure, running hot, requests waiting or failing lately), then four figures flagged where they fall short: writing speed against its usual, time to the first word, cache hits over the last 5 minutes, and memory held of its limit; below them, live charts of speed, cache hits, requests, waiting and memory.
- **`my-app inference metrics`** prints the same figures, its rates since the engine started (it reads the engine, not the sampler); `--all` adds every series.
- **`GET /api/v1/inference/metrics`** returns them, every series under `every` (404 where the engine gives none).
- **The health check** carries them under the engine's `metrics`, so the agent's health tool sees them.

| Engine | Metrics |
|---|---|
| Splash | Speed, prompt cache, drafts, requests and queue, memory and pressure, disk cache, GPU health |
| llama.cpp | Speed, cached prompt tokens, drafts, requests in flight and deferred |
| Ollama | None |

An engine that reports none but runs as a container in this stack (the embeddings server, speaches, llama.cpp in Docker) shows its container's memory instead, as Docker last measured it, and says so.

The bar adds up what the engines report, or their containers use. It is not the machine's total: the webserver runs in Docker and sees the VM's memory, not the host's.

## A speech server

A speech server runs beside Ollama, where Ollama runs, and `ai[voice]` speaks through it. Kokoro-FastAPI is the one so far: Kokoro-82M, text to speech only.

```bash
aegis add inference[kokoro_fastapi]          # Kokoro-FastAPI on the host
aegis add inference[docker,kokoro_fastapi]   # a kokoro-fastapi service in the compose stack
```

An installed inference takes one later the same way: `aegis add inference[kokoro_fastapi]` keeps its engine and placement and adds the server.

| Placement | What ships | Reaches it at |
|---|---|---|
| `host` | No container. `make serve` starts it where a checkout is at `SPEECH_SERVER_DIR`, and `make stop` stops it; or run it yourself, with `make kokoro` (below). | `http://host.docker.internal:8880/v1` from containers, `127.0.0.1:8880` from the host |
| `docker` | A `kokoro-fastapi` service (the CPU image, 2G memory limit), started with `ALLOW_DEV_UNLOAD` and `ENABLE_DEBUG_ENDPOINTS` on. | `http://kokoro-fastapi:8880/v1` |

The answer sets `SPEECH_BASE_URL`'s default; `.env` can point it anywhere. With an address set:

- **Overseer > Inference > Kokoro-FastAPI** shows the server whole, read once a second while it is open:
    - **Figures:** its version, whether its model is loaded, the device it runs on, requests in flight, its memory and its voices.
    - **Server:** where the app reaches it, its backend and models (OpenAI's model names it answers to, for OpenAI's clients, listed apart as aliases), how long it has been idle, when it unloads, its threads. Unload and Reload move its model out of memory and back.
    - **Voices** (its own tab) by accent and gender. Press one to hear a line from the server itself, with or without `ai[voice]`.
    - **Charts:** its memory, its requests in flight, and how long each line took, as a whole file or a stream until its first audio (the page's own and `ai[voice]`'s).
- **The CLI and API** do the same: `my-app inference speech`, `my-app inference speak "a line" -v af_heart -o line.mp3`, `my-app inference speech-model unload|reload`; `GET /api/v1/inference/speech`, `GET /api/v1/inference/speech/say?voice=`, `POST /api/v1/inference/speech/{unload,reload}`.
- **The health check** carries it under the inference check (`my-app health status`, `/health/detailed`).
- **`ai[voice]`** offers it as the Kokoro-FastAPI provider, with every voice it lists ([Voice](../services/ai/voice.md#a-speech-server)).

A server with OpenAI's speech API alone shows its voices, its models and the app's own timings. Kokoro-FastAPI reports its version always, and the rest only with its flags on. A server you run yourself needs them set, or the page names the ones missing. `make kokoro` (`my-app inference kokoro`) sets them and runs the start script of a checkout at `SPEECH_SERVER_DIR` (default `~/Kokoro-FastAPI`): on its GPU where it has one (a Mac, or an NVIDIA card with `nvidia-smi` on the PATH), the CPU one elsewhere, and on Windows the `.ps1` one through PowerShell (which serves on 8880 whatever `SPEECH_BASE_URL` says). It runs in the foreground: Ctrl-C stops it.

```bash
git clone https://github.com/remsky/Kokoro-FastAPI ~/Kokoro-FastAPI
make kokoro
```

On a Mac with the AI service's voice, `make mlx-audio` (`my-app inference mlx-audio`) runs a second speech server, Qwen3-TTS on mlx-audio: see [Qwen3-TTS on mlx-audio](../services/ai/voice.md#qwen3-tts-on-mlx-audio-apple-silicon).

| Flag | Opens |
|---|---|
| `ALLOW_DEV_UNLOAD` | Its model's state (loaded, device, requests, idle), and Unload and Reload |
| `ENABLE_DEBUG_ENDPOINTS` | Its process: memory and threads |

## A hearing server

A hearing server transcribes for `ai[voice]`. speaches is the one so far: Parakeet TDT 0.6B v3 on the CPU, 25 languages.

```bash
aegis add inference[speaches]   # a speaches service in the compose stack
```

It runs in docker whatever the placement, since it has no host GPU to use. Its models are kept in the `speaches-models` volume (the first call downloads Parakeet, 2.4 GB), it never unloads one, and `HEARING_BASE_URL` defaults to `http://speaches:8000/v1`. With an address set:

- **Overseer > Inference > speaches** shows the server, read once a second while it is open: how many hearing models it holds and how many are in memory, where the app reaches it, each model with Load or Unload, and charts of what is in memory and how long each transcription took.
- **The CLI and API** do the same: `my-app inference hearing`, `my-app inference hearing-model load|unload <model>`; `GET /api/v1/inference/hearing`, `POST /api/v1/inference/hearing/{load,unload}/<model>`.
- **The health check** carries it as `speaches` under `inference`: unhealthy where it does not answer, a warning where it holds no models, and information while none is in memory (the next call loads one).
- **`ai[voice]`** offers it as the Hearing server provider ([Voice](../services/ai/voice.md#a-hearing-server)), and the overview names the voice that listens through it.

Any OpenAI-compatible transcription server works at `HEARING_BASE_URL`; one without speaches' own routes lists its models, and what is in memory goes unsaid.

## An embeddings server

An embeddings server turns text into vectors for RAG, so the app holds no embedding model and ships without torch. It is llama.cpp's server holding one model: `nomic-embed-text` (v1.5, 768 dimensions, 140 MB), which takes chunks far longer than the in-process default does.

```bash
aegis add inference[embeddings]   # an embeddings service in the compose stack
```

It runs in docker whatever the placement and whichever engine chats (or none: `inference[no_chat,embeddings]`), in about 300 MB of memory. Its model is kept in the `embeddings-models` volume (the first start downloads it).

- **It is a row on the overview** (Overseer > Inference, `inference status` and the API): whether it answers, the model it holds, and `Knowledge` under Used by where RAG embeds through it.
- **RAG embeds through it by default**: `RAG_EMBEDDING_PROVIDER=openai` asked at `EMBEDDINGS_BASE_URL`, for `nomic-embed-text` ([RAG](../services/ai/rag.md#embedding-providers)). A stack made with RAG and this server has no `torch` or `sentence-transformers`. One that had RAG first keeps embedding in the app until it runs `aegis add-service "ai[embed_server]"` and sets `RAG_EMBEDDING_PROVIDER=openai` in `.env` (which still names the old provider), then reindexes.
- **`rag status`, RAG's health and Overseer > AI > Knowledge** say when it does not answer or lacks the model.
- **The health check** carries it as `embeddings` under `inference`: unhealthy where it does not answer, a warning where it holds no model.
- **Another model**: set `EMBEDDINGS_MODEL` to a Hugging Face GGUF repo (`repo[:quant]`) and `RAG_EMBEDDING_MODEL` to the name it is listed under, restart the service, and reindex: a collection is searched only with the model that embedded it.

To embed with OpenAI itself in a stack that has the server, set `EMBEDDINGS_BASE_URL=` and `RAG_EMBEDDING_MODEL=` (both empty) in `.env`.

A collection embedded in the app (`sentence-transformers:...`) is embedded again once RAG moves to the server, as for any change of model.

## Changing placement

The placement is an answer in `.copier-answers.yml` (`inference_placement`), the speech server another (`inference_speech`), the hearing server a third (`inference_hearing`), and the embeddings server a fourth (`inference_embeddings`). Speech, hearing and embeddings servers are added in place (above); to change the placement, remove and re-add the component:

```bash
aegis remove inference
aegis add inference[docker]
```
