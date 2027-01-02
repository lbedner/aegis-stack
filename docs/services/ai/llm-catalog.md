# LLM Catalog

![LLM Catalog](../../images/llm_catalog.png)

The LLM Catalog is a local database of ~2000 language models synced from cloud APIs and the local inference engine (Ollama, llama.cpp, Splash). It provides model discovery, pricing, capabilities, and one-command model switching.

!!! info "Requires Database Backend"
    The LLM Catalog requires a database backend (`ai[sqlite]` or `ai[postgres]`). With the in-memory backend, catalog features are not available.

## What You Get

- **~2000 models** synced from OpenRouter, LiteLLM, and the local inference engine
- **32+ vendors** including OpenAI, Anthropic, Google, Groq, Mistral, DeepSeek, and more
- **Pricing data** with per-token input/output costs and price versioning
- **Capability tracking** - modalities (text, image, audio, video), function calling, streaming, structured output
- **One-command switching** - `llm use gpt-4o` auto-detects vendor and updates your config
- **A catalog tool** - Illiana looks models up when asked, for recommendations

## Quick Start

```bash
# 1. Generate project with database backend
aegis init my-app --services "ai[sqlite]"
cd my-app && uv sync && source .venv/bin/activate

# 2. Sync the catalog (~2000 models, takes ~12 seconds)
my-app llm sync

# 3. Browse models
my-app llm list claude
my-app llm vendors

# 4. Switch models
my-app llm use gpt-4o
```

---

## CLI Commands

### llm sync

Sync model data from cloud APIs or the local inference engine (Ollama, llama.cpp, Splash) into the local database.

```bash
# Default: sync chat models from cloud (OpenRouter + LiteLLM)
my-app llm sync

# Sync only the engine's models
my-app llm sync --source local

# Sync everything
my-app llm sync --source all --mode all

# Preview without saving
my-app llm sync --dry-run

# Full refresh (truncate + re-sync)
my-app llm sync --refresh
```

**Options:**

| Flag | Values | Default | Description |
|------|--------|---------|-------------|
| `--mode, -m` | `chat`, `embedding`, `all` | `chat` | Model type filter |
| `--source, -s` | `cloud`, `local` (the inference engine; `ollama` still works), `all` | `cloud` | Data source |
| `--dry-run, -n` | flag | off | Preview without saving |
| `--refresh, -r` | flag | off | Truncate tables first |

**Sources:**

| Source | What It Syncs | Model Count |
|--------|--------------|-------------|
| `cloud` | OpenRouter + LiteLLM public APIs | ~2000 models |
| `local` | The inference engine's models (`ollama` still works) | Varies |
| `all` | Both cloud and the engine | ~2000+ |

### llm status

Show catalog statistics:

```bash
my-app llm status
```

```
LLM Catalog Summary
┏━━━━━━━━━━━━━┳━━━━━━━┓
┃ Metric      ┃ Count ┃
┡━━━━━━━━━━━━━╇━━━━━━━┩
│ Vendors     │ 32    │
│ Models      │ 1847  │
│ Deployments │ 2103  │
│ Prices      │ 1952  │
└─────────────┴───────┘

Top Vendors by Model Count
┏━━━━━━━━━━━━━┳━━━━━━━━┓
┃ Vendor      ┃ Models ┃
┡━━━━━━━━━━━━━╇━━━━━━━━┩
│ OpenAI      │ 156    │
│ Google      │ 89     │
│ Anthropic   │ 42     │
│ Mistral     │ 38     │
└─────────────┴────────┘
```

### llm vendors

List all vendors with model counts:

```bash
my-app llm vendors
```

### llm modalities

List modalities (text, image, audio, video) with model counts:

```bash
my-app llm modalities
```

### llm list

Search and filter models:

```bash
# Search by pattern
my-app llm list claude

# Filter by vendor
my-app llm list gpt-4 --vendor openai

# Filter by modality
my-app llm list --vendor anthropic --modality image

# Include disabled models
my-app llm list --vendor openai --all
```

**Options:**

| Flag | Description |
|------|-------------|
| `--vendor, -v` | Filter by vendor name |
| `--modality, -m` | Filter by modality (text, image, audio, video) |
| `--limit, -l` | Max results (default: 50) |
| `--all, -a` | Include disabled models |

```
LLM Models (3 results)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━━┓
┃ Model ID                     ┃ Vendor    ┃ Context  ┃ Input $/1M┃ Output $/1M┃ Released   ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━━┩
│ claude-sonnet-4-20250514     │ Anthropic │ 200,000  │ $3.00     │ $15.00     │ 2025-05-14 │
│ claude-haiku-4-5-20251001    │ Anthropic │ 200,000  │ $0.80     │ $4.00      │ 2025-10-01 │
│ claude-opus-4-6              │ Anthropic │ 200,000  │ $15.00    │ $75.00     │ 2025-06-01 │
└──────────────────────────────┴───────────┴──────────┴───────────┴────────────┴────────────┘
```

### llm current

Show current LLM configuration from `.env`, enriched with catalog data:

```bash
my-app llm current
```

```
Current LLM Configuration
├── Provider: openai
├── Model: gpt-4o
├── Temperature: 0.7
└── Max Tokens: 1,000

Model Details (from catalog)
├── Context Window: 128,000
├── Input Price: $2.50 / 1M tokens
├── Output Price: $10.00 / 1M tokens
└── Modalities: text, image
```

### llm use

Switch to a different model. Auto-detects vendor and updates `AI_PROVIDER` in `.env`:

```bash
my-app llm use gpt-4o                    # → AI_PROVIDER=openai
my-app llm use claude-sonnet-4-20250514  # → AI_PROVIDER=anthropic
my-app llm use llama3.1                  # → AI_PROVIDER=ollama

# A model the catalog does not list yet: name its provider
my-app llm use anthropic/claude-new-model     # → AI_PROVIDER=anthropic
my-app llm use openrouter/deepseek/new-model  # → AI_PROVIDER=openrouter, model deepseek/new-model

# Force any model string (skip catalog validation)
my-app llm use my-custom-model --force
```

`<provider>/<model>` is read that way only when the catalog has no model of that whole name and no local engine serves one. The provider needs its key, as for a catalog model. The model's cost is not known until `llm sync` lists it. An agent's pinned model and a user's own model cannot be named this way.

### A model of a user's own

By default everyone chats on the install's model, or on the one their agent
pins. To let the app's own users choose, list the model ids they may pick in
`.env`:

```bash
AI_USER_MODELS=["gpt-4o","claude-sonnet-4-20250514"]
```

Empty (the default), nobody picks. `set_user_model` saves a user's choice and
`get_user_model` reads it, both from `app.services.ai.service`. Each takes your
route's session (`db`), and you commit:

```python
result = await set_user_model(db, user.id, "gpt-4o")
if not result.success:
    print(result.message)  # not on the list, or its provider has no key

await set_user_model(db, user.id, None)  # back to the agent's or the install's
```

- It applies to a signed-in user's turns on a chat page of the app's own (a
  mount with `operator_controls=False`), ahead of the agent's own model. The
  turn is priced at it, and the reply names it.
- Guests have no choice: they all share one account, so do not call
  `set_user_model` for one.
- Overseer's chat, the API, the CLI, live calls and background jobs answer as
  before.
- Signed-in users on that page see the model chip in the composer while
  `AI_USER_MODELS` is non-empty, listing only callable models from it (no
  prices or install-wide recents) plus `Default` to clear their choice.
- A choice that has since left the list is ignored until it is back.

### llm info

Show detailed model information:

```bash
my-app llm info gpt-4o
```

```
╭─────────────── gpt-4o ───────────────╮
│ GPT-4o                               │
│                                       │
│ Model ID: gpt-4o                     │
│ Vendor: OpenAI                       │
│                                       │
│ Context Window: 128,000 tokens       │
│ Streamable: Yes                      │
│ Enabled: Yes                         │
│ Released: 2024-05-13                 │
│                                       │
│ Pricing (per 1M tokens)             │
│   Input: $2.50                       │
│   Output: $10.00                     │
│                                       │
│ Modalities: text, image              │
╰───────────────────────────────────────╯
```

---

## API Endpoints

All endpoints are prefixed with `/llm`.

### GET `/llm/status`

Catalog statistics including vendor count, model count, and top vendors.

```bash
curl http://localhost:8000/llm/status | jq
```

```json
{
  "vendor_count": 32,
  "model_count": 1847,
  "deployment_count": 2103,
  "price_count": 1952,
  "top_vendors": [
    {"name": "OpenAI", "model_count": 156},
    {"name": "Google", "model_count": 89}
  ]
}
```

### GET `/llm/vendors`

List all vendors with model counts.

### GET `/llm/modalities`

List all modalities with model counts.

### GET `/llm/models`

Search and filter models.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern` | string | null | Search pattern (model ID or title) |
| `vendor` | string | null | Filter by vendor |
| `modality` | string | null | Filter by modality |
| `limit` | integer | 50 | Max results (1-200) |
| `include_disabled` | boolean | false | Include disabled models |

```bash
curl "http://localhost:8000/llm/models?pattern=gpt-4&vendor=openai" | jq
```

```json
[
  {
    "model_id": "gpt-4o",
    "vendor": "OpenAI",
    "context_window": 128000,
    "input_price": 2.50,
    "output_price": 10.00,
    "released_on": "2024-05-13"
  }
]
```

### GET `/llm/current`

Current active LLM configuration enriched with catalog data.

```json
{
  "provider": "openai",
  "model": "gpt-4o",
  "temperature": 0.7,
  "max_tokens": 1000,
  "context_window": 128000,
  "input_price": 2.50,
  "output_price": 10.00,
  "modalities": ["text", "image"]
}
```

---

## Database Schema

### LLMOrg

An organization in the model economy. One table, because a maker and a
server are one kind of thing wearing different hats: OpenAI both builds
weights and serves them, Meta builds and serves nothing, DeepInfra serves
and builds nothing. Modelling those as separate tables duplicated every
org that does both.

| Column | Type | Description |
|--------|------|-------------|
| `slug` | string, unique | Stable identifier (`meta-models`, `fireworks`) |
| `name` | string, indexed | Display name (e.g., "OpenAI") |
| `description` | string | Org description |
| `homepage` | string | Where to read more |
| `color` | string | UI color code |
| `api_base` | string | API base URL; null for an org that only publishes weights |
| `auth_method` | string | Authentication method |

20+ orgs pre-configured with metadata (OpenAI, Anthropic, Google, Groq, Mistral, DeepSeek, xAI, etc.).

### LLMOrgRole

Which hats an org wears. An org that both builds and serves has two rows,
which is the whole reason this is a link table.

| Column | Type | Description |
|--------|------|-------------|
| `org_id` | FK | The org, cascading on delete |
| `role` | string | `maker` or `server`; unique per `(org_id, role)` |

### LargeLanguageModel

| Column | Type | Description |
|--------|------|-------------|
| `model_id` | string, unique | Canonical model identifier |
| `title` | string | Display name |
| `context_window` | integer | Max tokens |
| `streamable` | boolean | Supports streaming |
| `enabled` | boolean | Available for use |
| `released_on` | string | Release date |
| `family` | string | Model family |
| `served_by_org_id` | FK | The org serving this model |
| `made_by_org_id` | FK | The org that built it |

### LLMModality

Tracks input/output capabilities per model:

- **modality**: text, audio, image, video
- **direction**: input, output, bidirectional
- Unique constraint: `(llm_id, modality, direction)`

### LLMDeployment

Performance characteristics per vendor deployment:

- `speed`, `intelligence`, `reasoning` (0-100 scale)
- `function_calling`, `input_cache`, `structured_output` (boolean capabilities)
- `output_max_tokens`

### LLMPrice

Per-token pricing with versioning:

- `input_cost_per_token`, `output_cost_per_token`
- `cache_input_cost_per_token` (for prompt caching)
- `effective_date` - supports price history; latest price selected by `ORDER BY effective_date DESC`

---

## The Catalog Tool

The `catalog` tool (`app/services/ai/domains/llm/catalog.py`) is how an agent reads the catalog: the models this install could run, newest first, filtered by text, vendor or modality (at most 50). Each row is a `CatalogModel`: id, title, vendor, the lab that made it, context window, input and output price per million tokens, release date and kind. The answer is a `CatalogAnswer` with when it was read, both frozen Pydantic models. The default assistant is granted it, so "What's the cheapest model with vision?" is a lookup, not a block in every prompt.

---

## Source Files

| File | Purpose |
|------|---------|
| `app/services/ai/llm_service.py` | Service functions (list, search, switch) |
| `app/services/ai/domains/llm/etl/llm_sync_service.py` | Catalog sync from APIs |
| `app/services/ai/domains/llm/etl/upserts.py` | Row writes for the sync |
| `app/services/ai/etl/clients/openrouter_client.py` | OpenRouter API client |
| `app/services/ai/etl/clients/litellm_client.py` | LiteLLM API client |
| `app/services/ai/etl/mappers/llm_mapper.py` | Data transformation |
| `app/services/ai/domains/llm/catalog.py` | Catalog lookups and the `catalog` tool |
| `app/services/ai/models/llm/` | Database models |
| `app/cli/llm.py` | CLI commands |
| `app/components/backend/api/llm/router.py` | API endpoints |

---

**Next Steps:**

- **[Cost Tracking](cost-tracking.md)** - Usage analytics powered by catalog pricing
- **[Provider Setup](providers.md)** - Configure providers and switch models
- **[CLI Commands](cli.md)** - Complete CLI reference
- **[API Reference](api.md)** - All REST endpoints
