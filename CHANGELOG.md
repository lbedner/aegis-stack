  # Changelog

  All notable changes to this project will be documented in this file.

  The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
  and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **A project's own command files in `app/cli/` are found automatically.** Any
  module directly in `app/cli/` not already in `GROUPS` that assigns a top-level
  `app = typer.Typer(...)` is registered lazily as a command group named after
  the file (underscores as dashes), using the first line of the module's
  docstring as its help text, without editing `app/cli/main.py` (#2695).
- **An app's own users see the model chip in chat when `AI_USER_MODELS` is set.**
  Signed-in non-guest users on a chat mount without operator controls get a
  model chip (naming their choice, or the agent's/install's model) and a dialog
  listing only callable models from `AI_USER_MODELS` without prices or
  install-wide recents, led by `Default` to clear their choice; guests and
  empty allowlists see none (#2726).
- **`my-app rag eval` scores a collection on the questions it should answer.**
  `rag-questions.yaml` holds the questions, by collection, and the files that
  answer each. The command asks them through the search the CLI already uses, and
  prints each question's rank, the hit rate and the MRR (#1310).

### Fixed

- **`ai evals list` and `ai evals show` print notes, errors and names as written.** A note or case error holding square brackets, such as `[low]` or `[/dim]`, is escaped before it goes into the table, so it is no longer dropped or made `ai evals list` fail (#2857).
- **`aegis add worker` no longer warns `Template not found for: app/services/load_test.py`.** Legacy generated-only paths now live in `LEGACY_GENERATED_ONLY_FILES` in `aegis/core/components.py`, which `ManualUpdater.add_component` skips during adds and `tests/core/test_file_mapping_derivation.py` reads directly, while `aegis remove worker` still deletes `app/services/load_test.py` from older projects (#2943).
- **Saving a blog post in Overseer keeps multi-word tags intact.** `parse_tags` in `overseer_blog.py` now splits the editor's Tags field only on commas instead of spaces, matching how `tag_text` formats existing tags (#2808).
- **The generated README's Configuration section covers every env group, not just the database.** `fill_readme` in `aegis/core/catalog_docs.py` now reads the project's `.env.example` `# ====` headings and prints one line per env group of the installed specs — set variables first, then the commented-out ones marked optional — and the hand-typed database variables are gone from `README.md.jinja` (#2692).
- **Overseer's Redis page names the keys background jobs and API load tests write.** `job_store.py` and the API load test's `store.py` now declare their key families (`jobs:*`, `api_load_test:results:*`, `api_load_test:recent`) and are listed in `OWNERS`, so those keys no longer show as unclaimed (#2631).
- **A hearing server with no model ready is no longer offered for a call.** `cannot_run` now reads the hearing server via `hearing_server.read`, reporting when it is downloading its first model or holds no models while keeping servers that answer without a model list runnable (#2668).
- **`aegis update` no longer deletes plugin or custom Alembic revisions when no built-in service needs migrations.** `cleanup_components` now preserves `alembic/`, the migration tools, and the `add-model-and-migration` skill whenever `alembic/versions/` contains revision files, and template update renders keep those files so migration tools continue receiving updates (#2784).
- Generated README project trees now use the saved project slug even when the checkout or worktree has a different name.
- **Recording in Overseer's voice settings now sends the audio field the transcription route expects.** `AgentRoundTripMixin._transcribe_audio` now uploads `files={"audio": ...}` instead of `files={"file": ...}` to `/api/v1/ai/transcribe`, matching `transcribe_audio`.
- **Generated README project trees no longer list git-ignored folders.** `project_tree` in `aegis/core/catalog_docs.py` now checks `git check-ignore` against the project's `.gitignore` (while still rendering non-git directories).
- **The tracker finds a label however its words are joined.** Asked for "needs
  decision", the assistant's `tracker` tool, the items API and `tracker items
  --label` now find `needs-decision`: a space, a hyphen and an underscore count
  as the same. A label no item has is refused by the tool with the labels there
  are, in place of an empty list (#2793).
- **An import can change more than 32,000 transactions.** On SQLite, a CSV or QIF
  file that changed more than that many already in the ledger failed with "too
  many SQL variables", and nothing was imported (#2783).

## [0.24.0] - 2027-01-01

### Added

- **An app's own users can choose the voice they hear.** List the profile names
  they may pick in `AI_USER_VOICES`, and save a choice with `set_user_voice`.
  A signed-in user's spoken replies and live calls on the app's own chat page
  then speak in it, isolated per user; the install's voice, guests,
  Overseer's chat, the JSON API and the CLI are unchanged. A meeting on a
  local chain now speaks the active voice profile, as on the other engines. See
  [Voice](https://docs.aegis-stack.io/services/ai/voice/).
  Adds the `user_voice_choice` table: on an existing project, run
  `make migrate-fix`.
- **A meeting tile can show how people are moving through a set of steps.** A
  page can be a steps board: a bar per step, split into parts such as done,
  booked and not yet, with the count in each. The figures are sent to it, by
  `PUT /api/v1/meetings/pages/{id}/figures`, `meetings pages send`, or an agent
  with the `meeting_pages` tool, and a send during a call changes the tile. Every
  page, text and bugs too, now fills the tile, with less margin around it. See
  [A steps board](https://docs.aegis-stack.io/services/meetings/pages/#a-steps-board).
  Pages gain two columns: on an existing project, run `make migrate-fix`
  (#2760).
- **Logfire sampling, excluded routes, and auto-trace duration floor are now configurable.** Set `LOGFIRE_SAMPLE_RATE` (`0`–`1`, default `1.0`), `LOGFIRE_EXCLUDED_URLS` (default `/health/.*|/dashboard/.*`, empty excludes nothing), and `LOGFIRE_AUTO_TRACE_MIN_MS` (default `10`, `0` or more) without editing rendered middleware files.
- **Rebuild a stack from its saved `.copier-answers.yml`.** `aegis init NAME --from PATH` takes a `.copier-answers.yml` file or a project directory containing one and renders a fresh project with those answers, replacing only the project name and slug. Obsolete keys and private `_` keys are dropped, newly added template questions take their defaults, and any recorded plugins are listed as `aegis add <plugin>` commands.
- **An app's own users can choose the model that answers them.** List the ids
  they may pick in `AI_USER_MODELS`, and save a choice with `set_user_model`.
  A signed-in user's turns on the app's own chat page then run on it, and are
  priced at it. The install's model, guests and Overseer's chat are unchanged.
  See [the LLM catalog](https://docs.aegis-stack.io/services/ai/llm-catalog/).
- **GitHub says when something changes, in place of being asked.** Add a webhook
  to a repo and the tracker reads it within seconds of an issue, milestone or
  pull request changing there, and an open Tracker page shows it. One route,
  `POST /api/v1/webhooks/<source>`, takes events from any source: signed or
  refused, repeats dropped, the work queued. A service or plugin listens, or
  brings a source of its own, from an `event_hooks.py`. Set
  `GITHUB_WEBHOOK_SECRET`; see [Webhooks](https://docs.aegis-stack.io/components/backend/webhooks/).
  The tracker's sources gain two columns: on an existing project, run
  `make migrate-fix`.
- **A tracked repo is never read twice at once.** Asked while it is being read,
  it is read once more after, whichever process asks: the schedule, a webhook,
  Overseer, the CLI or the API (which answers 409).
- **Asked to leave a meeting, she leaves it.** Someone in the call says
  "Illiana, you can leave now", and she says goodbye and goes. She has the
  tool (`leave_meeting`) only when answering someone in a call; any tool can
  say which turns it is for (`register_tool(offered=)`).
- **A guide to contributing, coding agents included.** `CONTRIBUTING.md` says
  how to pick an issue, set up, test a template change and open the pull
  request. `SECURITY.md` says how to report a security hole privately.
- **What is said in a meeting goes where work is tracked.** With the meetings
  and tracker services, each meeting is sorted into epics and items: new ones,
  comments on those there, ones said to be finished, and ones nobody has
  mentioned in three meetings. Each is a card that cites the lines it came
  from, and nothing reaches GitHub until it is approved. In the meeting's
  Tracked tab, over the API and with `meetings tracked`.
- **Open a milestone, or close an item, from the app.** Two more changes the
  tracker can propose, everywhere the others are.
- **A change to tracked work is made where it is tracked.** Open an issue, move
  one to another milestone, edit a milestone or comment, from Overseer, the
  CLI, the API or by asking Illiana. Each is a card showing all of what will be
  sent, and nothing reaches GitHub until it is approved. An app with the
  tracker now has the approval queue whatever else it was built with, and the
  terminal has `changes list`, `show`, `approve` and `reject`.
- **The checkout return addresses and the reset and verification link lifetimes are on Overseer's Settings.** `PAYMENT_SUCCESS_URL` and `PAYMENT_CANCEL_URL` show on the Payment page, and `PASSWORD_RESET_EXPIRE_MINUTES` and `EMAIL_VERIFICATION_EXPIRE_HOURS` on the Auth page, where they can be saved like the other limits. Defaults are unchanged, and the two link lifetimes now refuse zero or less.
- **The tracker has a page in Overseer.** Services > Tracker shows each GitHub
  repo with its last sync and, where that failed, why; adds, syncs and removes
  one; shows how far along each milestone is and when it is due; and searches
  the items, a milestone's own included. The API and the CLI gain the same:
  `GET /api/v1/tracker/counts` and `tracker counts`, one item by its number
  (`?number=`, `tracker item`), and an `offset` past the first items.
- **A thing's routes are tested from its facts.** A test class says where it
  is, what it needs, what it may take and what it refuses, and inherits what it
  has routes for: `Creates`, `Reads`, `Lists`, `Updates`, `Deletes`, `Acts`
  (`tests/_crud.py`, with a database). They hold the tests: what was sent
  reads back, a filter and a page show what they should, an update changes what
  it says and no more, an action does what it says, what is deleted is gone, a
  bad body is refused, and
  nobody signed out or signed in as someone else gets to yours. Finance's
  accounts, bills, goals, envelopes, payees and categories, meeting pages and
  runner tokens are tested as what is created so far.
  Overseer's **Tests** page counts the tests a class takes from its base, and
  lists them. `patterns check --strict` refuses a new POST that answers 201
  with no `Creates` class for its path, so a project's CI blocks one where
  `ILLIANA_BLOCKS` is set. The ones a project already has are known debt; a
  service added later may bring some of its own. `<project> patterns` and
  Overseer's **Patterns** page say which rules block new breaches; they were
  shown as advisory.
- **So are a service's reads, and work that runs again.** `Finds` and `Reruns`
  (`tests/_services.py`, with a database): a read finds what is its
  owner's (or a budget's, a month's), nothing else's and none deleted; a job, a sync or an import run twice changes
  nothing the second time.
- **A read of a table that keeps its deleted rows cannot forget to leave them
  out, or whose rows it wants.** Such a table inherits `SoftDeletes`, and a
  query of one starts from `live(Table, owner_user_id)`, or takes
  `live_filters(Table, owner_user_id)` for a column or a total. A new **Query**
  pattern reads the app for the ones that do not, and `patterns check --strict`
  refuses a new one; those a project already has are known debt.
- **An async function that waits on a model or a provider with a database
  transaction open is found.** A new **Session** pattern follows the app's calls from
  function to function and flags the ones that query, then wait on something
  outside (a model, Stripe, Plaid, an email, a bucket) before `release_lock` or
  a commit: on SQLite every other write waits as long. Work started as a task,
  and objects with no type hint, are not followed. `patterns check --strict`
  refuses a new one; those a project already has are known debt.
- Choose a single finance provider with `aegis init my-app --services "finance[plaid]"`
  or `"finance[snaptrade]"`; `aegis add-service` takes the same brackets. Plain
  `finance` still enables both.
- **Every CLI command is tested to answer `--help`,** a new one as it is added.
- **A project's own tests are written that way too,** a fifth fewer of them with
  none flagged as weak: repeats became one table, routes and reads come from
  the shared classes, and what a test needs is set up in one place.
- **Weak tests are flagged.** A **Test** pattern reads a project's own tests
  and says which repeat another (the same call, or a table written out as
  tests) and which pass whether or not the code works (either outcome taken,
  any of several words, input read back, a constant equal to itself, a mocked
  Redis). In `<project> patterns` and `patterns check`, and on Overseer's
  **Tests** page: each part of the app with its tests, opening to the weak
  ones, each linked to its line. Illiana and MCP clients read the same: a
  part's under `tests` in its `ontology` answer, every part's counts as the
  `system.tests` aggregate. Advice only: it never holds a change.
  `make weak-tests` reads this repository's suite by the same rules.
- **What a new rule finds can be recorded as known debt.**
  `.patterns-baseline.json` now says which rules it was checked against. What a
  rule it was not checked against finds holds no change (an enforced one's
  still does), and `patterns check --update` takes it in, so an upgrade that
  adds a rule neither blocks nor flags old code on every change.
- **`make missed-breaks` breaks Aegis's own code in small random ways and lists
  the breaks no test notices.** `scripts/break_code.py` does the same to a
  generated project. Same seed, same breaks, so two runs compare.
- **A page can lay its tabs out its own way** (#1952), as cards for example.
  `tab_button` is one tab with the look you give it, and `tab_panel` takes
  `classes`. `tabbed` looks as it did.

### Changed

- **A generated README opens with what the app has.** "An Aegis Stack
  application with the Blog and Finance services, on FastAPI with a worker and
  PostgreSQL." in place of one sentence that was the same for every stack, and
  it follows `aegis add`. A description you typed yourself is printed as it is,
  and a README from an earlier version keeps its own.
- **A meeting that did not go to plan says how.** One the bot never got into is
  Missed, one the app stopped or the computer slept through is Cut off, and
  Failed, in red, is only for something that broke. The reason says how long it
  was held up, where it was, and a call cut off by a sleep no longer counts the
  sleep in its length. Held up past the meeting's end on its calendar, the bot
  does not knock.
- **Open pages are told when something changes.** A meeting under way, a guide
  or a series being written, and the new-server form asked again every few
  seconds from the browser; a run's drawer and the meetings list were read
  again every few seconds on the server. Each is now told over SSE as it is
  saved, whichever process saved it. Any code can do the same:
  `announce(name)` after a commit (`app.core.series_changes`), and `followed`,
  `until_done` or `rings` on the page. See Live updates in the docs.
- **Insights dates name the year when it is not this one.** The stars and
  activity views use the shared `short_date`, so a date reads "Apr 5", or
  "Apr 5, 2025" for an earlier year (#1597).
- **`change_queue.list_changes` takes `change_type` and `unbatched` instead of
  `kind`.** Callers can filter by `change_type` alone or combine it with
  `unbatched=True` (as `waiting_cards` / `_waiting_of` do) (#2438).
- **The query gate reports loops, not queries that happen to repeat.** Generated
  projects move to queryspy 0.11. Two requests in turn, or two calls on two lines
  of a service, no longer read as an N+1, so a test that opens a page twice needs
  no `allow_n_plus_one` mark; a loop, in the test or in the code it calls, is
  still reported. The shipped baseline goes from 480 entries to 191, recorded
  again on every database stack. The `everything`
  stack also carries object storage and voice now: some queries repeat only
  where those meet other services, and no stack built the two together.
- **A generated README credits Aegis Stack with a badge.** One "Powered by Aegis
  Stack" badge, linked to https://aegis-stack.io, replaces the "Generated with"
  line at the end. Delete the line if you do not want it (#2599).

### Fixed

- **MCP `run_code` now includes the applicable sandbox rules in its tool description.** Shared `SANDBOX_RULES` in `code_mode.py` is split so MCP clients receive the Monty rules without the chat-only persistent-variable and `draw_card` rules (#2657).
- Overseer sidebar health dots continue updating after their first status change.
- Generated READMEs now build the project structure from folders on disk and refresh it when the stack changes.
- Closing an Overseer drawer now cleans up its live stream immediately.

- The inference overview and `inference status` show download progress while
  the hearing server fetches its first model at startup.

- Meeting briefs and series themes now use the day the bot joined, as Runner
  does. If the bot never joined, they keep the day it was asked to join.

- **A generated README says where the worker, scheduler and blog are.** The
  worker's tasks are under `app/components/worker/tasks`, the scheduler runs
  as its own service, and posts are read at `/api/v1/blog/posts`. It named a
  folder and a page that do not exist, and gave the worker the scheduler's
  `tasks` commands (#2615).
- **The health routes say which build answered.** `/health/detailed` and
  `/health/dashboard` always gave `version` "0.1.0" and the project name from
  the day it was generated. They now give the app's own name and its
  `BUILD_ID`, "dev" where nothing was deployed (#2611).
- **A revision that adds an index or changes a column type can be recognized
  as already applied.** Startup could prove a table, a column, a missing
  column, a foreign key, or a row. An index, a column type, or a dropped
  table stayed unproven, so the revision replayed over a schema that already
  had it (#2714).
- **The Meetings page no longer puts its list below a whole month.** Under the
  send form, the calendar and the meetings the bot was sent to are now a tab
  each: Calendar, shown first, and Activity (#2674).
- **`aegis add` checks `scheduler[...]` and `worker[...]` against the same
  backend choices as `aegis init`.** Invalid backends like `scheduler[bogus]`
  and `worker[bogus]` are now refused with `aegis init`'s message before
  anything is printed as added or written, and `--backend` is checked against
  the same choices (#2707).
- **`aegis add` refuses an option a component does not take.** `redis[foo]` and
  `database[bogus]` added the component as if the brackets were not there. They
  are now refused with the reason `aegis init` gives.
- **The assistant's scripts read a field that may be None.** The sandbox rules
  now say to use `or` with an empty value, as a `.get` default does not cover
  None and such a script was refused before it ran (#2658).
- **A finance import says how many rows it read, added, edited and skipped.**
  The import used to finish with nothing in the log. It now logs
  `finance.import.started`, `finance.import.planned` and
  `finance.import.finished` with those counts. A preview logs none of them,
  and the log leaves out payees, memos, amounts, account names and file
  names (#2697).
- **A finance import no longer loads an account's whole history.** Finding
  duplicates reads only the columns it compares, and only the transactions the
  file edits are loaded in full. What an import adds, edits and skips is
  unchanged (#2698).
- **A meeting question answered in the app now records what the answer cost**,
  so Overseer's Runner page shows it and counts it in the 7-day figure. An
  action of your own that runs in the app now returns `AppAnswer` (from
  `domains.actions.registry`) in place of a string.
- **A paused scheduled job stays on Overseer and the dashboard.** A stored
  job with no next run was counted as paused and then left out of the job
  list, so it could not be opened or run. It now shows as Paused, with no
  next run, after the active jobs (#2686). `health status --detailed` says so
  too.
- **A failed API request says what failed even when the error has no
  message** (#2713). `APIClient` logs `repr(e)` instead of `str(e)` on
  failure and timeout lines, so a silent `httpx.ReadTimeout("")` always
  names the exception type.
- Overseer shows Valkey's name and version on the Clients tile and Version row (#2621).
- **A hearing server error says why instead of only "speaches stopped".**
  `ServerSTTProvider.transcribe` now raises `SpeechServerError` naming the
  hearing server and a one-line reason from the response body (capped at 200
  characters, falling back to the HTTP status code) whenever the server answers
  with an error status, while keeping model-download notices ahead of the body
  (#2665).
- **A call on separate hearing, thinking and speaking models answers at the
  agent's temperature.** Only the reply cap was sent, so the same agent answered
  at its own temperature typed and at the model's default on a call (#2620).
- **A cleared number on Overseer's agent or memory form saves its default.**
  Clearing Priority or Token estimate on a context module, or Temperature or
  Max tokens on an agent, saved a 500 or was refused; a blank now saves the
  field's default, and Priority and Token estimate show "Default" as the
  agents' two numbers do. A stored 0 is shown as 0, not as a blank.
- **A project is created, migrated and served on Windows.** `aegis init` asks
  its questions as plain prompts there, where the full-screen setup crashed,
  and no longer stops on a character a pipe cannot carry. The new project's
  migrations are applied: the scratch database they are written from was still
  open when it was deleted. `make serve` (`uv run poe serve`) finds a free
  port: a connection slow to be refused was read as a port in use. `init
  --force` replaces a project that has a git history, and shell scripts keep
  the line endings their containers need. CI now creates a project on Windows.
- **`aegis init` refuses mismatched AI storage and database engines.** A
  persistent AI backend (sqlite or postgres) keeps its rows in the stack's
  one database, so `database[postgres]` beside `ai[sqlite]` is now refused
  with a message naming both engines, and `ai[postgres]` beside
  `database[neon]` is accepted (neon is postgres). Services that bring
  different databases, such as `ai[sqlite],auth[postgres]`, are refused by
  the same rule.
- **Stacks without migrations no longer ship unimportable `app/cli/migrate_*.py` tools.** `aegis init` removes all eight migration CLI tools alongside `alembic/` when nothing migrates, `aegis add` leaves them out until `alembic/` exists and bootstraps them with the first migration-bearing part, and generated `tests/test_every_module_imports.py` no longer needs a `SKIPPED` workaround (#1448).
- **`init --blueprint` builds the blueprint in every terminal.** With `--quick`,
  or where the full-screen setup cannot open, it was dropped without a word and
  every question asked.
- **`aegis add "database[postgres]"` and `"database[neon]"` honour the requested
  database engine and provider** (#2605). `aegis add` now reads bracket options
  on `database[...]`, sets `database_engine` (and `postgres_provider: neon` for
  `database[neon]`), propagates the engine to a co-added `scheduler`, and
  refuses mismatched `scheduler[...],database[...]` combinations with
  `add.scheduler_db_engine_mismatch`.
- **Guest sign-in's human check waits for its token and renders again after an
  htmx swap** (#2441). `humanCheck` now loads Turnstile with
  `?render=explicit` from a shared promise and renders each widget from its
  data attributes, disables the form's submit buttons until the callback fires
  (and again on expiry or error), and enables them while clearing the promise
  if the script fails to load so the server's refusal answers instead of a dead
  button. `turnstile.passed` logs a warning with `"no token sent"` or
  Cloudflare's `error-codes`, and the `guest_human` message asks the visitor to
  try again instead of judging them.
- **File icons are easy to see in Overseer's light theme** (#1900). Icons drawn
  for a dark background, such as Jinja's and Vercel's, were pale on a light
  page. Where the icon set has a light version, it is shown.
- **An AI project without voice no longer lists commands that crash** (#2525).
  `ai speak`, `record`, `transcribe`, `voice`, `stt-status` and `tts-status`
  were in its `ai --help`, and each stopped on an import. They come with
  `ai[voice]` now, and every name a command imports is checked.
- **`deploy drill-check` is listed only where it can run** (#2525). A project
  with deploy and a database but no scheduler has no off-site copy to check,
  and the command stopped on an import.
- **The terminal prints what was stored, `:x:` included** (#2525). A name or a
  message holding such a code came out as an emoji.
- **A TaskIQ or Dramatiq worker sends its traces to Logfire** (#2574). Only
  arq's did. All three now start through `app/entrypoints/worker.py`, which
  sets up tracing in each worker process before the queue is imported.
- **An item opens from a filtered list in Overseer.** On Tracker's Items, with a
  search or a filter set, the address got a second `?` and the item never opened.
- **A live call past its vendor time limit reopens instead of ending** (#2416).
  When a provider closes a session on its time limit (`session_expired` /
  `live_session_expired`), `drive` now reports `expired` instead of `error`
  and both `live_voice` and the chat call socket open a new session on the same
  conversation with the same instructions (without re-sending `ready` or the
  opening greeting on a phone call). Repeated immediate expiries stop after
  three reopens, and non-limit errors still end the call as before.
- **A scheduled job whose code is gone is written to a file before it is
  deleted** (#2524). The scheduler promises that at start, but an earlier step
  had already deleted the ones it could not load, so those were never in the
  file. That step is gone. Where the file cannot be written the jobs are logged
  whole, as an error; that was a debug line.
- **A tab open across a webserver restart reloads once** (#2524). It kept the
  old process's id, so Overseer reloaded it again each time its connection
  dropped and came back.
- **A meeting's notes appear by themselves when the bot runs on the worker.**
  Its page stopped following the moment the bot left, before they were written.
- **Every subscription Stripe charges for is listed, and can be canceled**
  (#2503). One bought by a guest or from an Overseer checkout link was dropped,
  as was a customer's second active plan, though Stripe charged for both. Each
  is kept now, so deleting a user waits for every plan of theirs that renews.
  A plan that starts after its user deleted their account says so in the list,
  for an admin to cancel. `payment subscriptions` and `payment cancel` do the
  same in the terminal. News of a new plan that Stripe delivers late no longer
  overwrites what it said since. One dropped before is picked up the next time
  Stripe sends news of it, such as its renewal. The index that allowed one
  active plan per customer is gone (revision `payment_every_plan`): run
  `make migrate` after `aegis update`.
- **`payment e2e` runs.** It called a method the service does not have, and
  stopped before its first step. `--skip-existing` is gone with that step: the
  test no longer needs a user with no plan.
- **`aegis update` no longer calls settings removed that are still there**
  (#2523). It read only the fields written in `Settings` itself, so a key it
  inherits, such as `BROWSER_URL`, was reported as one that stops the app at
  its next start.
- **`.env.example` names `REDIS_URL` only in a project with Redis** (#2523).
  One with the cache in memory was given it too, and an app refuses a setting
  it does not declare. `.env.deploy.example` left it out of a project that has
  Redis.
- **A generated README says what to do first with each service** (#2523). The
  services had the steps, and nothing printed them.
- **The API load testing page names your project's own command** (#2523), not
  `my-app`.
- **A corrupt `.copier-answers.yml` no longer turns off the version check without a word** (#2545). `aegis add` and its siblings now warn that the version could not be checked, and still go on. A missing answers file, or one with no recorded version, stays quiet.
- **`make worker-test` works on Python 3.14 in an arq project.** It ran arq's
  own CLI, which finds no event loop there and exits with an error, the job
  left in the queue. It runs the entrypoint the containers use, which takes
  `--burst`.
- **Overseer > Code highlights files off the event loop and shows huge or
  minified files plain** (#1899). Opening a source file now runs Pygments in a
  worker thread so concurrent requests never stall behind it. Files past 2,500
  lines or with any line past 2,000 characters render unhighlighted — still
  numbered with `#L-<n>` anchors and escaped HTML — with the caption explaining
  why.
- **Hard-deleting a user clears their finance, insights, change-queue and MCP
  token rows** (#2502). `DELETE /api/v1/auth/users/{user_id}?hard=true` failed
  with a foreign-key `IntegrityError` when the user owned rows in those tables.
  Each service now deletes the user's rows in `user_hooks.forget_user` (never
  re-pointing finance rows to `NULL`, which belongs to a standalone install),
  and `hard_delete_user` / `why_kept` also discover `user_hooks.py` on
  components so MCP tokens are purged too. Their banks are then closed at
  Plaid or SnapTrade, whose tokens go with the rows. Soft deletes leave all of these
  untouched.
- **A generated project's tests that need a browser, Redis or PostgreSQL run,
  every night** (#2521). They skipped everywhere, CI included, so nineteen had
  broken unseen: meeting search on PostgreSQL and the live Errors page. A
  workflow of their own gives them all three and fails on a skip, and Aegis's
  own PostgreSQL tests fail where a run says there is a database and none
  answers. The documented command for the Docker error-tracking test now runs
  all of its file.
- **A filter on the Errors page does not change which error an issue shows**
  (#2521). Of two at the same moment, the whole list always showed the same
  one and a filtered list showed either.
- **A rollback of a PostgreSQL stack restores its database** (#2509). Since
  0.16.0 any rollback to a backup without a SQLite snapshot, the automatic one
  after a failed health check too, stopped the services, failed and left them
  stopped; and the PostgreSQL dump never reached the database. The dump is now
  restored whole or not at all, into a new database that takes the live one's
  place, before the stored files are. The services start again whichever step
  fails. A dump that fails leaves no file for a later rollback to use, and a
  rollback to a backup with no dump says the database stays as it is.
- **Restoring a PostgreSQL backup from the app works, and is all or nothing**
  (#2510). The app's PostgreSQL 17 client sets a timeout the stack's PostgreSQL
  16 does not know, so every restore was reported failed, and one over a table
  added since left the data half restored. It now empties the database and loads
  the backup in one transaction, an older `.sql` backup too, and stops when its
  safety backup fails instead of going on with no way back.
- **`make migrate-fix` finds what is missing in a PostgreSQL schema** (#2511).
  Tables and columns outside `public` were left out and the schema called up to
  date. It now writes its revision as every other is written, so a column keeps
  its length and precision, and a required text column no longer breaks it.
- **Migrations run with a percent-encoded database password** (#2512).
- **Storage on S3 tells a refused request from a missing file** (#2513). A
  delete that was refused read as done, and left the bytes with nothing naming
  them; it is now tried again at the next purge.
- **`aegis plugins update` says when a plugin's migration is held** (#2514) by
  merge conflicts, and how to finish. It counted the plugin as updated. `aegis
  add` stops at a plugin's dependency held the same way.
- **`aegis add`, `aegis remove`, `aegis remove-service` and `aegis plugins
  update` refuse to start while the running stack holds the SQLite file**
  (#2515), as `add-service` does, when what they change has a migration. They
  wrote every file first.
- **A path value with `?`, `#` or `%` in it reaches the route** (#2516), in a
  request sent from Overseer, in a load test and in `bench`. `{name:path}`
  parameters take their value too.
- **`agents show`, `agents test` and `context-modules show` print stored text as
  it is** (#2517). Square brackets were read as markup: words went missing, or
  the command failed.
- **An upload that is still being written is waited for** (#2518), in documents,
  chat and agent pictures, as finance's import did, until every byte is there:
  one that stalls is reported, never kept cut short.
- **A meeting page's title is taken by any page it can be shown beside** (#2519),
  whichever was made first. Of two that already share one, your own is shown.
- **A context window of 1,500,000 tokens reads `1.5M`** (#2520), not `2M`,
  and in the model catalog too.
- **Copier is no longer held at a version with a known security problem.** It
  was, because a newer one put a project's `.copier-answers.yml` outside the
  project, and an update then recorded a temporary folder as the project's
  template. Aegis now says where that file goes and keeps it through an update,
  so 9.15.2 and later work.
- **What broke in the knowledge base is no longer told to the caller.** The
  `/rag` API answered with the error's own words, which can name the server's
  files and hosts. It now says what failed; the reason is in the log.
- **The meeting bot takes only Google's own cookies for a Google sign-in.** One
  from `notgoogle.com` passed.
- **The payment API asks who is calling.** With the auth service, any caller
  could list every payment, refund one, or cancel or change anyone's plan. Now
  a signed-in user reads and changes only their own, an admin everyone's, and
  a refund, the status and the revenue are an admin's. Existing callers of
  these routes need a token. A customer changing plan cannot ask not to be
  billed for it. A bad Stripe key answers 502, not 401, and refunding what is
  already refunded in full 409, not 500. A checkout, the
  catalog and Stripe's webhook are as they were. Without auth, a refund, a
  cancel and a plan change are made only on the local dev build.
- **The Flet dashboard is for admins only, as Overseer is.** With auth, any
  signed-in account could open it and read every service's data, customers'
  emails and payments included. Anyone else now sees why, and how an admin is
  made. `GET /auth/me` says whether you are one (`is_admin`). The routes behind
  it ask the same: request metrics, traffic, worker tasks, their history and
  live events, scheduled jobs, the list of background jobs, pasted images,
  voice previews, sending email and SMS, switching the model, and every user and
  organization. On basic auth any signed-in account could use them, deleting
  users included; the worker's live events, its tasks on TaskIQ and Dramatiq,
  the jobs list, pastes and voice previews asked nobody; with roles, an admin
  by `ADMIN_USER_EMAILS` alone was refused.
- **The worker's live events are at `/api/v1/events/worker/stream`,** with the
  rest of the API. They were at `/events/worker/stream`, which is gone: the
  dashboard follows, a client of your own has to.
- **The API docs say a voice preview is audio.** They said JSON.
- **An address in `ADMIN_USER_EMAILS` counts once it is verified,** at every
  auth level. Whoever signed up with one that had no account yet was an admin.
  If this shuts you out, run
  `<project> auth promote-user --email you@example.com` on the server; basic
  auth has the command now too. An account made with `auth create-user` or
  `auth create-test-user` starts verified. On basic auth one made by signing up
  no longer does; those made before this still count as verified, so check who
  has an address before you add it to the list.
- **Signing in with GitHub or Google takes an unverified account over.** It
  links to the account with that address, and whoever signed up with it kept
  their password, though they never proved it theirs. Now the password,
  sessions and tokens from before that end. A password tried on an account
  without one is refused, not a 500. A load test
  no longer verifies an account it did not make, and an address GitHub has not
  verified is not taken as someone's.
- **The dev stack's runner no longer mounts your whole home folder.** Docker
  followed every file change in it, and on a Mac the system's file-event
  service could take all the memory. It now sees its repository, that one's
  worktrees, `~/.claude` and your git settings; name any other folder the
  agent should read in `RUNNER_FOLDERS` (`.env.runner`).
- **A run no longer makes git forget worktrees the runner cannot see.** It
  pruned the repository's worktrees first; now only its own, deleted by hand,
  is made again. A repository that is not there is said, not taken for a bad
  branch name.
- **A question in a meeting is put to her once, however often Meet draws its
  caption again.** Captions laid out again more than three seconds after they
  were said were taken as said again: a second line in the transcript, and
  her answer asked again.
- **A clone of this repository installs on Python 3.14.** `uv.lock` held
  versions of `pydantic-core`, `pyyaml` and `markupsafe` with no 3.14 wheel, so
  `make install` built them from source and failed.
- **An OFX or QFX statement with no transactions in it imports as empty,**
  rather than failing; and finance projects type-check with ofxtools 1.5.
- **A bank account you deleted stays deleted when its bank syncs again**
  (#2493). Both the Plaid and the SnapTrade sync took it for a bank linked
  again and brought it back, balance and all. They now leave out a deleted
  account whose connection is still there, and store nothing for it. Linking a
  disconnected bank again still brings its accounts back, in place.
- **Deleting or replacing one half of a transfer undoes the transfer so the
  surviving half returns to reports and can pair again** (#2495). A shared
  `release_transfers` helper (`app/services/finance/domains/ledger/transfers.py`)
  unflags both legs (including `excluded_from_reports`) and removes the
  `finance_transfer` row across `soft_delete_transactions`, Plaid's pending-to-posted
  collapse and `removed[]` tombstoning, and demo clear, while preserving and
  repointing user-rejected pairings so replaced pending rows are not suggested
  again.
- **Payment emails are sent.** Receipts, failed payments, trial reminders and
  plan changes all failed quietly: their templates were looked for in a folder
  that is not there.
- **Cancelling a subscription cancels it at Stripe.** Only the project's own row
  said so, and Stripe went on charging. Where Stripe refuses, the route answers
  in its words, as the other payment routes do. A provider of your own needs a
  `cancel_subscription`.
- **Changing a plan no longer holds the database while Stripe answers.** On
  SQLite every other write waited as long.
- **An invoice paid on the second try counts as paid.** The failed first try was
  kept, so its money was in no total and could not be refunded. It counts on
  the day it was paid.
- **Auth's health check reads `JWT_ALGORITHM`,** so an algorithm it does not
  support is reported.
- **`dns set` says "reused" for a record that was there already.**
- **A user with a plan that still renews cannot be deleted until it is
  canceled.** The account went and Stripe kept charging. The API answers 409
  and Overseer's delete dialog says which plan and when it renews. Overseer now
  offers a cancel on trials, past-due and unpaid plans too, not only active
  ones. A service of your own can keep a user the same way, with `keeps_user`
  in its `user_hooks.py`.
- **What a signed-in user buys is theirs.** `POST /payment/checkout` did not
  say who was buying, so their plan was never stored, and nobody could see or
  cancel it here. Plans bought before this are still not linked.
- **A plan that already ended at Stripe can be canceled here.** Where the event
  saying so was missed, the cancel was refused and the plan showed as renewing
  for ever.
- **A user who has paid can be deleted for good.** The database refused while
  they had a payment customer. What they paid stays, no longer linked to them.
- **The status of a task nobody queued is a 404,** not a 500 (arq).
- **Overseer says why a load test did not start when Redis is not there,**
  rather than failing.
- **A cancelled `ai record` exits as cancelled, not failed,** and `ai
  transcribe`, `ai voice`, `load-test results` and `auth create-test-user` give
  one error, not a second one below it.
- **A queue of the project's own has its status in the user's language.**
- **The first person to sign up is the admin with finance on too.** In a stack
  with roles and finance, the placeholder that owns finance rows was counted as
  the first user, so nobody was made admin.
- **A joint bank account stays with each of its owners.** Where the bank gives
  both the same id for it, the second one's sync moved the first one's account
  to their own connection.
- **What was deleted is left out of what still counted it.** A deleted bill
  payment no longer marks its bill as a transfer or a card payment, holds a card
  as settled in the forecast, or keeps the real payment out of its month. A
  deleted user is not in an organization's member list or the auth card's
  counts, is not the other owner or member who keeps an organization going,
  cannot be handed an organization, and gets no more payment emails. A deleted
  holding or trade is not in net worth, a deleted organization is not in the
  list of memberships, a deleted document is not read in chat or Overseer, a
  deleted research item is not in the total, and an agent's call for an admin
  who was deleted or deactivated is no longer an admin's.
- **A runner's token stops working when its owner is deleted or deactivated,**
  as their agents' tokens did.
- **A payment route answers when Stripe does not.** Stripe down, or asked too
  often, is a 502 in its words, and the catalog says why it is refused; both
  were a 500. Overseer's checkout page says why too.
- **A number or a word in another alphabet said back to Illiana in a call is
  heard.** Either counted as nothing said.
- **An update to an annotated tag records the commit it names.** The project
  kept the id of the tag itself, which is no commit.
- **A command that stops says why once.** `add`, `remove`, `add-service`,
  `remove-service` and `update` added a line such as "Component validation
  failed: 1" below the reason, and `aegis add runner` listed the backend, which
  every project has, as added.
- **`aegis plugins info` shows how each option is chosen,** `[single]` or
  `[flag]`, and `aegis --help` names every component: the brackets were read as
  markup, and the list was old.
- **An answer to a question page on the meeting tile leaves nothing behind**
  (#2443). Each one kept a conversation, its messages and its card for good,
  up to 60 an hour in a call; they now go once the card is pictured, or the
  answer fails or is cancelled. What the turns cost is kept. Deleting any
  conversation now deletes the cards drawn in it.
- **Spreadsheet export keeps comma-formatted numbers like `-1,234` intact and
  ships the formula rule once on `rows.js`** (#2437). `app.core.untrusted.FORMULA`
  recognizes thousands-separated numbers, `layouts/overseer.html` sets
  `data-formula` once on the `rows.js` `<script>` tag instead of repeating it on
  every export button, and `partials/chat/run.html` drops the unused `data-run`
  attribute.
- **A refund finishes when payments have no sign-in.** With a customer that
  names a user but keeps no email of its own, the refund went through at Stripe
  and then failed here, looking for a user table the project does not have.
- **A voice stack passes its own pattern check** (#2436). A clip's reference
  takes its session and hands back a model, and the two routes that make a
  voice profile have their `Creates` tests. A function that has to start its
  own unit of work says so with `@unit_of_work` (`app/core/units.py`).
- **A new project's CI installs and lints on the first commit** (#2414). The
  lock written at generation could pin a release that had no Linux wheel yet, so
  `uv sync` failed on every runner; `pyproject.toml` now tells uv that Linux
  x86_64 is required, and it takes the newest release that has one. Formatting
  the generated code no longer goes through `make`, which Windows does not have:
  without it the code stayed as rendered, with some 600 lint findings.
- **A voice that writes British English says dollar amounts in dollars, in
  words.** `_WORDING` now spells out the dollar rule without digits, and a
  migration updates unedited `voice_writes` rows while keeping rows somebody
  edited (#2467).
- **Only an organization's owner can make another.** Adding a member, in bulk or
  alone, and changing a role now stop at the caller's own role, as invites did,
  and nobody changes the role of a member above them. A last owner's changes
  only by transferring the ownership. A pending invite is good only while its
  sender could still send it.
- **Disconnecting a SnapTrade brokerage revokes it at SnapTrade.** The call it
  made is in no version of SnapTrade's package a project can have, so it failed
  once the brokerage was gone here, and SnapTrade kept the connection. One
  disconnected before this is still to be removed in SnapTrade's dashboard.
- **Another owner's bill no longer hides a budget suggestion of yours,** nor
  does their spending in a shared category say whether yours is a habit.
- **A bank descriptor that was given two payees stays unsettled** when the
  second is given again: it was filed under that one from then on.
- **`payment e2e` says it needs the auth service in a project without it,**
  rather than ending in a traceback.
- **A finance route takes only your own rows.** A budget line, a bill, a split,
  a payee's category, a merge, a tag, an investment preview and others took the
  id of someone else's category, account or payee and used it, or showed its
  name. The service checks each now, so the command line's imports and the
  agents' approval cards do too; a route answers 404.
- **More bad values are refused rather than failing as a server error.** A blog
  import that cannot be read answers 400, and one told to fail on a taken
  address 409; a member who has no account 404; a statement file with no
  header or a bad number, a blank name, and a project named nothing 422.
  `blog import` names the file it cannot read.
- **A blog post whose tags fail to import is not left half imported.**
- **An invite can be accepted by someone added by hand since.** They keep the
  role they have.
- **A goal's progress counts its own project's figures.** With projects per
  person it counted everyone's. A 14-day record is compared to the last one,
  not to the "14" in its own label, and its card shows its own figure.
- **Overseer's map opens in a project with a finding in no part.** It failed
  as a server error.
- **The AI service switched off is shown as switched off.** Its health check
  failed instead. The scheduler lists the task that runs next first.
- **A re-imported row takes a category that is new.** One the row had none of,
  and the project did not have yet, was left out.
- **Bad values that were taken, or failed as a server error, are refused.** An
  unknown role for a new member, a group of payments named nothing, a payee
  renamed to one there already is, and a bill added or renamed to one its
  account already has answered 500; an invite went to an address that is not
  one; a holding or a security took a blank ticker, and a bill a blank name;
  renaming a payee or a bill to a blank answered as if it had been done.
- **A deleted bill, or a payee merged into another, can no longer be edited.**
  Its id still answered after it was gone from the list. The name of a deleted
  bill can be used again on its account. A payment's match to one, waiting for
  approval, says the bill is missing rather than failing once approved.
- **Fixing one function no longer lets a new breach through beside it.**
  `patterns check` took the new one in the same file for the old one renamed.
- **A project's tests ignore provider keys in the developer's `.env` or shell.**
  `tests/conftest.py` clears AI and speech provider API keys before `settings`
  loads, so a local `GOOGLE_API_KEY` (or other provider key) no longer leaks
  into tests and triggers offline-guard errors (#2450).
- **A project's tests pass with `AUTH_ENABLED=false` in its `.env`.** They read
  the setting, so every test of whose rows are whose failed there.
- **Going back from a full-screen call shows the call.** "Back to the chat"
  showed the page as it was before the call, its turns and charts nowhere. A
  turn sent just after hanging up is no longer wiped by the thread reloading.
- **A bar too small to see is named, not drawn as an empty column.** Under a
  fiftieth of the tallest, it is under the chart's title with its figure; a
  date keeps its place however small.
- **A monthly chart's axis reads "Oct", not "2026-10".**
- **What waits for approval no longer takes a line over every conversation.**
  It is an **Approvals** button in the chat's header, opening in the side
  drawer. An app's own chat page shows it by passing
  `chat_surface.approvals_url(mount)` to `chat_toolbar`.
- **Escape, or a click beside it, closes a drawer or dialog alone**, not the
  side chat it was opened from; and a batch decided with some of it skipped
  no longer holds the drawer open as unsaved.
- **A page opens at its top in an app shell that scrolls inside
  `#app-content`**, not where the last page was left.
- **`ai[langchain,voice]` with a database starts again.** It shipped the live
  call's path, which imports `pydantic_ai`, a package a LangChain project does
  not install. With the htmx frontend the app did not start; without it, the
  project's own tests failed. A live call is a Pydantic AI session, so on
  LangChain its files stay out and the chat shows no phone. Speech,
  transcription and voice profiles stay, and a voice is no longer refused
  there for not being one the default call engine speaks.
- **The microphone says why it could not hear you.** A hearing server still
  downloading its model, or one whose address is not set, answered only
  "Transcription failed", though the app knew. `/ai/transcribe` now says so, and
  so do the microphone in chat and Overseer's Voice page, which use it. Any other
  failure's text still goes only to the log (#2619).
- **A hearing server that is not running says so.** The microphone answered
  "Transcription failed", and a call said it had stopped. Both now say where no
  hearing server answered and to check `HEARING_BASE_URL`, as the speaking side
  does.
- **The voice dialog links to the microphone's settings where a chat takes no
  calls.** How a reply is heard and what plays while it works were behind Call
  settings, shown only with calls.
- **The image of an `ai[voice]` project with no database builds.** Its
  Dockerfile fetched the models a live call hears with, through a module that
  project does not have.
- **The terminal chat opens in a LangChain project.** It asked for the
  Pydantic AI agent, which that project does not have.
- **An answer written beside the last tool call on a call is no longer lost
  when the next reply says nothing.** Words dropped beside a tool call are
  held until the next reply; if that reply has no words and calls no tool,
  they are cleaned like any answer, said, and kept in history. A reply with
  words drops them, another tool call replaces them, and they are forgotten
  when the caller speaks over her or asks something new (#2671).
- **A caller who answers a live call in digits or another alphabet is
  answered.** "42." and "Да." were taken for a sound of thinking.
- **A scheduled job's next run, days and timezone read right.** A run ahead in
  a timezone west of UTC read "Past due", a weekly job read "Daily", and the
  time said UTC whatever `SCHEDULER_TIMEZONE` is.
- **A duration never reads "60.0s" or "1m 60s".**
- **Logs keeps the line after a warning's source line.** It was folded into
  the warning.
- **Code finds a name spelled in its own keyword**, such as the `f` of
  `def f`.
- **Illiana's review comment keeps every earlier review whole, and is always
  posted.** From a pull request's third push on, an earlier review lost what
  came after its first folded section and left its folds open, which hid the
  reviews under it; a comment already in that state is put right on the next
  push. A long earlier review, or a change that touches a great many parts,
  could take the comment past GitHub's limit, so nothing was posted.
- **The "used its whole output budget" error names only settings the provider
  actually has.** When a model spent its output budget thinking before writing
  an answer, `TokenLimitExhaustedError` told every provider to lower "thinking
  effort". It now names `AI_EFFORT` for Anthropic, `LLAMACPP_THINKING_TOKENS`
  for llama.cpp, and `SPLASH_THINKING_TOKENS` for Splash, and tells every other
  provider (or when none is known) only to raise Max Tokens (#2609).
- **A missing AI key is asked for by the name the app reads.** With OpenRouter
  picked and no key, the message said to set `OPENROUTER_API_KEY`. The app
  reads `OPEN_ROUTER_API_KEY`, and did not start with the other in `.env`. The
  name is in `.env.example` and the provider docs now, and an error about any
  provider says `openrouter`, not `AIProvider.OPENROUTER`.
- **Illiana's example of drawing a chart is one she can draw.** It left out
  what the chart measures, so a script written like it was refused and had to
  be written again.
- **A meeting that ends while Illiana's live call is being opened again
  ends.** The new call came up with nothing left to close it, so it stayed
  open and the meeting waited on it for good. It is hung up as it comes up.
- **`aegis add` copies only what the project's options call for.** Adding
  `ai[sqlite,voice]` to a project without the web frontend copied in the
  tests of the Overseer voice pages, and adding AI on LangChain copied the
  Pydantic AI chat engine and its tests: each imports what the project does
  not have, so its test run stopped before it began. Adding the web frontend
  also brought pages of options that were off.
- **The API Load Testing page of a small project's docs is there.** A project
  with no scheduler, worker, database or cache had it in its menu and not on
  disk.
- **A card is decided once.** Two approvals of one card at the same moment made
  its change twice on Postgres. The second now finds it decided.
- **With no sign-in, an operator's change is approved only on the dev build.**
  A deployed app without auth let anyone approve one over the queue's own
  routes, where every other operator's change was already refused.
- **A wrongly typed health value no longer costs a card or the stack view**:
  a number, a list or text where another type was expected drew "Error loading"
  in place of the AI, Comms, Database, Inference, Scheduler, Server, Services
  or Worker card, and kept the stack view and the architecture diagram from
  redrawing. Each now shows its fallback, and the AI, Scheduler and Server
  details open.

## [0.23.1] - 2026-12-23

### Added

- **A change type can fill in what the app already knows.** `ChangeExecutor`
  takes `complete`: the payloads an agent left short, given back whole before
  they are checked, so a field it would only copy is not a field it can drop.

### Changed

- **A new stack starts on a current small model.** Ollama and llama.cpp
  default to Qwen3.5 4B, in place of `llama3.2:3b` and Qwen3 1.7B. A project
  keeps the model its `.env` names; one that runs llama.cpp in docker and sets
  no `LLAMACPP_MODEL` downloads the new one at its next start.

### Fixed

- **`init` and commands run before the stack is up no longer fail for want of
  Redis.** `llm sync` crashed forgetting cached prices, so a new project got no
  model catalog; `finance seed-demo` printed tracebacks; and recording usage,
  `secrets set`, reading a secret and `insights collect` failed the same way.
  Each now logs a warning and carries on.
- **LangChain turns can draw cards.** Opened `card_stage` around LangChain
  turns in `service/streaming.py` and attached drawn cards to the turn's tool
  trace with `attach_cards`, so `draw_card` succeeds and the card renders live
  and when the conversation is reopened. (#2448)
- **A card a lookup drew always says what is on it.** An agent whose script made
  the read was told only that its card was drawn, and answered against the card
  when it had printed a field or two. What the card says is now handed over
  each time.
- **A refused proposal names only its own type's contract**, not every type's:
  putting one field right no longer means reading the whole list.

## [0.23.0] - 2026-12-23

### Added

- **Agents read the tracker.** One `tracker` tool: where things stand, what is
  left in a milestone by number or name, one issue, or a filtered list; an
  aggregate of open and closed items; and a **Tracker** context module for the
  default agent. Also served over MCP. (#1920)
- **A card she drew can be shown again.** One `drawn_cards` tool lists the
  cards of the conversation (a meeting call is one) and puts one back up as it
  was saved, without looking its figures up again. (#2418)
- **An `add-agent-tool` skill**, in the repository and in generated projects:
  one tool per area, a full answer per call, example questions in the
  docstring.
- **Illiana's meeting tile is drawn in the app's own dark theme**, and every
  screen keeps a margin, so Meet cropping it to a viewer's window cuts only
  background.
- **A bugs board on a meeting tile.** A page can be a board instead of text:
  open, new and closed bugs against the week before, in numbers readable
  across a room, over eight weeks of new and closed bars. Drawn from the
  tracker's tables, with no model asked. New column `meeting_page.board`.
  Any page can be previewed without a call: **Preview** in Overseer,
  `meetings pages preview` and `GET /api/v1/meetings/pages/{id}/preview`.
  (#2451)
- **Tracker service: GitHub's milestones and issues, kept in the app.** `aegis
  add-service tracker` keeps each repo's milestones, issues and pull requests
  in the app's own tables, so a page or an agent reads them without waiting on
  GitHub. A source is read again every 15 minutes with the scheduler, only for
  what changed, and a failed sync leaves the last good copy with why. Sources,
  milestones and items are at `/api/v1/tracker` (an admin's) and in the
  `tracker` CLI; repos can also be named in `TRACKER_GITHUB_REPOS`. New tables
  `tracker_source`, `tracker_milestone` and `tracker_item`. (#1918, #1919)
- **Connect a GitHub account, or paste a token.** With `auth[oauth]` and the
  secrets component, `/api/v1/auth/oauth/github/connect` keeps the caller's
  GitHub token, encrypted, for what the app reads as them; signing in with
  GitHub still keeps none. The tracker reads a source as whoever added it,
  else with `TRACKER_GITHUB_TOKEN`. Private repos are asked for only with
  `?private=1`. Disconnecting, unlinking GitHub, or disabling or deleting the
  user drops the token. (#1919)
- **An answer on a chained call is checked before it is said.** One that reads
  out three figures or more with no card up, or runs long at the brief call
  length, goes back to the model once and is never heard
  (`voice/cascade/unsaid.py`). Any agent that can draw a card gets it, and
  what she is told is a voice line (`undrawn`, `too_long`), edited like the rest.
  An offer it closes on ("Want me to dig in?") is dropped, never said.
  A change it files is told as waiting for approval, never as done.
- **Every agent someone talks to has one shape.** `prompts.persona` lays out who
  she is, what she knows, which tool she reaches for and how she answers, the
  last closed by one set of rules (`ANSWERS`); `prompts.voice_of` makes any
  agent's voice. The finance assistant takes both: she draws cards, and has a
  voice agent (`finance-voice`) for a page's calls to name.
  An agent put on a call with no voice agent of its own (a meeting's, a page
  that names none) answers by the same spoken rules.
- **A generated app proves it runs offline.** Every test runs with outside
  hosts refused (`tests/_offline.py`) and fails when the app reached for one,
  so a new font, logo or update check that needs the internet is caught.
- **Overseer shows what the API does not offer.** A service function a page
  uses and no API route names is a finding of the parts pattern
  (`parts.api-parity`), on Overseer > Patterns and on the map, where the
  function is defined. Advice only: it blocks no pull request.
- **A page on Illiana's meeting tile can be a question she answers.** Its
  text is asked of her shortly before the page's turn, with the tools she
  has in a call, and the card she draws is the page; asked again each time
  round, or after the seconds the page sets, at most once a minute. A failed
  answer keeps the last one. `meetings pages add --ask --every`, `asks` and
  `every_seconds` on `/api/v1/meetings/pages`, and a box in Overseer's page
  form. New columns `meeting_page.asks` and `meeting_page.every_seconds`.
  (#2427)
- **An agent signs in over MCP with the URL alone.** With auth, the htmx
  frontend and a database, a client pointed at `/mcp` registers itself and
  sends the person to the app's own login and an Allow page (read, or read
  and propose); what it gets is an ordinary MCP token of theirs. Each person
  sees and disconnects the apps they let in at `/connected-apps`. It needs
  `PUBLIC_BASE_URL` on https or localhost; anywhere else, tokens made by hand
  work as before. New table `mcp_client` and column `mcp_token.client_id`.
- **Building a stack is Overseer's alone.** A chat mount offers the button
  only with `ChatSurface(builds_stacks=True)`, so an app's own chat no longer
  shows it to its admins. The button has its icon back, and the message box
  is as tall as the buttons beside it and keeps its placeholder on one line.
- **Find, download and remove models from Overseer.** Splash's Models tab
  lists the models on the machine to use or remove, and under it the
  ones to get: Splash's suggestions, or a search of Hugging Face with
  each one's release and update dates, marked with what fits the machine.
  A row's actions are in one menu at its end, here and in every model
  table on the Inference pages, which stays open as a live table redraws.
  Those tables and AI > Catalog are dense, flat on the canvas as Logs is
  (`data_table(dense=True)`), and sort by their headings; a model shows
  the logo of the lab that made it. The models to get filter by publisher
  and by what fits, in the page: a `data_table` column takes `sort`, and
  a row its `facets`. A download runs on the host while the current model
  keeps serving. Also `inference models`, `search`, `download`,
  `cancel` and `remove`, and `/api/v1/inference/models`. It replaces the
  Overview's `owner/repo` box; engines declare a library (`library()`).
  (#2431)
- **Splash follows the selected model.** `llm use`, the API and Overseer's
  Inference page select a Splash model (`owner/repo[:variant]`) before it is
  downloaded; `make splash` restarts Splash on it within a few seconds and
  `llm reset` brings back `SPLASH_MODEL`. A model the installed Splash is too
  old for is refused where it is selected, and the running one keeps
  serving. Engines declare how they switch (`RESTARTS`); Ollama and
  llama.cpp still load by name. (#2425)
- **The twin reads an outside system.** A Supabase project's tables,
  columns, functions and the apps that call them are read nightly through
  its `execute_readonly_query` RPC (`SUPABASE_URL`, `SUPABASE_KEY`,
  `SUPABASE_NAME`, `SUPABASE_SCHEMAS`, `SUPABASE_REGISTRY`) and kept as the
  system's last read in a table of the database component's own
  (`outside_system`, revision `database_outside`). The model lays each kept
  system on as `table`, `function` and `app` nodes under the system's node,
  and the `system.outside` aggregate gives its figures. With none set
  nothing is read and the model is unchanged; the nightly read ships where
  the stack has the scheduler and a database (#2390).
- **mlx-audio is a server inference tracks.** It has a row on Overseer >
  Inference, a sampler and a health check of its own, and where no address
  is set (`MLX_AUDIO_BASE_URL`) it is offered under "Add an engine" with
  `make mlx-audio` (#2395).
- **The twin reads what the app declares from its source.** Tools, scheduled
  jobs, Redis key families, change types and secrets are read from the files
  with nothing imported (`app/core/ontology/declarations.py`), the first step
  to a twin of any part before it is built. Every stack checks the read
  against what importing the app finds; what the source builds at runtime is
  a listed baseline that only shrinks (#2373).
- Illiana reads the app's code where the twin points: `ontology(source=...)`
  returns a module's top-level name as the source says it now (or what a
  module defines), for an admin, only `app.*`, hidden with Overseer's Code,
  so she no longer guesses from the map (#2389).
- `make splash` and `make serve` refuse a model the installed Splash is too
  old for before its weights download, naming the release it needs and how
  to upgrade; the engine says which release a model family needs (`NEEDS`)
  and the shared engine checks it (`cannot_serve`) (#2422).
- Illiana's meeting card shows pages between answers: each defined once
  ("Top bugs") and tied to no meeting, held still or in turn every N
  seconds. A meeting picks its pages, else a default covers it; chosen by
  voice in the call ("show the standup pages", "stop the pages") with the
  `meeting_pages` tool, from `meetings pages`, the API
  (`/api/v1/meetings/pages`) and Overseer's Pages tab (#2426).
- **A card she draws in a meeting shows on her camera tile.** Asked in a
  call for something a few rows say better than a sentence, Illiana draws a
  card (`draw_card`) and it takes her tile's panel in place of her answer
  in brief, drawn by the app's own card template at the panel's size, so
  its text stays readable once Meet has compressed the tile.

### Changed

- **A saved prompt nobody edited moves with its code.** An update carries one
  revision (`ai_one_shape_prompts`) that gives such a row the prompt its code
  has now; an edited one is kept, and named in the revision's output.
- **Her prompt is sent once on a call.** Pydantic AI 2.60 opens a call with the
  agent's system prompt, and the copy in the call's instructions made it twice,
  on every engine; the minimum is now 2.60. A local model reads it last, after
  the tools' text.
- **The app calls GitHub from one place.** `app/core/github.py` holds the
  address, headers, paging, unchanged answers (`ETag`) and waiting out a
  rate limit, for insights, GitHub sign-in and the runner's pull requests;
  a stack with none of them has no such file. A spent rate limit no longer
  fails an insights run: what it wrote is kept and the next run reads the
  rest. (#1917)
- **Insights' `INSIGHT_COLLECTION_*_HOURS` settings are gone.** Nothing read
  them; the schedule is the scheduler's. An `.env` that still sets one
  starts as before. (#1917)
- **The twin's tools say when a list is cut.** `ontology` takes a `limit`
  (100, raised by the caller up to 2000) and its `text` matches word by
  word over a node's id and description; several nodes in one ask answer
  under `answers`; a list, a node's edges and a dry path that stop at the
  cap carry a `note` saying so and how to narrow it (#2401).
- **Code mode caps a turn by its scripts.** A turn in code mode is limited
  by its model requests (16 scripts), chat without it keeps its tool-call
  cap, and a streamed turn takes the same limits, where it took none. A
  script sent again within a minute is not run again: the model is told it
  has that result (#2393).
- **Overseer > Inference's overview is pushed.** A reading that differs
  from the one kept is announced on a capped stream (`series-changes`) and
  the rows are sent as they change, no more often than the samplers read.
  One reader (`app/core/redis_streams.py`) is behind every Redis stream
  feed: the worker events, the errors page and the series store (#2399).
- **On a call, numbers are written in words and figures go on a card.**
  The call rules ask for every number in words (digits were read out one
  at a time) and for the figures an answer rests on to go on a card, asked
  or not. The call is answered by a seeded voice agent (`assistant-voice`)
  that extends the default one with a spoken section of its own in place
  of the typed "How I answer" (`prompts.extended`) (#2402, #2403, #2406).
- **The stack tool is three, one question each.** `stack_menu` answered
  the menu, one part and a selection checked from one function, in one
  union of four shapes whose fields share names (the menu's `components`
  are parts, a check's are names), and a local model's script reading the
  menu's services was refused by the sandbox's type check on every Build a
  stack call. Now `stack_menu()` is the menu, `stack_part(name)` one part
  (a name there is not is refused, naming those there are) and
  `stack_check(...)` a selection, as the API already asked them. Existing
  agents are granted the two new tools on their first boot after the update.
- **A new eval check, `ScriptsRan`:** a case fails when a script the turn
  sent was refused by the sandbox (a type or syntax error) or failed in
  it, naming how. A script a tool's refusal stopped ran: the tool said no.
  The system dataset asks each stack question on its own and reads its
  answer as a model writes it.
- **Overseer's evals show when each dataset last ran, and compare like
  with like.** The Datasets tab dates each last run. Compare sets the
  latest run beside the one before it of its dataset on its model (else of
  its dataset), and offers only that dataset's runs to set it beside; the
  run page's compare link follows the same rule.
- **A stack card draws each service as its own small card.** Services
  (Authentication, AI) were chips inside the Server; on a stack card each is
  now a small card under it, wired from the Server and to the parts it
  needs (Authentication to the Database). On a call the card fills the
  stage with its command pinned to the bottom, the map the room above it.

### Security

- **aegis no longer installs Pillow.** Nothing in it uses Pillow, and 13.0.0
  has GHSA-rr9w-vmjp-9cg9 with no fixed version yet. A documents stack still
  has it, for OCR, which never reaches the function at fault (`ImageMath`).
- **Generated apps move past the advisories in what they pinned.** FastAPI
  0.116.1 to 0.144.0, which brings Starlette 1.x, with `python-multipart`,
  `python-jose`, `fastmcp` and `pydantic-ai-harness`. CI now audits generated
  stacks as well as the CLI. For your own code, after an update:
  - `app.routes` holds an included router as one entry: read routes through
    `app.core.app_routes.api_routes`.
  - `Depends(get_async_db)` still closes before the response is sent. A
    `yield` dependency of your own now closes after it, unless declared
    `Depends(..., scope="function")`. Declare it so when it takes the
    session and writes after its `yield`: the session is closed by then.
  - A required form field left blank is refused as missing before your
    handler runs; default it to `""` to answer it yourself.

### Fixed

- **Illiana knows today's date.** Typed or on a call, nothing told her, so
  "last month" was sometimes answered with this month's figures.
- **She files a change only when asked.** The example questions in a prompt
  were taken as things already said, so a question could end in a change to
  approve. Prompts nobody edited take the new rule by migration.
- **The meeting bot no longer says it is listening before it can hear.** Its
  tile reads "Starting up" until Meet's captions are on, which now takes a few
  seconds rather than fifteen.
- **A chart or table on the meeting tile can be read.** It takes the whole
  tile and stays twice as long, a chart's legend gives each figure, and a long table shows its first eight rows and how many more there
  are, without the columns that repeat.
- **Older AI projects update cleanly when carrying agent model pins to
  `llm_id`.** `_AGENT_MODEL_CARRY_OVER` (and the context-module carry-over
  beside it) now wait until the target column and table exist before copying
  or dropping legacy columns, so replaying an older `ai_agents` revision on a
  scratch database no longer fails with `no such column: llm_id` and no
  pinned `model_id` is dropped before `llm_id` is populated (#2444).
- **A call no longer ends when a connection to a local model never opens.** It
  is tried again up to three times, a second each, on llama.cpp, Splash and
  Ollama alike.
- **An app starts, and a cascade call works, with no network.** The dev
  entrypoint no longer rebuilds the project from PyPI at each start, `make
  serve` starts on the image already here when it cannot build, Tailwind's
  packages are installed only when missing, the image carries the
  turn-detection models, provider and OS logos ship with the app, and
  onnxruntime's usage reports and pydantic-ai's version check are off. A
  payee's icon asked for offline is no longer kept as a miss for a week.
- **`run_code` over MCP lists its functions again.** The sandbox library moved
  them from the tool's description to instructions a client never sees.
- **GitHub sign-in survives GitHub being out of reach.** Any failed call but
  a timeout was a 500; it is the login page with its error now.
- **A star keeps its profile.** One whose profile GitHub did not answer for
  was saved without it and never read again; now the next run reads it.
- **GitHub Traffic no longer shows as stale every day.** It runs daily and
  was expected every 6 hours; a stack corrects its row when it starts.
- **Removing auth from a stack with social sign-in leaves one that starts.**
  Auth's options stayed on, and with them an import of a deleted module.
- **A disabled or deleted person's MCP tokens stop working.** They were
  still answered, though the person could no longer sign in.
- **Links the app gives out follow the port it is served on.** An unset
  `PUBLIC_BASE_URL` was always `localhost:8000`, even when `make serve` had
  moved the app because another held that port.
- **Signing up instead of in still goes where you were headed.** The two
  pages' links to each other, and a refused sign-up, dropped the `?next=`
  page.
- **Splash's host process no longer logs "Background task failed" as it
  starts.** The counts of calls between parts were written to Redis from
  the catalog sync's own event loop, on a connection that belongs to
  another. (#2431)
- **A speech server that is down says which, and what to do.** A call
  showed a generic "stopped" toast when the server that speaks did not
  answer; it now says "No <name> server answered at <url>. Start it, or
  check <SETTING>.", for the speech server and mlx-audio alike. An address
  left empty is no server, in health and on the page, and a malformed one
  no longer takes the whole inference check with it (#2396).
- **A generated project's own tests pass on its first CI run.** Every
  test's object store is on disk (clip tests reached for S3), the catalog
  boot test stubs the catalog check where the boot has one, the Overseer
  route walk sends nothing to a queue, and the voice pages read the model
  catalog once where they read it once per kind (#2414).
- **The meeting bot leaves when asked from the app, and a slow step no
  longer fails her run.** A run busy past a minute (her live voice opening
  under load) was failed as stopped while still in the call; it now beats
  for as long as it is alive, and a leave asked for while it beats is no
  longer dropped.
- **A question put to her no longer flickers back to Listening.** Meet
  ends a caption (its full stop, its question mark) a few seconds after
  its speaker pauses; a line for her taken at the pause asked her nothing
  until Meet ended it, and her tile showed Listening in between. It is now
  held until it ends, heard throughout, and asked once.
- **A live call can no longer hang up before the caller has spoken, on any
  engine.** `end_call` itself refuses (`ToolFailed`) until a turn of the
  caller's is in the call, so the model is told the call goes on, and the
  page hangs up on `end_call`'s result rather than on the call to it, so a
  refused one leaves the call up. This replaces the chained engine's own
  guard and the page's, so the rule has one home (#2408).
- **A voice cloned from a clip omits `voice` on mlx-audio, and the
  launcher pins its release.** `ServerTTSProvider._speech_kwargs` now
  passes `openai.omit` for `voice` when speaking from a reference clip
  (whole file and streamed alike), avoiding 400 errors on mlx-audio
  0.6.12+ where `voice` is rejected alongside `ref_audio`/`ref_text`.
  `inference mlx-audio` now pins `MLX_AUDIO_PACKAGE` (`mlx-audio[server]==0.6.12`)
  instead of floating on the newest release (#2404).
- Worker SSE event stream (`/events/worker/stream`) now seeds its Redis Stream
  cursor from the newest entry id (`XREVRANGE ... COUNT 1`, or `0-0` on an
  empty stream) captured alongside the initial queue totals in a single
  `MULTI` transaction, instead of starting at `$` and dropping events added
  between reads (#2397).
- RAG stacks cap `tokenizers<1`: chromadb leaves it open, and 1.0.0 shipped
  with no x86_64 Linux wheel or sdist, so a fresh install there failed.
- Render boolean `server_default` expressions as dialect-neutral `sa.false()` /
  `sa.true()` in generated Alembic revisions (`migrate_gen`), preventing SQLite
  scratch-replay fallback from emitting `sa.text("0")` that PostgreSQL rejects
  with `DatatypeMismatch` (#2386).
- Compare the recorded template commit with the target commit when updating to
  a moving Git ref such as `HEAD`. An unchanged ref name no longer skips an
  available update (#2368).
- **A stack she checks is drawn, whatever the model.** On a Build a stack
  call she checked every selection and drew nothing, so the stage stayed
  empty, and asked to show it, said she could not; asked to add ingress,
  she said it was in without checking. `stack_check`'s description says
  a part is not in until a card shows it, and a script that checks a selection and draws no stack card now
  has it drawn (for an agent that may draw cards), and is told the card
  carries the command, so she no longer reads it out; on any live call
  she never reads out code or a command. The draw is listed among the
  script's calls, so the trace and the evals see it.
- **A script reads each tool as one answer, and a refusal stops it.** A
  tool that answers in several shapes (`Part | Refused`, `Buildable |
  Blocked`) failed the sandbox's type check on any key one shape lacks,
  so a script asking a right question never ran. In a script each tool is
  now typed as one answer with every key, a key its answer lacks coming
  back empty, and a refusal raises there with its reason, instead of being
  skipped over by a script that printed "done". Nine reads with several
  shapes read as one (`stack_check`, `evals`, `ontology`, `health`,
  `errors`, `requests`, `ledger`, `storage`, `aggregate`); one with a list
  among them (`meetings`) stays a union. Direct calls, native or over MCP,
  answer as before.
- **A route walks where no backend runs.** `ontology(route=...)` looked the
  route up on the running backend, so from the CLI (evals, a shell) every
  route on the map was "No route" and she guessed instead; it now builds
  the app there, as the map does. A route search also says how one is
  walked. Where she can draw, the eval checking a selection now expects it
  drawn as a stack card, as `stack_check` tells her to.
- **A part she names lights on a stack card, a chip too.** Naming a part
  lit it only on a path card, and only as a box; any card drawn on the map
  now lights what she names, a chip inside the Server included.
- **On a call, a part lights as she names it.** Her voice and her words
  reached the page by two tasks that raced, and a sentence lit only the
  last part it named, so a part lit seconds off. Her voice now goes out
  with her words, each sentence's words just ahead of its audio, and each
  part a sentence names lights as she reaches it. A part stays lit only for
  the sentence that names it: the card is whole again when she moves on or
  stops, where a part used to stay lit until another was named.
- **A stack on a call's stage fits its panel.** A tall stack ran off the
  bottom of the stage; it is zoomed to fit, as one opened larger is, again
  as the panel resizes.
- **A call says her answer, not her working.** On a call through a chat
  model, each line she wrote before a tool call ("Let me read the menu
  more carefully") was said, so the caller heard her think it through,
  six times on one Build a stack answer. Words written beside a tool
  call are no longer said, nor kept as said in the history she reads,
  except her goodbye before `end_call`; an answer is said once it is
  written whole.
- **On a call she leads with the answer, in one to three sentences.** The
  call rules every engine is seeded with now say so, at most two figures
  or items, and that asked to see something she draws it and says its
  point, the card holding the rows. An engine row already made keeps its
  own rules.

## [0.22.0] - 2026-12-13

### Added

- **Warm the text model before you need it.** Splash's model loads and
  unloads like Ollama's: load brings released weights back (a one-token
  completion, seconds from the SSD) so the next turn does not wait, and
  unload frees them now rather than after its idle timeout. The text
  engine's model moves from Overseer > Models, `inference model
  load|unload MODEL`, and `POST /api/v1/inference/model/{action}/{model}`.
- **The text engine's own metrics.** Where it serves Prometheus `/metrics`
  (Splash, and llama.cpp started with `--metrics`), its page under
  Overseer > Inference shows its speed, prompt cache hits and drafts kept
  over the last 5 minutes (not its average since it started) and requests
  waiting on its Overview, and gains a Performance tab: whether it is
  healthy or what is wrong, four figures flagged where they fall short
  (writing speed against its usual, first word, recent cache hits, memory
  of its limit), and live charts. The same figures are on `inference metrics` (`--all` for
  every series it wrote),
  `GET /api/v1/inference/metrics`, and the inference health check.
- **A voice profile's options on its row.** Each Profiles row keeps its
  preview and puts Edit, Duplicate and Delete (asked first, never on the
  one in use) behind one options menu, leaving the table more room. A
  profile's or a clip's Delete asks in the app's own dialog, not the
  browser's. New profile is a button above the list, asking for its name
  in a dialog like New clip.
- **One home for each voice job.** The Overseer's Voice page owns the
  profiles and how terms are said: its editor renames a profile and
  deletes one (never the one in use), and Pronunciation is a tab of its
  own. The chat Voices dialog keeps picking (who speaks, what hears and
  thinks) and links to the page for the rest (#2345).
- **No silent fallback.** A chain call whose voice engine stops no longer
  ends: the caller is told once, by name ("mlx-audio stopped: Illiana Qwen
  cannot speak"), and her words go on in the transcript. Profiles that
  fail to load at startup are a banner on every voice screen, not only a
  log line (#2344).
- **A preview heard once plays at once.** Each voice preview (a voice, an
  unsaved design, a saved profile, the chat Voices dialog) is kept in the
  process by what decides its sound: the engine and its server, the model,
  the voice, and the line as sent with its delivery and speed. A second
  play is instant; a changed choice is said again, and a clip forgets its
  previews when saved or deleted. Replies are never kept (#2342).
- **Clips are voices.** A Qwen3-TTS Base clone is spoken from a clip, a
  row of its own (`voice_clip`: a name, its audio in object storage, the
  words said in it, the voice it came from) and a voice any profile can
  pick (`mlx_audio:clip:<id>`). Clone in the profile editor records the
  chosen voice saying the passage once and opens the editor on the clip.
  Overseer > AI > Voice > Clips lists every clip, played as it is and as
  its clone; a row opens it in the drawer to rename, reword an uploaded
  one, or delete once no profile speaks it, and **+ New clip** uploads a
  file, its words transcribed. Profiles on saved clones move to clips on
  upgrade. Needs a database; adds PyAV (`av`) with `ai[voice]` (#2340).
- **Qwen3-TTS speaks beside Kokoro.** `ai[voice]` lists mlx-audio as a
  second speech server you run (`mlx_audio`, at `MLX_AUDIO_BASE_URL`, None
  until set), Apple silicon only: Qwen3-TTS's nine CustomVoice speakers on
  the fast 0.6B (no delivery) or the 1.7B (follows tone, emotion and
  pace), a VoiceDesign voice made from the delivery's description, and
  "Clone with Qwen" on any Kokoro voice or blend (Base says every line
  from a clip of it, kept in object storage on save). The profile
  editor's Model step says which of a server's models are on disk. With
  the inference component, `make mlx-audio` starts it through
  `scripts/mlx_audio_host.py`, which takes a clone's clip inline
  (#2306).
- **Build a stack on the stage.** Overseer's chat has a **Build a stack**
  button that opens a call on the stage starting on it: the assistant asks
  what the stack is for, proposes parts, and draws each selection as a
  stack card, one tab redrawn at each change. The draw checks it in the
  same call, answering with the command or the rules it breaks.
  A refused selection is drawn with its rule and what would fix it
  (#2258).
- **Splash is a third local engine.** `inference[splash]` (and the
  `ai[splash]` provider that brings it) serves one model on Apple
  silicon through [Splash](https://github.com/incoai/splash): `make
  splash` starts it on `SPLASH_MODEL`, on the host whatever the
  placement, accepting the name a container asks for the host by. Every
  request carries `SPLASH_THINKING_TOKENS` (default 512): uncapped, 7 of
  48 turns of a long tool-calling chat thought to the reply limit and
  answered nothing; capped, none did. On the same chats a median turn
  took 11.4 s, where Ollama's MLX runner took 22.8 s (Qwen4-35B-A3B,
  48 GB M4 Max). Overseer shows its model as loaded only while its
  weights are in memory (it frees them when idle). `make serve` starts
  it, and a host Kokoro-FastAPI where a checkout is, and `make stop`
  stops them.
- **The assistant draws the stack she is putting together.** A `stack`
  card kind: she passes the selection, the check stages what it builds,
  and the card shows it on Overseer's own map: every part, its options,
  and what the selection brought (the database under auth, the
  embeddings server under RAG), with the command when opened larger.
- **The menu says the rules, the Python versions and the blueprints.**
  `aegis menu` now carries `rules` (what `aegis init` refuses and what a
  choice brings, each as a sentence with the options it reads and an
  example), `python` (the versions a stack can target) and `blueprints`,
  and checks `--blueprint` and `--python-version` beside a selection, so
  an agent composing a stack can explain a choice before making it and
  end on the whole command.
- **Every stack can check a selection for a new one.** The check
  `aegis init` runs now ships in the generated app as
  `app/core/stack_menu` (`init_command_for`, `MENU`), written by
  `make parts` from the generator's own modules, so it needs no `aegis`
  package and no network, and cannot say something `init` does not.
- **The assistant can put a new stack together with you.** A
  `stack_menu` tool (granted to the default assistant and served over
  MCP) reads what `aegis init` offers and checks a selection into the
  command that builds it, or the rules it breaks; the command is never
  written by the model. The same from a shell (`<app> stack-menu`) and
  over HTTP (`/api/v1/stack-menu`).
- **RAG brings an embeddings server where the chat provider has no
  embedding model.** A new RAG beside a hosted provider other than OpenAI
  (the default `public` included) now comes with the inference
  component's embeddings server and no chat model server
  (`inference[no_chat,embeddings]`), and beside llama.cpp with the server
  next to it, so every new RAG ships without `torch` unless
  `ai[rag, embed_in_process]` says otherwise. `aegis init` and `aegis
  add-service ai` ask where RAG embeds, with the stack's default (OpenAI,
  Ollama or the embeddings server) selected. `aegis add-service "ai[rag]"`
  goes by the providers the project already has. A stack whose inference
  component was chosen without a server that embeds keeps the model in
  the app, and existing stacks keep what they have (#2235).
- **The inference component without a chat model server.**
  `inference[no_chat,...]` runs only its other servers (speech, hearing,
  embeddings), so a stack that chats with a hosted provider can embed for
  RAG in a local container: `inference[no_chat,embeddings]` beside
  `ai[anthropic,rag]` ships without `torch` and without an Ollama nobody
  runs. No engine's container, volume or settings are rendered; the
  overview has no text row and lists Ollama and llama.cpp under what the
  app can add; the health check reads as the other servers together. A
  local AI provider is refused beside it, and `aegis add
  inference[ollama]` gives it a chat model server later (#2235).
  An engine change that would leave RAG with nothing to embed with (it
  embedded through Ollama, and the new engine is not Ollama) is refused
  unless the embeddings server comes with it.
- **An embeddings server.** `aegis add inference[embeddings]` runs
  llama.cpp's server with one embedding model (`nomic-embed-text` v1.5)
  as a compose service, and RAG embeds through it by default: a stack
  with RAG and no Ollama or OpenAI key now ships without `torch` too, and
  the model runs outside the webserver, in about 300 MB. `EMBEDDINGS_MODEL`
  names another GGUF model (#2216). It is a row on the inference overview
  (Overseer > Inference, `inference status`, `GET /api/v1/inference`):
  whether it answers, the model it holds, and the knowledge base that
  embeds through it; Ollama's row names the knowledge base too where RAG
  embeds there. An engine that reports no memory of its own but runs as a
  container here (this server, speaches, llama.cpp in Docker) shows its
  container's, in its row and in the overview's memory bar.
- **Indexing says how fast it goes.** A collection's indexing job reports
  the chunks embedded, chunks a second and about how long is left, beside
  the files done.
- **RAG embeds in Ollama, and the app ships without torch.**
  `RAG_EMBEDDING_PROVIDER=ollama` asks the inference component's Ollama
  for vectors (`nomic-embed-text` by default; `rag install-model` pulls
  it), so nothing embeds in the app's process. A new stack with RAG and
  Ollama is made that way: no `torch` or `sentence-transformers` (about
  830MB), no CPU-only torch index, and the webserver's memory limit stays
  768M. A stack made before keeps its in-process embedder until
  `aegis add-service "ai[embed_server]"`. `RAG_EMBEDDING_URL` points the
  `openai` provider at any server speaking its embeddings API (llama.cpp,
  LM Studio) (#2064).
- **A collection says who embedded it.** Each records its provider and
  model, shown by `rag list`, the collections API and Overseer's
  Knowledge page. One embedded by another model than the one set now is
  refused with what to do, where it used to fail on a vector size or
  return wrong neighbours; re-indexing it embeds it again from nothing and
  keeps the old vectors until the new ones are in. RAG's health and the
  Knowledge page say when the embedder is not there to ask.
- **How long she answers, per agent.** Each agent has an answer length for
  typed turns and one for calls (brief, normal or detailed; normal and brief
  by default), set in its Overseer drawer, the agents API or seen in
  `agents show`. It closes her prompt, after any call or meeting manners,
  which now close it too instead of leading it: a call reuses the head a
  typed turn cached. Every call answers at the call length. GPT-Live's
  backend, which writes what its voice says, now takes the call's section:
  told nothing, it answered as typed and the voice read that out. Length
  and close-out rules live in that one section; the call instructions keep
  never reading out a figure the card shows.
- **A hearing server.** `aegis add inference[speaches]` runs
  [speaches](https://github.com/speaches-ai/speaches) in the compose stack
  with Parakeet loaded, and the app hears through it
  (`STT_PROVIDER=hearing_server`) the way Kokoro-FastAPI speaks at
  `SPEECH_BASE_URL`, so the hearing model need not live in the app's
  process. Any OpenAI-compatible transcription server works at
  `HEARING_BASE_URL`. The call setup's Hears lists it only while it answers.
  It has the speech server's surfaces: Overseer > Inference > speaches (its
  models, Load and Unload, what is in memory and each transcription's time
  charted), `inference hearing` and `inference hearing-model`,
  `/api/v1/inference/hearing`, a row on the inference overview, and a
  `speaches` health check under `inference`. The voice settings and Hears
  list every hearing model the server holds, not Parakeet alone (#2054).
- **An audit log that keeps its rows.** Every `AuditEmitter.emit` is now a row
  in `audit_event` as well as its log line, wherever the stack has the
  database component: on PostgreSQL in its own `audit` schema, through its own
  revision (`database_audit`), so an existing project gets it on update. The
  row is written off the caller in a session of its own, so it survives the
  caller's rollback and never holds SQLite's write lock against it; a write
  that fails is logged, never the action's failure. A credential in the
  detail or the extra fields is redacted first. Read it on Overseer >
  Database > Audit, at `GET /api/v1/database/audit` (admins; `kind`, `actor`,
  `limit`), and with `audit list` (`--json` for a script).

- **Knowledge search finds exact names.** A search has a keyword leg
  beside the vectors: the names a question spells out (a word with an
  underscore, digit or dot in it, or camel case; anything in backticks or
  double quotes) are looked for as written, and a chunk that holds one
  comes first, saying which (beside its score on the CLI and the
  dashboard, `matched` in the API and the knowledge tool, a Holds column
  in Overseer). Score is still how near the chunk is. A question in plain
  words ranks as before. A search over several collections now keeps one
  chunk per place in a file, as a search of one does (#2227).

### Changed

- **Seeded text and links have one home, their row.** Answer lengths,
  pronunciations, delivery dials and styles, voice lines and live
  engines' steers are rows, seeded once (a live engine when its row is
  missing) and never refreshed, compared or put back at boot. An agent's tools and
  context modules are its rows too, edited in one place behind the
  service, the API (`PATCH /ai/agents/{slug}`), the CLI (`agents grant`,
  `agents revoke`) and the Overseer agent drawer; a grant is seeded once,
  when the agent or the thing granted first appears in the install (`aegis
  add`, a plugin's `agent_tools`, an update), so one taken off stays off
  (#2311).
- **A new RAG embeds out of the app wherever the stack has something to
  embed with.** It already did with Ollama or the inference component's
  embeddings server; a stack whose chat provider is OpenAI now embeds
  with OpenAI too, with the key it already has, so it ships without
  torch. `ai[rag, embed_in_process]` keeps the model in the app. RAG
  added later (`aegis add-service "ai[rag]"`) takes the same default,
  where it used to embed in the app whatever the stack had. Existing
  stacks keep what they have (#2235).
- **`nomic-embed-text` and BGE are sent their task prefixes.**
  `nomic-embed-text` tells a document from a question by what leads the
  text (`search_document: `, `search_query: `), and BGE's English models
  (`BAAI/bge-small-en-v1.5`, the in-process default) want an instruction
  ahead of a question; the knowledge base sent everything bare, which
  ranks worse than the models can. Indexing and search now send them,
  for Ollama, the inference component's embeddings server and the
  in-process model alike; other models are sent the text as it is. **A
  collection either model embedded before this says to re-index** (`rag
  list`, the API, Overseer) and is not searched until it is, as after
  any change of embedder. A batch a worker embedded now says who
  embedded it, and one from a worker on other settings or older code is
  refused, not stored as this embedder's: restart the worker after
  updating (#2226).
- **A knowledge collection's files are under their folders.** The drawer
  listed every file as a full path, flat. It now shows them as a tree
  built from the recorded paths: the folder they all share said once,
  each folder with its file and chunk counts, opening and closing (and
  staying so across a re-index). Up to 50 files open with every folder
  open; a bigger collection starts with them shut (#2225).
- **Overseer's buttons are tinted, not outlined.** The accent is a border
  and a faint fill that deepens on hover, as the Flet dashboard's buttons
  are; they no longer fill solid on hover. An app's own pages keep
  DaisyUI's outline buttons.
- **A search result's text sits under its row.** Overseer > AI > Search
  shows each chunk as highlighted source with its lines kept, and its file
  on one line above, where the text was a cell squeezing the path beside it.
- **A call hears how you sound.** The call instructions tell the model to
  answer your tone as well as your words: rushed or frustrated, a short
  acknowledgement and a calmer pace; a joke, a laugh or a chuckle; never
  put-on cheer. GPT-Live is also told when to say "mm-hm", to let you
  finish and to stop when you cut in. An engine on the old default
  instructions takes the new ones at startup; one you edited keeps yours.
- **GPT-Live says a cued line once.** The greeting, the check-in, the
  goodbye, what she saw in a picture and the wrap-up reach GPT-Live as the
  app's own line, and its voice is told to leave such a line to its
  backend. Since its voice has held the conversation it answered each cue
  as well as its backend did, so she said it twice ("Hi again... Hi
  again..."). A greeting or goodbye is in her own words, never one already
  said in the conversation, and a call into a conversation picks up from
  what you were last talking about. A cue that quotes your words or a
  picture's goes as text, never with the app's authority.
- **GPT-Live waits before it fills a wait.** Its voice is asked for a
  word of its own ("Sure, I'll pull it up") 0.8 seconds into a wait, the
  most OpenAI allows, not at once (OpenAI's `acknowledgement_delay_ms`,
  which Pydantic AI has no setting for: `gpt_live.PatientLive` adds it to
  the session). An answer back inside that comes alone.
- **A call's steps show once.** While she talks, the step she is on shows
  in the call's status line only, as it did before the thread showed them
  too; her saved reply folds them under her name, as a typed one does.

### Removed

- **The in-app speech engines.** Kokoro (kokoro-onnx), Parakeet (onnx-asr),
  faster-whisper and Whisper (Local) no longer run in the webserver's
  process: local voice is a server of yours, Kokoro-FastAPI speaking and the
  hearing server (`inference[speaches]`) hearing. Their install lines, the
  Overseer > Inference "In the app" row and `STT_DEVICE` go with them; delete
  `STT_DEVICE` from a `.env` that sets it. A saved profile on one of them
  falls back to the default provider. Silero and Smart Turn, which judge a
  call's turns, still run in the app.

### Fixed

- **The catalog sync no longer stops the worker.** The scheduled LLM
  catalog sync ran its blocking database session on the worker's loop, so
  each write waited for SQLite's lock with every other job frozen, and an
  async session holding that lock could never commit: the sync failed
  after 30 s and skipped its round. It now runs on a thread of its own,
  reads every local engine before writing. The auth health check's reads
  and the scheduler's run history go to a thread too: the history is
  written in order by one thread, off the loop the jobs run on. The
  `async` pattern flags a blocking session opened in an async function
  (#2303).
- **Every add and remove stops at a conflict.** `aegis add <component>`,
  `aegis add <plugin>` and both `aegis remove` paths wrote their revisions
  past a merge that left conflict markers, so the app import died on a
  marker. Each now stops as `add-service` does, done but held: resolve the
  files, then `aegis add-service --finish` writes them. A second hold adds
  to the first rather than replacing it (#2202).
- **A required column its service fills.** A column with no default whose
  service fills it in `data_after` goes in nullable, is filled, then is
  made required in the same revision, instead of the generator refusing it
  (#2329).
- **Ollama models synced as Ollama describes them.** The catalog sync reads
  each installed model's `/api/show`: its window, capabilities and
  details, which `/api/tags` leaves out for MLX models (#2274).

- A call's working sound waits for her to pick up: a local model's read
  of the call before its opening is a step, and the typing played over
  the ring (`callState.typing`).
- Dialogs have room: the one modal defaults to `max-w-4xl` (Calls and
  voice cut its names short at `max-w-md`), every dialog form and
  confirmation stays a column (`data-narrow`, set by `hx_dialog_post`),
  and `data-wide` is page-wide.
- A call whose hearing server fails no longer ends: the caller is told
  once, by name ("speaches stopped: your words cannot be heard"), and the
  call stays on, as when her voice stops. It rings until she speaks (up to
  a minute), so a cold local model's opening is the ring, not dead air.
- What she says beside a tool call is not said again after its result:
  the call manners, the meeting manners and the chat prompt say so, and
  the evals' new `SaysOnce` check fails a reply that repeats a sentence
  (a case in the system dataset).
- `inference[no_chat]` with no speech, hearing or embeddings server is
  refused: it ran nothing, and `init`, `aegis add` and the stack menu all
  built it. The menu lists the rule (`inference-runs-something`) with an
  example (#2257).
- The service memory ratchet measures on Linux. It read `ru_maxrss`, which
  Linux carries across exec, so under pytest every service read 0 MB and CI
  checked no budget. It now takes the reading Overseer's load costs take
  (`load_cost`), and the budgets are re-recorded; `mail` has one (#2319).
- TaskIQ workers retry failed tasks using `WORKER_MAX_TRIES`, preserving
  meeting/eval opt-outs and recording only the terminal outcome. Overlapping
  retry attempts keep separate stream claims, and stream acknowledgements
  avoid a version-specific taskiq-redis private API (#2314).

- **A thinking model that exhausts Max Tokens says why instead of
  `AI provider error`.** When a reasoning model spends its entire output
  token budget thinking and `pydantic-ai` raises `UnexpectedModelBehavior`
  with a token-limit-exceeded error, `stream_chat` now raises
  `TokenLimitExhaustedError`, whose text is the advice: the token budget,
  and to raise Max Tokens or lower thinking effort. Chat, the chat stream,
  voice chat, Overseer and the CLI all show it; any other provider error
  still says only `AI provider error` (#2275).
- **`make footprint` measures the webserver app and reports import delta.**
  The default webserver target now points at `app.integrations.main` (the
  module of `APP_TARGET`) instead of the thin `app.entrypoints.webserver`
  supervisor, and the probe subtracts baseline interpreter + `psutil`
  memory and modules so each row reflects what importing the target
  actually added (#1205, #2282, #2283). Documented `make footprint` in the
  generated project's development guide.
- **CLI AI commands run on the model in force, and `ai chat --no-stream`
  stops streaming.** Every `ai` command (including `ai record` and the
  speech commands, over the active voice profile's settings) now builds
  its service through `cli_ai_service()` so the stored database model
  selection overrides `.env`'s `AI_MODEL` (#2273, #2281, #2284).
  `ai chat --no-stream` in interactive mode now forwards `stream=False`
  into the chat session instead of streaming every turn (#2284).
- **A script function sent as a tool runs in a script.** In code mode a
  call to a name the request does not declare (`web_search`, kept inside
  run_code) is sent as the `run_code` it meant (`in_scripts`): typed turns
  in the run_code guard, calls in the voice cascade, since realtime runs
  no model-request hooks. The generic "Unknown tool name" listed only
  run_code, and a model told the caller it could not reach the web.
- **A cascade call opens on the model's own words.** It answers its cue
  (a greeting, or picking up the conversation), as a realtime engine's
  does, instead of the fixed "Hi, I'm here. Go ahead."; that read of the
  prompt is the cache's warm-up, so the opening is not cut off before its
  first word and a question asked during it waits behind it.
- **A call rings until the assistant picks up.** The call bar says
  "Calling..." with a ringback tone until its first word, then Live with
  the clock from there; the quiet is not counted before it answers, and
  the tone stops when the server starts hearing you (`deaf_for`).
- **A model reads a map of cents in dollars.** `with_dollars` joins a
  `*_cents` map of whole numbers (spending by month) with the same map
  in dollars as `*_usd`; left to convert, a model read 150811 cents as
  "about $151". The output schema an MCP client reads names that map.
- **A card is drawn by the script that fetched its figures.** The
  sandbox rule says to decide the card before the script runs; a model
  read the figures, then drew in a second run.
- **A reply's tokens per second is the model's speed, and its footer says
  how long the turn took.** The figure divided a reply's tokens by the whole
  turn, so reading a long prompt or running tools halved it: a local model
  writing at 80 a second showed 40. A turn's clock now splits its time into
  reading the prompt, thinking, writing and tools, kept on the reply as
  `timing`; tokens per second is over thinking and writing alone, in the
  reply's footer and on the Inference page's live chart, and the footer
  adds how long the turn took.

- **A code-mode agent runs on the current sandbox rules.** A persona row
  seeded when the rules lived in it kept that copy, and the current rules
  were never added beside it. The copy a row carries is now replaced. New
  rules: never name a variable after a tool (the next call crashes), read
  every tool about one thing in the first script, and a total a tool
  returns is the answer, not a figure to recompute.
- **A local model on Ollama stays loaded between chat turns.** A chat
  turn asked Ollama nothing, so its 5-minute default dropped the model
  and the next turn re-read the whole prompt (over 80 seconds on 70k
  tokens). Every turn now sends `OLLAMA_KEEP_ALIVE` (30m), the one
  setting the Overseer's load also reads.
- **A local model on Ollama runs at the window the catalog records.** A
  chat turn over Ollama's OpenAI-compatible API cannot send a window, so
  every model loaded at Ollama's own default (32k on a 48 GiB Mac, for a
  model that holds 1M) and lost the start of a longer prompt. With
  `OLLAMA_CONTEXT` set, the local sync gives each model that window
  (`num_ctx` on the model, up to what it was trained for; a larger one it
  has is kept), and the catalog records it, so the history budget and
  Ollama agree.

- **`add-service` refuses RAG it cannot embed for before the plan.**
  `aegis add-service "ai[rag,embed_server]"` on a project whose own
  inference component has no embeddings server showed the plan, took
  the confirmation, then failed and rolled back. It is now refused
  first, for an AI service the project has and for one it is adding,
  by the rule the plugin resolver uses (`ai_delta`), and what is
  applied is what was checked.
- **`add-service` checks evals against the project they join.**
  `aegis add-service "ai[evals]"` on a project whose AI service already
  has a database was refused as needing one, because only the brackets
  were read. `ai[sqlite,evals]` on a LangChain project showed the plan,
  took the confirmation, then failed and rolled back. Both are now
  checked against the project's answers, before the plan (`ai_delta`).
- **A chat turn answers when its knowledge cannot be searched.** A turn
  with RAG failed outright when its collection was embedded by another
  model or the embedder was down. The turn is now answered without the
  retrieved context, and where nothing was found the model is told why
  (a stale collection among several included), as the `knowledge` tool
  already was; both read one `search_or_why`.
- **A search the index refuses says why.** Searching a collection
  embedded by a model the stack no longer uses was a server error: in
  Overseer with no results and no reason, from the API a 500. Overseer
  now says which collection and that it needs re-indexing, the API
  answers 409 with the same sentence, and an agent searching several
  collections skips that one as it does a missing one.
- **A big collection's folders share one listing.** In Overseer's
  collection drawer, each folder opened listed every file in the
  collection again to find its own. The drawer's listing is now kept
  a minute for the folders opened after it, and read again each time
  the drawer is sent.
- **A plugin that needs the embeddings server plans for it.** A plugin
  requiring `ai[rag,embed_server]` on a project that already had the AI
  service showed a plan without the inference component, then failed
  after it was confirmed. The plan now brings the component, as
  `aegis add-service` does. Where the project's own inference cannot
  serve what the plugin asks of AI (no embeddings server, or a local
  provider beside another engine), it is refused before the plan is
  shown.
- **A removal names what it leaves unused.** Removing the AI service
  left the inference component it brought, with only a general note
  that dependencies stay. `aegis remove-service`, and `aegis remove` of
  a component or a plugin, now name each component the removed part
  brought that nothing left in the stack uses, with the command that
  removes it. Nothing is removed on a guess: the answers do not record
  who added a component.
- **A component's wiring shows the containers it runs in.** Asked how
  inference is wired, the assistant drew the component and neither of
  its servers. A wiring card now draws a part's own containers as boxes
  under it (the worker's queue workers, inference's speech and
  embeddings servers), each saying how it was last sampled (running,
  exited); the Server's container stays off every card but the
  Server's.
- **A project name the shell would misread is refused.** `aegis init`
  took a name starting with a dash (`--help`) or ending in a newline.
- **A service with brackets no longer skips the component check.** With
  `--components` given, `aegis init` refused `--services auth` for a
  missing `database` but accepted `--services "auth[rbac]"` and added the
  database unasked. Both are refused now, naming what is missing.
- **`aegis menu` refuses what `aegis init` refuses.** It accepted
  `ai[embed_server,embed_in_process]`, which `init` then turned down.
- **The replay command names a Python version that is not the default.**
  The line `aegis init` prints to rebuild a stack dropped
  `--python-version`.

- **RAG is no longer left set to embed through a server the stack does
  not have.** `ai[rag, embed_server]` beside an inference component with
  nothing that embeds, and no OpenAI provider, is refused at `aegis init`
  and `aegis add-service`, naming what would satisfy it; `aegis remove
  inference` is refused while RAG embeds through it (`--force` removes it
  anyway) (#2245). A plugin that requires `ai[rag]` on a project
  without the AI service now gets what `add-service` would bring: the embeddings server or Ollama, and RAG
  embedding through it (#2246).
- **A big knowledge collection's drawer opens at once.** It sent every
  file's row and menu, shut folders included: 12 MB of HTML for 5,000
  files. Past 50 files it now sends its folders' lines, and a folder
  reads its files the first time it is opened (0.14 MB for the same
  collection) (#2233).
- **RAG's knowledge model tests pass in a stack with schema-qualified
  tables.** They made their own SQLite engine, which has no `scheduler`
  schema; they use the shared session now (#2222).
- **The voice picker's menu is the shared dropdown,** so it opens above
  when there is no room below and is not cut off by the dialog (#2234).
- **A stack on Anthropic (or Google, Groq) alone could not start.** The
  agent builder imports the OpenAI SDK for its OpenAI-compatible
  providers, and the package was installed only where one of those was
  chosen. Pydantic AI's `openai` extra now always ships.
- **A former engine's models leave the picker.** After `aegis add
  inference[llamacpp]` on an Ollama project (or a switch to
  `inference[no_chat]`), the old engine's catalog models stayed enabled
  with no server behind them. The local sync now turns them off, at boot
  too, and a local provider counts as installed only as the engine the app
  runs, so the Providers page and the picker stop offering the other (#2239).
- **The Flet inference card and modal on `inference[no_chat]`.** They drew
  an empty text engine (no model, 0 GB, an unavailable server) and polled
  it. The card now shows each server beside it, and the modal says how to
  add a chat model server, with no Models or Activity tab and no poll (#2238).
- **The starter eval no longer fails a model for reading twice.** "What is
  installed is read, not guessed" required exactly one `plugins` call; a
  model that read the list, then read it again for the directory, failed.
  It now requires the read, at least once.
- **The embeddings server has a health check.** Nothing checked it, so
  the system status and `health status` said nothing when it was down. It
  is now a sub-component of the inference check, beside the speech and
  hearing servers.
- **A row's options menu is no longer cut off at the foot of a table.**
  A table scrolls sideways, which clips it the other way too: the menu of
  a last row (of the only row, every time) opened into the clipped part.
  A menu its table would cut off is now placed on the window, in the same
  spot, and closes when its row scrolls (#2224).
- **A command on the host reaches the stack, not another process on the
  same port.** Compose publishes every port on `127.0.0.1`, but a host
  shell asked `localhost`, which is `::1` first where there is one: a
  process listening there on the same port answered in the stack's place
  (an embeddings server "not answering" while it was up). The host-side
  addresses (`API_BASE_URL`, the database, Redis, Ollama, llama.cpp, the
  speech, hearing and embeddings servers, the browser, Traefik) now name
  `127.0.0.1`, and `make serve` passes over a port that answers on either
  loopback (#2229).
- **A host shell finds the hearing and embeddings servers before
  `make serve` has resolved their ports.** With no `.env.ports` yet, a
  command on the host asked each on its container port: `localhost:8000`
  for the hearing server, which is the app's own webserver, and
  `localhost:8080` for the embeddings server, where a llama.cpp engine
  is published. Both are now asked on the port compose publishes them on
  by default; a server of your own keeps its port (#2223).

## [0.21.0] - 2026-11-21

### Added

- **Slow & locked keeps a week, by code.** What `db_activity` records (slow
  queries, lock waits) stays for `DATABASE_ACTIVITY_RETENTION_SECONDS` (a
  week by default) on one capped list, each record carrying its container's
  host and the service or component that owns its code. Overseer > Database
  > Slow & locked filters it by kind, by the Services picker Logs and Errors
  share, and by text; groups it by code site (count, time held in all and at
  most, last seen, processes); then lists the newest 200 rows, live. The
  database health check carries the last hour's eight costliest code sites,
  and the Flet tab shows the same groups.
- **Editable approval cards, and what an approval does after it lands.** A
  change type can let the reader correct a card before approving it
  (`ChangeExecutor.editable`, narrowed by `edits`, with `choices` drawing a
  select): the card offers Edit, the one dialog prefilled with what was
  proposed, and `change_queue.revise` revalidates the payload against the
  type's contract (also `POST /changes/{id}/revise`, and the agents' `revise`
  tool for "it is X, not Y" across every waiting card). `after_commit` runs a
  type's follow-up once the approval's transaction commits, over exactly the
  rows that action landed; `scan` names the stored pictures a card shows
  (`/partials/changes/{id}/scan`); `expire_naming` sets aside the waiting
  cards aimed at something about to be removed, saying why.
- **Memory writes are approval cards.** `save_memory` and `replace_memory`,
  and the new `update_memory` and `forget_memory` (a saved fact named by a
  quote of it), file a card on the change queue; nothing is remembered or
  forgotten until the user approves it. A batch card folds rows that say
  the same thing under one "Skip all"; a decided card folds to its outcome
  and says why; a card no longer in the queue says so instead of failing
  its load; `pending` redraws cards only when asked (`draw=True`).
- **Agents that extend another, and a guarded sandbox.** An agent row's
  `extends` names its parent, one level deep: the child's prompt goes
  first, then the parent's, and the tools, context modules and knowledge
  bases it leaves empty come from the parent; model, sampling and code mode
  stay its own. Code mode's scripts are held to `AI_CODE_MODE_MAX_SECONDS`
  (10 s) and `AI_CODE_MODE_MAX_MEMORY_BYTES` (64 MiB), one per user at a
  time, and a script that calls a write tool is told to call it directly.
  Every `*_cents` integer a tool or a script returns reaches the model with
  its `*_usd` beside it.
- **A chat that keeps its place.** Turns that fall out of the history
  window are folded on the worker into a running summary that rides ahead
  of the history; it moves only when the window's cut does, so a local
  engine's prompt cache holds between turns. Each replayed answer carries
  its steps (tool calls, scripts, card ids), so "try again" does not
  re-query; a day line marks where each day starts in place of a per-answer
  date. A conversation keeps the agent it was talking to: a follow-up that
  names none, or a call's look, answers as that agent.
- **Pastes and PDFs out of the thread.** Text over 2,000 characters and an
  attached PDF (read by the documents service, on the worker) become a
  one-line marker with a chip that opens them; `pasted` reads them back,
  for their owner only. The composer's accepted types, size and count come
  from the server. While the model is quiet the answer shows why and for
  how long ("loading - 12s"), read from the inference engine.
- **What a call costs, as it runs.** An engine priced by the minute is
  billed by the second; the call bar shows the running cost, voice and
  thinking, to an operator. Overseer AI > Costs gains Models (each model by
  what it was used for) and Calls (each call with the answers it handed
  off), and `ai costs` prints both.
- **What is inside a service, on a card.** Asked how a service is built,
  the assistant draws a path card with `inside`: the map's own zoom into
  that service, each piece in its lane. A service's wiring card now stops
  at its own lines and what its sub-services reach outside it, instead of
  every line its sub-services draw inside. A queue opens up into its tasks
  only on a wiring that holds it (Redis, the queue itself), and tasks
  calling a part are drawn from their queue: the AI service's wiring went
  from 125 lines to 25.
- **Papers and a desk.** A voice's working sound can be papers shuffled
  (`papers`) or keys and papers mixed (`desk`), beside key taps, in the
  chat, on calls and from the meetings bot; it starts only once a wait is
  long enough to notice.
- **A stage for a live call.** Beside the chat's phone, a full-screen page
  (`<chat mount>/stage`) holds the call on the same socket: the assistant's
  figure in the middle shows her listening, speaking and pulling data up.
  Once she draws a card she steps aside as a speaker tile (her name and the
  sentence she is on) and the card takes the stage, one at a time: a tab
  strip below names every card she drew, the one up underlined, and a
  click puts another up. A map shows at
  full strength there, and the part she names lights with what it joins,
  only the unrelated dimming (in the chat too). It carries on the
  conversation the chat had open, so the thread stays the record.
- **MCP tokens without auth.** With MCP and a database, the webserver
  serves `/mcp` and tokens can be made, listed and revoked (Overseer's MCP
  page, `mcp-tokens`, the token API) without the auth service. Such a token
  is the operator's: its calls act for `MCP_OWNER_USER_ID` and reach the
  admin reads, as stdio's do, and it is made on the CLI anywhere or on the
  local dev build. With auth nothing changes; a token made before auth was
  added is refused once it is.
- **`aegis init` from a checkout you name.** With `AEGIS_TEMPLATE_PATH` set
  to a clone of the repo, an installed `aegis init` renders that template
  and does not clone it from GitHub, as `aegis update` already did.
- **Voice that runs in the app.** `ai[voice]` can speak with Kokoro
  (`TTS_PROVIDER=kokoro`) and hear with NVIDIA Parakeet v3
  (`STT_PROVIDER=parakeet`) in its own process, on the CPU, with no key and
  no server. Their packages are opt-in (`uv add kokoro-onnx`, `uv add
  "onnx-asr[cpu,hub]" av`) and each fetches its int8 model on first use.
  Kokoro's 28 English voices are in the catalog, the voice designer and the
  Overseer's voice models, and usage is recorded at no cost.
- **A speech server you run.** `inference[kokoro_fastapi]` tracks
  Kokoro-FastAPI on the host, or as a compose service with
  `inference[docker,kokoro_fastapi]`, at `SPEECH_BASE_URL`, and the inference
  health check carries it. `ai[voice]` speaks through it as the
  `local_server` provider, with every voice it lists and no cost. Overseer >
  Inference > Speech shows the server whole: its version, model state,
  device, requests, memory and voices; Unload and Reload; each voice played
  from the server, with or without `ai[voice]`; and charts of its memory,
  its requests and how long each line took. `my-app inference speech`,
  `speak` and `speech-model`, and `/api/v1/inference/speech`, do the same.

- **A run says which agent ran it.** A runner says which agent it runs
  when it claims (the program its command starts, `claude`), the run keeps
  it (`runner_run.agent`), and Overseer > Runner marks each run, and each fold whose
  runs share one, with that agent's icon; the drawer names it beside its
  runner. `claude`, `gemini`, `opencode` and `cline` have an icon of their
  own (Claude Code's mark, the rest from the icons the web frontend ships);
  any other program, and a
  run answered in the app, get a plain mark.
  Runs a runner took before this recorded no agent: the update marks them
  `claude`, what the command a runner is given by default runs.

- **The runner is in Overseer.** Overseer > Runner lists the newest runs,
  each by what was asked: how long it took, what it cost and how it went
  (Waiting, Running with what its agent is doing, Answered, No answer,
  Done, Failed), under how the queue stands and what the last 7 days
  cost. Runs asked in one place of one action fold into a row that holds
  them (a meeting's questions; `data_table` rows that unfold can sit
  beside `flat` ones that do not). A run opens in a drawer with what came back,
  the worktree and session to pick it up with, and the prompt it was sent.
  Whatever asks a run says what a reader calls it (`runs.ask(title=...,
  source=...)`, two new columns on `runner_run`); meetings passes the
  question and its meeting, and the runner's revision names the runs
  meetings asked before, so an updated stack lists them by question too. `data_table`'s `status` cell takes
  a `sub` line, as a link does (`status_cell(sub=)`), and `rendering.chips` builds
  a filter's chip row. The component has a health check (runs
  waiting, runs a runner has, whether a runner is listening; a warning when
  a run waits and no runner that takes its owner's runs is listening) and
  the dashboard card and modal that go with it.

- **A run says what it is doing.** While a run of the runner component is
  going, the app keeps the agent's last step on it (`activity`,
  `activity_at`): the tool about to run and what it is on, or that the
  agent waits on someone; nothing once the agent ends its turn. Claude
  Code's hooks post each step to `POST /api/v1/runner/runs/activity`,
  signed with the runner's token, and the app finds the run by the agent's
  session, which every claimed run now has. The runner fills the hooks in
  where its command says `{hooks}` (the dev runner's defaults do), and
  `runner hooks` prints them for a session picked up in a terminal.
- **Runner tokens are an operator's to make on a stack without auth.**
  Making or revoking one over the API is let through only where an
  operator's change is (the local dev build), as MCP's tokens already were;
  both routes take the one rule (`get_token_holder`). The CLI is unchanged,
  and with auth a token is still its maker's own.
- **A run that is work: a worktree that stays, a session to pick up, and
  what it cost.** A run of the runner component can be asked on a branch and
  in a session (`runs.ask(..., branch=, session_id=runs.new_session())`). Its
  runner keeps the worktree on that branch (`<repo>-worktrees/<branch>`, or
  `--worktrees`), and the run says where from the moment it is claimed; the
  app knows the agent's session before the agent answers, so the work can be
  taken over from a terminal (`claude --resume <session>`); and a later run
  of the same session continues it (`--resume-command`). A command that
  answers with Claude Code's JSON result says what its session has cost, and
  each run keeps what it added (`cost` on the run). A command is given
  `--timeout` seconds (15 minutes by default) and is then stopped with
  everything it started; a claimed run is waited for twice that. The dev
  runner's default command names the session and asks for that result, so
  every answer has a cost; it still only reads (`--permission-mode plan`),
  and `RUNNER_COMMAND` with `RUNNER_RESUME_COMMAND` give a runner whose runs
  change code. What the runner and the app say to each other is declared
  once (`app/components/runner/protocol.py`).
- **A runner component: work the app sends out to a coding agent.** The
  queue of runs, the runner that answers them and its tokens were part of
  the meetings service; they are a component of their own (`aegis add
  runner`), so any service can ask a run of a coding agent, about something
  of its own (`runs.ask(..., kind=, subject_id=)`), without the meeting bot.
  Meetings requires it and asks its questions of it, as before. The commands
  and routes moved with it: `meetings runner` is `runner run`, `meetings
  runner-token` is `runner token`, and `/api/v1/meetings/runs` and
  `/runner-tokens` are `/api/v1/runner/runs` and `/runner/tokens`. A stack
  updated across the change keeps its runs and tokens (the migration carries
  them into `runner_run` and `runner_token`), and its dev service (now
  `runner`) still reads `.env.meetings-runner` and the `MEETINGS_RUNNER_*`
  names until they are moved to `.env.runner`. The dev service's container
  and logs moved from the Meetings page to Overseer > Runner.
- **llama.cpp in docker serves several models.** `inference[llamacpp,docker]`'s
  `llamacpp` service is a llama-server router, as `make llama` is on the
  host: it serves its download cache and `/models/local` (the
  `llamacpp-models` volume), one model in memory at a time
  (`--models-max 1`), and Overseer > Inference loads and frees each. It
  downloads `LLAMACPP_MODEL` on its first start and loads it under that
  name, so `AI_MODEL` is unchanged. `LLAMACPP_MODEL` is now a setting, so
  setting it in `.env` no longer stops the app booting.

### Fixed

- **`aegis deploy` keeps a server's own files.** The deploy ships the
  tracked tree with `rsync --delete`, so an untracked `secrets/` on the
  server was wiped on every deploy. `secrets/` is now kept, as `.env` is;
  `server.keep` in `.aegis/deploy.yml` names any other server-only paths;
  and the deploy and `aegis deploy rollback` list whatever `--delete`
  removed. A rollback spares the same server-only paths (it still restores
  `.env` and `data/`). Deploy output streams as rsync runs. `secrets/` is
  in the generated `.dockerignore`. (#2124)
- **`aegis remove` and `remove-service` refuse a part an installed one
  still requires**, naming it (`aegis remove runner` with meetings
  installed, or a service a plugin requires); `--force` removes it with a
  warning. Components, services and plugins share one check. The worker
  still takes its redis. (#2104)
- **`aegis add`, `remove` and `update` read a project's answers the same
  way.** An add on a project older than a question no longer saves the
  template's default as its answer (a pre-split meetings project kept
  `include_runner: false`); `update --dry-run` previews the answers the
  update will use; and every one of them turns on what an installed part
  requires, options included (`ai[sqlite]` brings the database; htmx turns
  deploy on, which adds the socket proxy), saying so. (#2106)
- **Switching a component's option on an older project brings its files.**
  `aegis add inference[llamacpp]` on a project generated before the engine
  files existed took them for deletions and brought none; it now lists the
  template at the project's own commit (from GitHub when `aegis` is
  installed from PyPI). An add no longer deletes an empty `app/main.py`
  (or any empty file it did not render). (#2127)
- **A model that points at the user table loads it.** Every process loads
  the app's full model metadata on its first ORM use, so `runner token
  create`, the change queue and MCP tokens no longer fail with
  `NoReferencedTableError` when the command imported only their own
  models. The runner's paths have one home in `protocol.py` for the
  router, the client and its hooks. (#2136)
- **Insights retries a passing ClickHouse 5xx**, three tries 5 and 10
  seconds apart; the PyPI collector's own copy of the query is gone, so it
  retries too. (#2125)
- **Postgres gets 256 MB of shared memory** (`shm_size`), so parallel
  vacuum and parallel queries no longer fail on Docker's 64 MB. The next
  deploy recreates the Postgres container once. (#2020)
- **A route that hands its work to its component's own module is thin.**
  `route.thin` counted only a service as somewhere to hand work to, so a
  route calling `app.components.runner.tokens` (where the CLI shares the
  work) was flagged. A component's module outside the API now counts; the
  map's Service step still counts services only. (#2108)
- **An Overseer drawer opened on an item that is gone stays closed**
  instead of reopening empty. (#2110)
- **Illiana's known debt survives a template rename, and writes are not
  reads.** A finding on a renamed function's `def` line matches its known
  entry, so a template update no longer flags it as new; `reads-in-queries`
  leaves out `delete`, `update` and `insert`. (#2019)

- **A link in a model's answer leads to a page or a mailbox, or nowhere.**
  Markdown a model wrote (a chat reply, a meeting answer, what a run came
  back with) kept a link's address whatever it was, so a `javascript:` or
  `data:` address would run as whoever clicked it. Those now render with
  no address; `http`, `https`, `mailto` and the site's own paths are kept.
- **The app keeps a page's worth of what a run came back with**, whoever
  posts it: the runner cut a long result before posting, but the app
  stored whatever it was sent.
- **A failed run reads as it was said in the dashboard's meetings pane.**
  It was rendered as markdown, which ate an error's stars and underscores;
  the web already showed it plain. (#2111)

- **Models.** A model that refuses `temperature` is retried once without it
  and never sent one again, on every provider; a local engine gets a
  600-second timeout and no retries (a retry re-reads the whole prompt);
  lab icons are fetched through `safe_fetch`; the catalog's lab lookups are
  batched. CLI hints name the project's own command, not `{{ project_slug }}`
  or `aidb`.

- **A map card in the chat no longer stalls the first open.** Drawing the
  Server opened up asked which services open up by reading every import
  between their pieces, and the parts report under it parsed every module
  on first use: seconds after each start or reload, with the page's loader
  creeping. Which services open up now reads their pieces alone, and the
  startup warm-up reads the parts report right after the model, off the
  loop, from what the model already parsed; two first asks wait on one
  build (`concurrency.once`) instead of each parsing it.
- **A killed dev webserver comes back.** With reload on, uvicorn's
  supervisor restarted the process serving requests only on a change: one
  killed (out of memory) left it holding the port with nothing serving it,
  every request hanging, and the container, its main process alive, never
  restarted. It now starts a new one at once and logs an error, which
  Overseer's Errors page shows; one that exited itself (code that fails to
  import) still waits for the change that fixes it. A live call dropped
  that way says so instead of hanging up in silence.
- **A killed dev scheduler or worker comes back.** The scheduler and the
  arq and taskiq workers reloaded under watchfiles' CLI, which restarts
  only on a change: one killed left the container up with nothing
  running. They now run under `app/entrypoints/reloading.py`, which
  restarts on a change, starts a new process at once when one was killed,
  and logs the error, as the webserver's supervisor does.
- **A container that runs out of memory is an error in Overseer.** The
  kernel's kill writes no log line, and the container's memory flag is
  inspect's, which the socket proxy refuses. The proxy now also answers
  `GET /events`, and the error collector records each of the project's
  containers' `oom` events on Overseer's Errors page, in dev and
  production, for every container (webserver, worker, scheduler).
- **No `InvalidStateError` when the webserver stops.** A followed log (or
  any Docker read through the socket proxy) cancelled as data arrived had
  uvloop settle anyio's cancelled socket wait, and the loop logged
  `InvalidStateError` on shutdown and hot reload. The deploy component
  guards anyio's wait so it settles only a future still waiting. `aegis
  update` brings it to an existing project.
- **A TaskIQ queue no longer fills Redis with finished jobs.** TaskIQ acks a
  finished job and leaves it in its stream, which has no TTL, so every job
  ever run stayed until Redis refused the next enqueue. Each worker now
  trims its streams once a minute to the oldest job still held; nothing
  waiting or running is dropped. A job that hung would hold that floor for
  good, so a TaskIQ job now ends at its queue's `timeout_seconds`
  (`WORKER_QUEUES`, 300s by default, 60s on `load_test`) unless its task
  names its own `timeout`; before, it had none. arq reads its `job_timeout`
  from the same setting, and a Dramatiq actor with no `time_limit` takes it
  in place of ten minutes. The Redis page no
  longer counts a job queue's last minute and hour from what it holds.
  `aegis update` brings it to an existing project.
- **A project's CI no longer counts as its clones.** GitHub counts every
  checkout as a clone, and a generated project's CI checked out in each of
  its five or six jobs on every push. One job fetches now and hands the rest
  a copy; CodeQL is a CI job, so `security.yml` is gone; and a new push to a
  pull request cancels the run it replaces. `aegis update` brings it to an
  existing project.
- **Local Whisper is no longer offered when it cannot run.** Whisper (Local)
  and faster-whisper were listed and accepted with their packages absent,
  then failed on the first transcription. Their packages stay opt-in; until
  added, the provider shows its install line in place of a Use, and the
  voice settings and the provider refuse it with that line.
- **A voice profile's hearing model brings its provider.** The profile form
  offered only OpenAI's models and kept the provider as it was, so saving a
  profile hearing through Groq or a local model asked that provider for an
  OpenAI model. It offers every hearing model now, each with its own
  provider.

- **A memory AI can move to a database.** `aegis add-service "ai[sqlite]"`
  (or `ai[postgres]`) on a project made with the memory backend refused it
  as a conflict, and there was no other way off the default. It is an
  upgrade now: the database comes with it, and every table, read, page and
  command the memory backend leaves out arrives, because those files are
  the AI spec's `ai_persistence` group rather than a hand-kept list in
  init's cleanup. The project keeps its framework and providers: an
  upgrade no longer writes a fresh install's defaults over what the request
  does not name. Asking for `ai[memory]` once persisted is satisfied;
  sqlite and postgres stay a conflict, since each holds data.
- **The scheduler's persistence follows the same gate.** Its memory-backend
  cleanup was a second hand-kept list that had lost two test files; init,
  add and remove now read the scheduler spec's `scheduler_persistence`
  group, and the `backend_variant` special case in `get_component_files`
  is gone. Init removes every selected part's off extras group in one loop,
  so rag's inline list went too.

## [0.20.0] - 2026-11-11

### Added

- **A storage catalog.** With a database, `stored_object` holds a row per
  object stored through `store()` in `app.components.database.stored` (key,
  size, content type), for a part's columns to key into. `release()` marks
  one in the caller's transaction; once the session commits, the session
  helpers purge what is marked and no row names (`app.core.storage.held`
  checks every `*_key` column and JSON document, in one statement, whichever
  part wrote it). Content-hash keys mean one file can belong to two parts, so
  deleting it for one took it from the other.
- **A plugin's worker names its memory.** `WorkerQueueWiring(..., memory="1G")`
  is the compose default for its `worker-<queue>` container, in place of the
  stack's 512M; `<QUEUE>_WORKER_MEMORY` still wins. A value that is not
  Docker's spelling is refused at the spec.
- **Hooks a plugin's Overseer page uses.** A section that is the thing itself
  is headed by the page's name (`page_titled`); `primary_button(...,
  filled=True)` is a page's one action, filled with the accent; the dialog
  is as wide as a table, a picture or a video marked `data-snug` (one marker
  where the table and the documents page each had their own); and the icon sprite carries
  `gif`, `film`, `photo`, `musical-note` and `exclamation-triangle`.
- **A service brings its own Overseer page and health check.** `OVERSEER`
  (an `OverseerPage`, `app.core.overseer_pages`) in a service's
  `overseer.py` names its page module, partials and when it shows;
  `HEALTH` in its `health.py` is its check. Both are found on disk at
  startup, so an app's own service needs no edit to framework files
  (`overseer_sections.py`, `routes/pages.py`, `component_health.py`), and
  a service with a page but no check is still on the rail. The framework's
  services now declare `HEALTH` too, and `component_health.py` lost its
  per-service blocks: run `aegis update` before `aegis add` or `aegis
  remove` of a service, or a project's old blocks import a service that is
  gone (remove) or miss one that arrived (add).
- **`range_chips(..., multiple=True)`.** A row of chips can be ticks instead of
  one exclusive pick: `days` holds the values ticked and the row is a
  `data-checklist`, so over a list it narrows the rows with no request
  (`data-facets`).
- **A case without its YAML, and the evals an agent can drive.** `ai evals
  add`, `POST /api/v1/ai/evals/cases` and "Make this an eval" under a reply
  in the Overseer's chat add one case to a dataset: the tools its turn
  calls or never calls, what its answer says and avoids. `--turn` (and
  `GET .../cases/draft`) draws it from a turn that happened, script
  included. The `evals` tool reads the datasets, the runs, why a run's
  cases failed and what changed between two runs; the assistant holds it
  and MCP serves it. An agent adds a case or starts a run by proposing
  `eval_dataset.add_case` or `eval_run.start`, which an admin approves.
  A change type can be an admin's (`ChangeExecutor(admin=True)`): filed,
  approved and named only for one.
- **`ai[evals]`.** Datasets kept in the database (`eval_dataset`, each
  its YAML as written), the shipped `evals/*.yaml` added at startup and
  by the `ai evals` commands where the database has never had the name,
  and a row still as seeded following its file when the file changes,
  so one edited or deleted in the app stays so; `ai evals import
  [--replace]` and `ai evals export`, `POST /api/v1/ai/evals/datasets/import` and `GET .../datasets/{name}/yaml`,
  and Import and Download in the Overseer bring YAML in and out (#2028).
  Evals need a database backend: `ai[evals]` on memory is refused. Each
  case one real turn scored on the tools it called (`ToolCalls`, `ToolOrder`) and its
  answer (`AnswerAvoids`, `Judged`). A case's script plays without a
  model, and the starter dataset plays in the project's tests. `Judged`
  is metered as `eval_judge`, and a run reports to Logfire as `evals`
  when a token is set. On a database-backed stack `record_run` keeps a
  run (`eval_run`, `eval_case`, `eval_score`) and deletes its
  conversations, each check's rule in words, each case's cost and the
  dataset's SHA-256; `queries.compare` names the cases that changed
  between two runs (flipped, a rule changed, added, removed) and whether
  the dataset did. `ai evals run|list|show|compare`, `make evals`, and
  `/api/v1/ai/evals` (a run started there is a job, on the worker where
  there is one, reporting each case as it starts); `make evals-ci` plays
  every dataset's scripts. Every check, Pydantic Evals' own included,
  reads in words, and a case's `metadata.why` says why it is there.
  Overseer > AI > Evals is three tabs: Datasets (each in a row; one opened
  on its cases, their last result and a Run on a model picked from the
  catalog, followed as it goes), Runs (filtered by dataset and model; a
  run opened on its cases, failed first, each with its answer, its checks
  and its tool calls) and Compare (only what changed, flips first, both
  answers side by side). The project's `CLAUDE.md` says a regression
  found in the logs ships with the case that would have caught it.
  `ai evals generate` (and New dataset on the Datasets tab) has the
  model in force write a dataset, told what the assistant is told (its
  prompt, the app's map), the app's tools and their arguments, what the
  datasets already ask (it repeats none) and, with `--like`, a dataset to write like; each case runs
  once on that model and is kept only if it passes, with the script its
  turn took, then only if that script passes as CI plays it; the dataset
  is kept once, at the end (`POST /api/v1/ai/evals/datasets` starts
  the same job). A dataset's page deletes it, once confirmed
  (`DELETE /api/v1/ai/evals/datasets/{name}`); its kept runs stay. The CLI,
  the API and Overseer each read, write and delete datasets
  (`ai evals datasets`, `ai evals delete`, `GET /api/v1/ai/evals/datasets`). A scripted run leaves out the checks that read spans,
  and a case left with no check fails instead of passing unchecked. A script
  plays in the code mode it was recorded in, whatever the agent is set
  to now.
  `evals/system.yaml` asks what the app is made of, how it is doing,
  what broke, and what it cannot see. `Judged` is shown what the turn
  read (its tool calls and their results) beside the answer, and
  `ai evals run` names each failing case with every check that failed and
  why. Eval turns read as an admin, so `/api/v1/ai/evals` is admins
  only, and are not told what is wrong right now, so a case scores the
  same whatever the app's health. A scripted run leaves out the checks a model grades, and the
  generated CI's `Evals` job scores every dataset on a real model once
  `vars.AI_MODEL` is set (`vars.EVALS_RUNNER` for a self-hosted runner
  beside Ollama). Pydantic AI only. (#2004, #1161, #1162, #1163, #1164,
  #1165)
- **A second layout can be interactive.** `base.html`'s htmx, Alpine and
  stylesheet head, its body kit (loading bar, icons, toasts, dialog,
  drawer, `app.js`) and the chat scripts are the `layout.html` macros
  `interactive_head`, `interactive_body` and `chat_scripts`, so a
  public site's own layout can host a chat mount. `ChatSurface.approvals`
  leaves the change queue off a mount whose agent only reads, and
  `chat_action(slug)` (the AI facade) is the one spelling of an agent's
  chat turn in the ledger, for its recorders and a budget. `fold` moves
  from the deployments page to `layout.html`.
- **The assistant can research on the web.** `web_search` (Brave, keyed,
  cached, budgeted; off when `BRAVE_API_KEY` is unset) and `read_page`
  (a guarded GET of public hosts only, `app/core/safe_fetch.py`), granted
  to the default assistant. One HTML-to-text home, `app/core/html_text.py`.
  (#1997, #1998, #2000)
- **A shared picture keeps what it showed.** Each picture shared in chat
  is read once on the worker (`read_photo_task`) and kept in the user's
  paste index, so a later turn knows what it showed, and a picture can be
  shown mid-call. (#2036, #2037)
- **Deploy on merge.** `aegis deploy-cd-setup --on-merge` deploys every
  merge to main once its CI run passes, at the commit CI tested, rolling.
  (#2003)
- **`SERVER_HOST`.** `aegis deploy` stamps the server's address into its
  `.env`, so Overseer's DNS section has an address for a new A record.
  (#1994, #1996)
- **One graph walker.** `app/core/graph.py` (`node`, `neighbors`, `paths`,
  `touching`, `node_id`, `parse_node_id`) walks any graph whose nodes have
  an `id` and edges a `source` and `target`; the twin uses it. (#2001)
- **Public forms carry a honeypot.** Register and forgot password have one
  hidden input; a filled trap gets a real submit's response and nothing
  else (no account, no email), and is logged. (#2026)

### Changed

- **Overseer > Database.** Transactions reads like Logs: dense rows, one
  line per value with the full one on hover, the SQL a click away to copy.
  Activity is renamed **Slow & locked** (`?section=activity` still works).
  (#2014, #2023)
- **A chat card charts a share as a percent**, not a count. (#1996)

### Fixed

- **`aegis add-service ai[sqlite]` brings what other parts gate on it.** A
  file one part owns but gates on another (finance's analyst endpoints, the
  htmx approval cards) was only re-rendered when already on disk, so adding
  a persisted AI later left the routes that import them failing `make
  check`. A file whose own gate the add turns on is now created; one the
  project deleted stays deleted.
- **`aegis remove-service ai[sqlite,evals]` removes ai.** Removal kept the
  options on the name, so the service's files stayed while its dependencies
  went, and `make check` failed on every import. The options are now
  dropped wherever a removal starts: the name alone says what to remove.
  `aegis add` and `aegis remove` also take a service with several options
  (`ai[sqlite,evals]`) as one service instead of failing on "unknown
  component ai".
- **The system map draws no scheduled job without a scheduler.** A
  service's jobs showed as running on the worker, which never runs them.
- **Evals on a dramatiq worker.** Both evals tasks were registered through
  one `dramatiq.actor(...)` decorator, which keeps the first task's name, so
  the second registered it again and every queue import failed. A dramatiq
  worker with `ai[sqlite,evals]` is now a stack in the matrix.
- **Worker: a queue still starting jobs is busy, not backed up.** Backed up
  now means its oldest job waited past `max_wait` and no job started in
  that time (Redis 7.2+ `XINFO CONSUMERS`). (#2002)
- **Deleting a context module takes its entries with it**, whether or not
  the database cascades (SQLite with foreign keys off left them). (#2025)
- **Overseer DNS: a delete says what it stops.** The wildcard: subdomains
  without their own record; any other record: it stops pointing at its
  value. (#2024)
- **A live call's socket reads its viewer once**, through `Depends`, as the
  call does: with sign-in off the second read was an N+1. (#1916, #1999)
- **`aegis add` and `remove` leave `make check` green** (#1424). The
  `alembic/` directory a project's first migration brings made ruff count
  the `alembic` library first-party and re-sort every module importing it;
  generated projects now pin it there (`known-first-party`). The bootstrap
  formats the `alembic/env.py` it writes, which landed after the add's
  format pass. A memory scheduler no longer creates an empty `alembic/`
  that failed the revision check beside the database's own models. Removing
  the last service or plugin takes `services_card.py` with it, as init does.
- **A plugin's migration data runs, and after the database component's.**
  A plugin's `data_sql`/`data_body` was dropped (only the built-in registry
  was read), and its revision could point at a component table the project
  had no revision for yet; `aegis add <plugin>` now writes the database
  component's revision first and the plugin's data into its own.
- **`aegis add` writes only what the component changes** (#2029). A file the
  add does not change was created whenever it was missing, so an add run
  from a newer template than the project's (the same version string passes
  the version gate) created every file that template had added, without
  the changes to the files they go with. Those now come with `aegis
  update`, the always-on skills for a project that predates them among
  them; the migration skill comes with the add that brings the first
  migrations, not with any later one. The scheduler/worker shared tests
  are gated in their templates, so the add that brings either writes
  them (init used to remove them in code the add never mirrored).
- **Overseer > AI > Usage, and `GET /api/v1/ai/usage/stats` with a
  `start_time`, read empty on Postgres**: a timezone-aware bound met a naive
  timestamp column and Postgres refused it. The page now passes the naive
  UTC midnight every other window uses (`ranges.start`), and `within()`,
  the window every query shares, takes any aware bound to naive UTC.
- **The system eval "what the app is made of"** judges whether the backend
  is named instead of matching the word "backend", which a real model as
  often calls "an HTTP API".
- **Temperature on reasoning models** is decided from the model's
  pydantic-ai profile, not a list of name prefixes: a model reasoning by
  default (o-series, gpt-5, gpt-5.5+, gpt-6) gets none, so pydantic-ai no
  longer warns on every call, and gpt-5.1 to 5.4, which reason only when
  asked, keep the configured one.
- **Usage recording** reads pydantic-ai's `RunUsage` as the property it
  is, without the deprecated call that warned on every turn.
- **`aegis add htmx` on an AI stack without voice** no longer writes the
  voice partials (`chat_voices.py`, `chat_live.py`), whose imports need
  `ai_voice`. A file listed under two extras groups now needs both when
  the second is an option (`ai_voice`, `ai_evals`), not only a part.
- **One agent's budget counts that agent.** `BudgetGuard` on one agent's
  action matched every agent whose slug began with it (`finance-analyst`
  counted `finance-analyst-deep`); a family is a prefix ending in `:`.
- **A link into a fold opens it**, as one into a hidden tab already did,
  and so does arriving at an address that names it.

## [0.19.1] - 2026-11-06

### Added

- **Overseer > Deployments > DNS.** The records on `BASE_DOMAIN`, listed
  and changed at the registrar (Porkbun). Add, edit in place and delete
  from the page, each audited. The `dns` CLI and the page now share one
  module, `app/services/ops/dns.py`. (#1985)

### Fixed

- **`aegis update` no longer stops on an older plugin answer.** A project
  whose `_plugins` answer predates `agent_tools` failed to render 0.19.0.
  (#1990)
- **Secrets offers a key only where this stack can use it.** An AI
  provider whose SDK is not installed has no row, unless it holds a value,
  so a saved key can still be removed, or it is the active provider, so
  its key can still be set. `Secret` gains `offered` for this. (#1986)
- **Mistral and Cohere read as installed on LangChain.** Their LangChain
  clients bring no `openai` SDK, so the provider check called a working
  provider missing. (#1986)
- **A shell's twin has a plugin's services.** Outside the webserver
  nothing had registered them, so a plugin's service had no node and no
  owner. They now come from `.copier-answers.yml`. (#1982)
- **`job_execution` has its `(job_id, started_at)` index on a project
  from 0.18.** Updating adds it, and a project that already holds it no
  longer drifts. (#1973)
- **`make check-queries` passes on Postgres projects.** The shipped
  baseline is recorded on SQLite, and query shapes now drop schemas, so
  the two match. (#1974)
- **`aegis add htmx` brings the web frontend's images and fonts,** so the
  favicon no longer returns 404. (#1975)
- **A `.env` copied from `.env.example` boots with ingress and TLS.**
  `DOMAIN` and `ACME_EMAIL` left the example: compose reads them from
  `.env.deploy`, and `Settings` refuses them. (#1977)
- **`aegis plugins create` takes `--repository`.** Without it,
  `pyproject.toml` gets a commented Repository line to fill in, rather
  than a guess at someone else's. (#1980)

## [0.19.0] - 2026-11-05

### Added

- **`aegis menu`: the generator's menu as JSON.** It prints every
  component and service, what its brackets take, and what each requires,
  recommends and conflicts with, read from the specs. Given `--components`
  and `--services` it answers the `init` command that builds the
  selection, or the rules that refuse it and the components that would
  satisfy them (exit 1). The release workflow uploads `menu.json` beside
  the wheel on each GitHub release. (#1948)
- **Calls are their own switch.** `ChatSurface.calls` says whether a
  mount's users may call, on what the install calls with, so a signed-out
  visitor can call without the model and voice controls. `None` follows
  `operator_controls`, so existing mounts behave as before. A caller
  without the controls is not shown the engine or the call's cost. (#1945)
- **Bounded calls.** For mounts where someone other than the operator
  pays for the minutes: `longest_call` cues the assistant to wrap up and
  then ends the call, `idle_seconds` sets the mount's own quiet,
  `call_check` is asked after each saved turn, and `on_call_end` runs once
  for every call the gate let through. The page shows the reason under the
  composer, so the conversation carries on in text. (#1945)
- **`AI_CHAT_SHOW_CALLS`.** When off, a chat's step trail says what each
  step is doing, not its raw call, live and on reload, on every surface.
  (#1955)
- **Page actions.** A chat mount can declare its pages by path
  (`ChatSurface.pages`), each with the parts an agent may scroll to,
  highlight or act on. On a declared page a turn or a call is offered
  `page_action`, which checks the target, action and value against the
  declaration. Off one there is no tool and no word of one. No mount
  declares a page by default. (#1946)

### Changed

- **`aegis init` is stricter.** Its checks now live in one place,
  `aegis.core.selection`. It refuses brackets it used to pass through
  (`database[mysql]`, `redis[x]`), reports a malformed name instead of a
  traceback, and refuses a persistent scheduler on a database of another
  engine, as `aegis add` already did. (#1948)
- **A deploy whose backup failed now stops.** It used to carry on with
  nothing to roll back to. `--no-backup` is the explicit way past. (#1970)
- **`health probe` can fail.** It used to pass whenever the process was
  up. It now exits 1 when the API does not answer or a component is
  unhealthy; a warning still passes. (#1978)
- **`health status` reads `/health/detailed`.** From a worker or scheduler
  container in production it now gets a 401 or 404, as `--detailed`
  already did. (#1978)
- **The health API's `status` can be `warning` or `info`.** On
  `/health/detailed` and `/health/dashboard`, and it now covers host
  metrics, matching `overall_healthy`. (#1978)
- **Overseer > Resources.** The stack and free split moves into the CPU
  and memory chart headers, legends remember hidden lines, a needs-attention
  card replaces the containers table, and a load-cost bar chart joins the
  grid. (#1955)

### Fixed

- **A fresh SQLite stack creates every table.** `init_database()` imports
  every model first, so a foreign key finds its target. With AI and the
  scheduler, the scheduler used to come up unhealthy. (#1978)
- **`health status` tells a warning from unhealthy.** The tree guides hold
  at every depth and the label colon comes from the locale. (#1978)
- **The webserver reaches its own API on loopback.** `API_BASE_URL`
  defaults to `http://localhost:${PORT:-8000}` in the webserver container,
  so operator reads pass from inside it. (#1978)
- **Overseer's section nav fits a phone.** It is one scrolling row with
  the current section in view. (#1978)
- **Deploy commands tell a failed call from a no.** `storage check`,
  `deploy-backups` and the Overseer's backups, history and events refuse
  with the reason instead of reading a failure as "none". `aegis deploy`
  no longer skips the backup as a first deploy when the connection drops,
  and `aegis deploy-rollback` checks the backup before `compose down`. A
  Postgres backup with no dump warns. (#1970)
- **Overseer Code leaves out what it cannot open.** An unreadable folder
  is skipped instead of a 500, and `backups/` is out of the code page, the
  source index and RAG. (#1970)
- **Sessions name iOS browsers.** (#1970)
- **An arq queue no longer reads Offline while it works.** `cpu_bound`
  runs in a one-process spawn pool instead of a thread, which starved
  arq's poll loop. Waiting no longer counts running jobs, and Running is
  counted across every process. (#1965)
- **Running falls as jobs finish.** It used to drop only at the next
  refresh, up to 15 seconds later. (#1969)
- **A changed image or video gets a new URL.** `static()` adds `?v=<mtime>`
  to a file the asset build does not hash. (#1967)
- **Worker and Scheduler pages at narrow widths.** The queue card stays
  compact when it stacks, and the Jobs and History tables wrap so Status
  stays in view. (#1966, #1968)
- **The Overseer link is the right port.** `aegis init`, `add-service` and
  `deploy` print the port `make serve` will publish. (#1955)
- **Overseer page position.** A new page opens at its top, and a pager,
  filter or chart window keeps its place. (#1955)
- **Smaller Overseer fixes.** The Server overview shows its status card
  only when there are no containers, the Scheduler clock stays in its
  column below `2xl`, and a wiring map opened larger is zoomed to fit its
  dialog. (#1955)

## [0.18.0] - 2026-11-03

### Added

- **A service's own ways in go through its facade, and the check says
  so.** A new gated parts rule, **Its own ways in through its facade**
  (`parts.own-facade`), flags its router, a tool or job, the CLI or a page
  importing its own `domains/`, `queries` or `models`. `patterns check`,
  `ontology node` and Illiana's review report it, and the map's red
  "skips the facade" line is now that rule's finding rather than its own
  guess from lanes. Every service now follows it: each one's callers
  import through its facade, which offers what they used (finance's
  `recompute_snapshots`, ai's voice catalog, insights' `Project`, and
  so on). (#1933)
- **A live call on a mount bound per request.** A call now runs its
  mount's `bind`, the signed-in owner and the mount's `gate`, as a typed
  turn does, so an app's chat for its own users can take calls: the call
  is that user's, about what they are looking at, and refused when the
  gate refuses (a spent budget). The session lookup works on a socket
  (`get_session_token`), and the meeting bot's live voice is its meeting
  owner's. (#1672)
- **Illiana reads a meeting whole.** One `meetings` tool replaces
  `meetings_search` and `meetings_series`: asked nothing, the series and
  the latest meetings; a series in full with its meetings; a meeting in
  full, its notes and every line said; or a search. A grant of either old
  tool is left in place and does nothing. The transcript tab copies the
  call as plain lines. The CLI reads them too: `meetings search` and
  `meetings series [ID]`, and `meetings show` prints the notes. (#1932)
- **The meeting bot behaves in a room.** It answers only its meeting's
  owner by default, and stops the moment it is told ("stop", "be quiet",
  "never mind"), even inside a longer line. Talked over, it goes quiet
  where the room heard it to and keeps the rest; "go on" said to it alone
  resumes, and a new question replaces what was kept. A caption naming
  it, replying to it or talking over it wakes it within a fraction of a
  second. A question begun over it is asked only once said in full, and
  it answers in a sentence unless asked for more. (#1904, #1905, #1912,
  #1930)
- **A context module can hold its own text for each subject.** A
  `per_subject` module keeps a row per subject (`context_module_entry`),
  rendered after its static text for the turn's subject, every module's
  in one query; `set_context_entry` and `get_context_entry` write and read
  it. (#1927)
- **A call shows it heard you.** Between the end of your turn and the
  first word of the answer the call bar reads working, with the status
  line and the typing sound, and a call looks the follow-up up rather
  than offering to. (#1928)
- **Generated CI: Illiana reviews each pull request.** Projects get an
  Illiana job: `patterns check --strict` on the changed files against the
  base branch's own findings, one comment per PR (`patterns review --pr
  N`), and a verdict that fails the job only with `ILLIANA_BLOCKS=true`.
  (#1909)
- **`aegis deploy-cd-env`** pushes `.env.deploy`, verbatim, as the
  `DEPLOY_ENV` secret, and the deploy workflow writes it back before
  deploying, so a deploy from Actions ships the production env. (#1907)
- **Deploys from Actions are rolling** by default (a "rolling" box on
  Run workflow; a tag push always rolls). (#1911)
- **`S3_PUBLIC_ENDPOINT_URL`**: presigned links are signed for the
  address a reader can reach, so "open the object" works in the dev
  stack. Empty keeps the old behaviour. (#1898)
- **Workers read the twin from Redis.** The webserver keeps the twin it
  builds in Redis; a process where nothing registered (the meetings
  worker) reads it instead of building its own, 248 to 160 MB idle.
  (#1912)

### Changed

- **Memory modules are context modules.** The table, the agent column,
  the Overseer and Flet tabs, the CLI group, the API paths and the docs
  say context module now; the agents revision moves the rows over, ids
  included. Saved memory keeps its name. (#1926)
- **Meetings search matches any of the words.** Those with more of the
  words come first, then the newest meeting, so a question asked whole
  finds the lines that answer it; every word used to have to be on one
  line. (#1932)
- **`GET /api/v1/meetings/{id}` returns the meeting in full** (the
  `MeetingRecord` the admin's read returns: its notes and every line), not
  the bare row; the row is now under `meeting`. (#1932)

### Fixed

- **The deploy workflow runs on a GitHub runner.** It needed a global
  `aegis` and a deploy config the checkout never had; it now runs the
  aegis-stack the project is on (`uvx --from git+...@<ref>`) with the
  config `deploy-cd-setup` pushed. (#1906)
- **No duplicate-key ERROR per scheduled job on every start.** Postgres
  logged one for each code-defined job re-added at startup; the job store
  now checks before inserting. (#1905)
- **The map no longer flickers while a node is hovered.** Each live frame
  swapped its nodes in lit and dimmed them only after htmx's settle delay,
  so the nodes a hover dims flashed back every frame; they now dim as the
  frame is swapped in, before it paints. (#1933)
- **A revision applies over tables startup already built.** Startup's
  schema recovery, or a plugin's `create_all`, can build a model's tables
  before the revision that creates them runs; the revision skipped the
  tables but created their indexes again and died before it was stamped
  (`index ... already exists`, `DuplicateTable`), so every `make migrate`
  after failed the same way. A new table's indexes are now
  `if_not_exists` as the table is. (#1902, #1935)
- **`aegis add` brings back an import a merged block needs.** A shared
  file the project had edited was merged against the raw template, so an
  import the project's own lint dropped at init (`Any` in `config.py`,
  used only by the database block) read as the user's edit and stayed
  dropped while the block arrived, leaving a module that does not import.
  The template's renders are now linted as the project was before the
  merge, by `aegis add` and `aegis update` alike. (#1901)
- **A JSON list or dict column can be added to a table with rows.**
  A field given `sa_column=Column(JSON, nullable=False)` and a
  `default_factory` stopped `migrate_gen` with "NOT NULL with no
  default"; its rows are now backfilled with `[]` or `{}`. `make
  migrate-fix` backfills the same way, so it also covers JSON fields, a
  default with a quote in it, and an existing server default, all of which
  wrote a broken revision before. A required boolean added to a Postgres
  table is backfilled with `true`/`false`, not `1`/`0`, which Postgres
  refuses. (#1925)
- **A pending change whose target moved says why, and can still be
  rejected.** A card `describe` now refuses (its post deleted, its target
  locked) took its whole group down: the pending list errored, the card
  could not be rejected or withdrawn, and "Approve all" approved nothing.
  It now reads "No longer applies" with the reason. One approval that
  fails at flush is undone alone, in its own savepoint, instead of
  rolling back the batch's others. (#1913)
- **A button cannot be given two types.** `action()`,
  `primary_button()` and `menu_item()` write the button's `type` themselves, so one passed
  in `attrs` was a second attribute the browser ignored: a submit button
  that silently never submitted. They now refuse it, naming the call.
  (#1903)

## [0.17.0] - 2026-10-28

### Added

- **Overseer fills Illiana's knowledge base, and the workers embed.** A
  collection is filled from Overseer by upload, by a path the server
  holds, or by parts of this app picked from the twin; indexing runs as a
  background job a batch of files at a time, its progress pushed to the
  collection's drawer. With a worker, each batch is read, chunked and
  embedded on the system queue (arq, TaskIQ, Dramatiq) and the vectors
  come back through Redis; only the webserver opens Chroma. PyTorch's
  threads follow the container's CPU quota. The drawer gains a files table
  with a per-file menu (Open in Code, Re-index, Remove), and file icons
  come from VS Code's Material Icon Theme. (#1892)

- **Illiana knows what the index holds.** The RAG service becomes her
  general knowledge: `knowledge_base` rows record what the index holds,
  the `knowledge` tool searches the bases an agent is given (Illiana gets
  `default`, what `rag index` fills), and a source is added or removed one
  at a time (`POST`/`DELETE /rag/collections/{name}/sources`). Every `/rag`
  route now asks who is asking: reads need a signed-in user, changes an
  admin. Re-adding a shrunk file leaves none of its old chunks. (#1874)

- **Each service says what it holds.** A service declares `AGGREGATES` in
  its `aggregates.py`: counts and sums by label over one of the app's
  windows, figures only, app-wide. One admin `aggregate` tool lists them
  and reads one, cached for a minute. Twelve so far: scheduler runs, AI
  spend, sign-ins, blog posts, sentiment, changes, meetings, research,
  insights and finance spend among them. (#1838, #1841)

- **Reads and tools hand back models.** A function that takes a session,
  and every registered tool, returns a frozen typed model, never a dict;
  `patterns check` gates it (`returns-model`). Code mode's stubs are typed
  from the models, and `Refused` is a refusal an agent corrects from.
  (#1850, #1859)

- **Voices say the stack's names right.** One pronunciation list (Traefik,
  PostgreSQL, htmx, Pydantic, uvicorn and the rest to start, as rows edited
  from the voice dialog or `/voice/pronunciation`) is used by every path
  that speaks: read aloud, the meeting bot, previews and live calls. (#1843)

- **A plugin grants its tools and declares their effect.**
  `PluginWiring.agent_tools` names each tool with its effect (`read` or
  `writes`); the declaration is the grant, feeding the default agent's
  tools, `MCP_TOOLS` and the generated project's tool test, so a plugin's
  tool is used, not only registered. (#1887)

- **A plugin ships its queue's concurrency.** A `worker_queues` entry may be
  `WorkerQueueWiring("media", concurrency=2, max_wait_seconds=900)`, so a
  heavy queue no longer gets the light default of ten; a bare name keeps
  the project's default. (#1885)

- **A plugin adds system packages and build steps to the image.** The
  Dockerfile gains two fixed hooks and plugins contribute data:
  `docker_packages` (apt packages, deduplicated) and `docker_steps` (the
  plugin's own build scripts), both above the source copy. A diverged
  Dockerfile never needs touching to add or remove a plugin. (#1884)

- **A new plugin is scaffolded with its release workflow.** Tag-driven, as
  the reference plugin's: an rc tag publishes to TestPyPI, a bare tag to
  PyPI with attestations, through Trusted Publishing, after `make check`.
  The `create-plugin` skill says how to set it up and test CI locally.
  (#1889)

- **The Flet dashboard, polished.** Logs get a toolbar (level, order,
  services, search) and lines that keep one edge, and fill the popup or
  tab they are in. The Container table sizes its columns so a name reads,
  a row opens to its image, and an opened row stays open. The Server
  Overview leads with the container's live CPU, memory, network and disk
  charts, as htmx's does. A meeting or series reads as tabs, each part in
  a card, speakers in htmx's colours, the transcript wrapping. Secrets and
  Settings are tables on tabs of their own. The stack list scrolls inside
  the window and keeps its place on a refresh. (#1894)

- **The meeting bot's card presents what it is working on.** While
  anything is in flight, its camera card is about one request: the agent
  small at the top left with its state and step count, the question as
  put as the headline (her name and fillers off, a question mark on a
  question), what Illiana is doing a step of her turn at a time and saying
  meanwhile, then her answer in brief on a panel while she says it and a
  few seconds after. Other requests are pills along the foot (next, and
  her last answers that looked something up), a line put to her shows as
  it is heard, and the bottom right is left clear for the host's own
  picture. Drawn at 1280 by 720. In a call she is told it is a meeting
  (over her own prompt, in place of a one-to-one call's manners): asked
  whether she can hear, she says yes instead of searching for proof, and
  she leads with the answer, then the counts, names and times behind it.
  On her way in she waits up to fifteen seconds for Meet to draw its
  captions button, and her own words heard back through the asker's mic
  are told as her echo by all she said while it was captioned (both
  captions grow together), so she no longer answers her echo.
  Captions Meet had not offered when she joined are turned on later,
  captions an account kept on from its last call count as on, and they go
  on before she posts in the chat, so she hears from the moment she is in.
  A control whose label Meet has renamed falls back to Meet's keyboard
  shortcut (captions, the chat), and what the bot did on Meet's page is
  kept per meeting (`meeting_bot_step`: each control, how it went, the
  page's buttons where its label was gone, and why it left), shown as a
  strip on the meeting page and in Overseer's drawer. A tool says what a
  call of it is with `register_tool(..., doing="...")`; any listener can
  hear an agent's steps through `app.core.steps`. "Let me look that up"
  is said only once she starts looking something up, never on a timer, so
  "can you hear me?" is just answered. A voice set to GPT-Live (which
  never answers a question put as text) no longer leaves her silent in a
  call: she answers typed and said instead (live needs a realtime engine,
  such as `gpt-realtime-2.1`). One place in the bot now follows each
  question put to her from heard to said, and the card, her mic and her
  echo all read it: an answer stays on the card until she has said it,
  her mic opens once a question is put to her and closes once her answer
  has played (it no longer mutes between sentences, which cut each one's
  start), each step goes under the question it is a step of, and her own
  words heard back through the asker's microphone while she talks are her
  echo, not their reply (she answered twice), and one question Meet
  captions twice is asked once. A run changing in the bot's
  own process wakes it at once (`actions.changes`), so her answer is said
  and shown as it lands rather than on the next look; awaiting it no longer
  looks twice a second, and each look reads where the bot is in one call to
  the page instead of bringing back the whole page's text.

- **A worker queue can start what its jobs need.** A queue module's
  `STARTUP` steps run once its worker has started, on every backend (arq,
  TaskIQ, Dramatiq). The meetings queue builds the twin (her map) there, so
  no call waits seconds for its first build.

- **The composer says what she runs on.** Its chips are the agent (opening
  its editor), the chat model, and what calls run on ("Calls: GPT Realtime
  2.1"). The Models dialog lists chat models only, so its one check says one
  thing; the realtime models a call can reach are picked in the voice
  dialog, beside the voices, and set the engine live calls and meetings use.

- **A line naming a part of the system offers what it is.** On a
  meeting's transcript, a line that names a part the stack has (the
  "finance service", "Redis", "the scheduler", "Plaid") gets a chip:
  asked, Illiana says what that part is and draws its wiring, as "What's
  this about?" does. Matched by name, strict, with no model reading the
  talk (`app/services/meetings/domains/actions/heard.py`).

- **"What's this about?" on any line of a meeting.** On the meeting
  page and in Overseer's drawer, live or after the call, any line can be
  asked what its speaker is talking about: Illiana answers under it, on
  the asker's page alone, and where it is a part of the system she draws
  its wiring and links to it in Overseer. The API asks the same
  (`POST /api/v1/meetings/{id}/lines/{line_id}/about`). "Ask AI" on a
  question is now "Ask Illiana".

- **The meeting bot joins quietly.** It announces itself in the chat
  only (the notice that what is said is transcribed stays), no longer
  aloud, so its joining does not cut into the call; it speaks only to
  answer.

- **Illiana answers live in a call.** Where a live engine is enabled, a
  question put to her in a meeting goes to a realtime session the bot
  opens as it joins (her own agent, tools and all), and her answer is
  heard as she makes it, streamed into the call, instead of after a chat
  turn and a separate speech step. It is still kept on its moment and
  posted in the chat; without a live engine she answers as before. The AI
  service gains `live_voice`: a live call put questions in text, its
  audio handed to the caller.

- **Hey Illiana.** Put something to the meeting bot by name ("Illiana,
  how many workers are there?", "Hey" optional) and Illiana herself
  answers in the call, with her own tools (the twin among them): the
  answer is posted in the chat at once and said aloud a sentence at a
  time, with a "Let me look that up." first when she is slow. Such a line
  is a moment of its own, "Asked by name", answered without being asked
  for. The name is matched loosely, since captions misspell it; she waits
  for the speaker to pause before taking the question, and what the
  person she answered says straight back needs no name. A new agent
  switch, **Answers anyone**, beside Camera in both Overseers' Agents
  tab, limits who may ask to the meeting's owner. Ask AI is now Illiana
  too; the `meeting-answers` agent is gone.

- **Each voice wears its provider's logo.** In both Overseers' voice
  editor, every voice, and the one chosen, shows its provider's mark (the
  catalog's, as the Providers page shows it: Gemini's is Google's), or its
  initial where the catalog holds none.

- **Coding agents plan with the twin.** Every generated app ships the
  `plan-with-the-twin` skill: before planning a change, an agent looks
  up the parts it involves, runs its plan's files past `patterns touches`
  and checks the service standard after. The lookups are on the app's
  CLI, the `ontology` tool's answers from a shell, built with the app:
  `ontology find`, `node`, `paths` and `route`.

- **What each of a part's containers uses.** The ontology's answer for a
  part says, per container, its memory against its limit, CPU, state and
  restarts, as its Overseer page last sampled them, so Illiana can say
  which worker is using the memory. A part's health check carries the
  same.

- **What a queue runs.** The worker's health check names each queue's
  tasks beside its concurrency and timeout, the same for every worker
  backend.

- **Voice profiles, and a voice designed in three steps.** Overseer > AI >
  Voice > Profiles lists every voice profile (its voice, style and speed,
  which is in use, Listen, Edit; a new one from the one in use). Edit
  opens it in three steps: Voice (the chosen voice pinned, a search for
  others by text, provider, gender, tone and accent; a provider without
  its key is one line),
  Delivery (a premade style: Calm and warm, Brisk and professional,
  Cheerful, Storyteller, Empathetic support, Newsreader; the speed; pace,
  energy, emotion, accent and anything extra under Fine-tune) and Review
  (the delivery instructions they make, heard unsaved, saved). The profile
  keeps the choices (`voice_profile.tts_delivery`). Every voice in the
  catalog now has a gender and a tone. The Flet Overseer's voice tab has
  it too, over `/voice/design` and `/voice/design/profiles`.

- **Voice > Models, as one technical page.** One tight table: what the
  active voice profile uses (speaking, listening, calls), every speech,
  hearing and live model (with its price where the catalog has one) and
  every voice, a row each in columns, narrowed by kind, provider, model
  and text. Each voice plays on a model that speaks
  it; Use puts a row on the active profile, saved and in use at once;
  Profile switches profiles and Edit opens the profile's editor. The Flet
  Overseer's voice tab shows the same rows, over `GET /voice/overview`,
  `POST /voice/use` and `POST /voice/profiles/{id}/active`.

- **Gemini speaks.** A second speech provider: Gemini's 3.8 speech models
  (`gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts`, through the
  Interactions API, the delivery as `speech_metadata` style) in its 30
  prebuilt voices, the ones Gemini Live speaks, and the voices of its voice
  library, regional accents among them (`GOOGLE_API_KEY`). A call speaks
  the profile's voice where its engine has it, so the agent's calls and its
  spoken lines can be one voice. Each speech model records what its
  delivery instructions steer: the voice editor offers an accent only where
  the model steers one (OpenAI's), and on Gemini picks it with the voice.

- **Hear a saved voice profile over the API.** `GET
  /voice/design/profiles/{id}/preview` says the preview passage in that
  profile's voice; both Overseers' profile lists play from it.

- **OpenAI speaks on gpt-realtime-2.1-mini.** OpenAI shuts every
  /v1/audio/speech model (`gpt-4o-mini-tts` and its builds, `tts-1`,
  `tts-1-hd`) down on Jan 6, 2027, and names `gpt-realtime-2.1-mini` as
  their replacement; it is now the default OpenAI speech model, and the
  others are marked deprecated with that date. It speaks only over the
  Realtime API: a line is said in a session that never listens, as the
  response's only message with instructions to read it word for word, so
  a line that reads as a command is read, not obeyed. It speaks ten of
  the voices (not fable, nova or onyx), comes back as WAV, and is priced
  by its tokens like a live call. LangChain stacks with voice gain the
  `websockets` dependency it needs.

- **The meeting bot shows its card and speaks.** Its camera tile is its
  agent's picture (or initials), its name and what it is doing
  (Listening, Can't see captions, Question heard, Answering, Leaving),
  drawn in its own browser. It joins muted and unmutes only to speak:
  with the AI service's voice it says its announcement aloud as well as
  in the chat. Each agent's picture and camera setting are set on the
  Agents tab in both Overseers, or through the admin API. It speaks in
  the active voice profile, as does `ai speak`, `ai transcribe` and
  `ai record`, which used to ignore it for `.env`'s voice.

- **Who owns a meeting nobody pressed send for.** With auth, an agent
  has an optional default owner: a meeting it joins from its calendar
  that nobody on the invite owns goes to them. A meeting nobody owns is
  given to someone from either Overseer, its people matched to the ones
  the new owner already knows and its action items with them. Admin API:
  `GET /meetings/admin/owners`, `PUT /meetings/admin/agents/{name}/owner`,
  `POST /meetings/admin/{id}/owner`.

- **Blocking work stays off the event loop.** A new conformance pattern,
  Async function, flags an async function that calls blocking work on the
  loop (the system model's build, `time.sleep`, a subprocess) instead of
  handing it to a thread; its `off-the-loop` rule is gated, so a new
  breach blocks a change in `patterns check --strict`. Calls are known
  through the module's imports, however they are spelled. The system
  model is now built once startup finishes, off the loop, so the first
  map, flow card or ontology read no longer stalls the server for
  seconds while it parses the source.

- **One model list, by modality.** The chat's model picker narrows to
  All, Text or Voice, and what a live call runs on sits under its own
  vendor, marked Voice with its price, instead of a group apart at the foot
  of the list; the model a call runs on leads beside the chat model's,
  both checked. Picking one still sets the active voice's engine.

- **A path card follows what Illiana names.** Each part a path card
  draws is named by its map title (Authentication) or its own name
  (auth). In a settled answer every such name is marked: hover or tap it
  and the card lights that part and its lines, still, the rest stepping
  back. On a live call she draws a card as she would in a typed answer
  (the call manners now say they can see the screen), and the card she
  drew on that call lights the part she named last as you hear it (timed
  to the audio queued ahead, not to when the words arrive); her words
  reach the page as she speaks (`saying`). An answer's Listen button
  plays it back with its card following along. Names only
  match parts the card draws; nothing is marked up in what she writes.
  A code path card stops where a loop over a registry fans out (every
  part's health check, read each turn): the walk marks each hop it
  reached through one (`through`) and each step only those make
  (`fanned`); the card leaves those out, while the `ontology` tool's
  route answer still has every hop. The tool also leaves out a field at
  its default, so a call that waits no longer says `sync`.

- **Illiana draws flows.** A flow plays across the map under her answer,
  with the Replay page's own player and steps: a request's replay
  (`request_id`) at its real timing, a route's code path (`route`: what
  its code can do, read without running it), or a flow's stops (`stops`)
  joined along the lines the running model has (declared, or seen in
  traffic), staged a beat a hop and claiming no timing. Every hop is the
  app's own, never guessed: a stop nothing reaches is refused, naming
  what it does reach. The card's subtitle says which. The server stages
  it once, when drawn, so it plays after the request is no longer kept.
  In the thread it is a still thumbnail of its first scene; opened
  larger, it plays. She can also draw how one part is wired (`node`):
  the edges the `ontology` tool answers for it and for what it holds
  (calls, hand-offs to the queue, traffic seen), on the Server's map,
  still. Every map's line key now also says what a dashed line (handed
  to the queue), a dotted one (seen in traffic, not in the code) and a
  fine-dotted one (a key not set) mean, when one is drawn. `graph.paths` can
  walk edges only the way they point (`directed=True`). Card kinds can
  now be filled in by the server before they are kept
  (`register_kind(prepare=, stored=)`). The `ontology` tool answers
  several nodes in one call (`node=[...]`).

- **Illiana holds the line on a pull request.** `patterns check` ends
  with her verdict: blocked when a new place breaks a rule that holds a
  change, else clear. A rule can be gated: its known debt stands while a
  new breach blocks (`takes-session`, the second session that waits out
  SQLite's write lock, is). Blocking places are red annotations titled
  with her name, advisory ones yellow; the job summary marks each. Her
  review leads with the same verdict (the rules', never the model's), and
  posts without the model: the verdict and every place in the rules' own
  words. In aegis-stack's CI the job is named "Illiana", runs `--strict`
  and fails when she blocks, after her comment is posted; with a
  `ILLIANA_APP_ID` and `ILLIANA_APP_PRIVATE_KEY` she posts as her own
  GitHub App, her name and face, instead of the Actions bot.

- **What the app holds, as tools.** `storage` (with the storage
  component, granted to the default agent): the buckets, or one level of
  one. `query` (an admin's MCP
  client may opt in through `MCP_TOOLS`; no agent is granted it): one
  read-only SQL statement as Overseer's Database > Query runs it, secrets
  hidden, writes refused, every run audited. Illiana's persona gives a
  figure only from a tool she called for it.

- **A dropped call says who dropped it.** A live call that ends logs
  whether the page hung up, the provider closed the session, or it
  failed, and how long it ran. Overseer's Database > Query and the
  `query` tool read one outcome for a statement (`db_query.attempt`).

- **Illiana draws cards.** The default agent's grant adds `draw_card`
  (with a database), so she can put a table, bar, pie, before-and-after
  or trend under her answer from figures she just read, as a direct call,
  no code mode needed. A table card takes up to 50 rows (a ranking stays a
  top ten): every component and its status runs past ten. A card opened
  larger sits on the page's black, as in the thread, not the dialog's grey.

- **The requests the server kept, read outside Overseer.** One typed read
  (`app/services/system/kept_requests.py`: `RequestSummary`,
  `RequestHops`, frozen Pydantic models) serves `GET /api/v1/requests`
  (recent, newest first, `route=` and `limit`), `GET
  /api/v1/requests/{id}` (a malformed id refused before any lookup),
  admins only, the `requests` tool (admin; granted to the default agent
  and in the default MCP grant) and
  Overseer's replay alike. A hop names its parts as the dry path does (a
  sub-part only where the model has one) and each line of code with the
  service piece it is in. Reading them is not kept. They are kept in the
  shared cache for a day (`replays.keep`, a capped list,
  `CacheService.push`), so with Redis a restart loses none and every
  process reads the same ones; Docker's health probe is not kept.

- **A project's own site takes the root.** When
  `app/components/web_frontend/routes/site.py` exists, `main.py` mounts its
  router last, outside the Overseer's gate, and the landing steps aside: `/`
  is the site's, and no route of the site's can stand in front of the
  framework's. The shell's tests fetch a shell page through a `shell`
  fixture (the landing, or the Overseer's door where a site owns the root).

- **Themes as files, every one at parity.** A theme (shape, type, tints)
  is one file under `app/components/web_frontend/themes/` (`aegis.json`,
  `steward.json`; a project adds its own beside them). `tailwind.config.js`
  reads the folder and generates one DaisyUI theme per theme and mode; the
  server reads the same files (`web_frontend/themes.py`), so the toggle
  offers every theme and the stylesheet has every one. A theme names its
  type too: `font-display` and `font-body` read it, the body wears it, and
  the layout loads its faces when it has any. `WEB_THEME` names the theme
  the Overseer opens with (a name no file has fails at boot, listing the
  ones that exist); `appearance_head(theme, fixed=true)` lets a public
  layout wear its own theme while the viewer still picks the mode.

- **A meetings runner in the dev stack.** `make serve` runs
  `meetings runner` as a `meetings-runner` service beside the app, with
  git and Claude Code installed, so **Ask agent** is answered without a
  terminal left open. It sees your home folder at the same path (a
  repository, the agent's user skills, the other repositories on disk);
  its token, the agent's login and the command go in
  `.env.meetings-runner`, and `.env` stays out of its environment. Without
  a token it waits, saying so.
- **Questions asked in a call, answered while it is still on.** The
  meetings bot picks out moments as it captions: a question is a line
  another speaker asks as one, its last sentence opening on a question
  word or an auxiliary or ending on a tag (`..., right?`), since captions put a
  question mark on anything said with a rising tone, and one put to
  someone in the call (by name, as *you*, or asking leave) is theirs to
  answer, not an agent's (detectors are
  registered by kind, `domains/moments/detectors.py`). Questions asked
  within 90 seconds of the first of a burst are one card, asked of
  together, each action keeping one answer. Once the call is over, the
  new `meeting-questions` agent cleans them up where the stack has a
  model: it keeps the cards that ask what the system, its code or its
  data could answer, names each by its topic (cards on one topic become
  one, however far apart), and drops the rest (`meeting_moment.topic`). A call kept before
  (or before a detector changed) is read over again: **Look over the call
  again** on the meeting page, Overseer's drawer and the Flet modal,
  `meetings look-over [ID...] [--series ID] [--all]`, or
  `POST /api/v1/meetings/{id}/moments/find` (from a page, the model's
  pass runs in the background and the page follows it). The meeting page, Overseer's
  drawer and the Flet modal list them in a Questions tab, each with what
  can be done with it: copy a prompt for a coding agent (the call so far,
  then the question), ask a coding agent, or ask the stack's model (the new
  `meeting-answers` agent, metered as `meetings:ask`). Actions are
  registered by name with the kinds they take and where they run (the
  browser, the app, or a runner), so a stack adds its own, detectors too,
  in a `meeting_moments.py` beside any service; every ask is a run,
  followed until it is answered or failed, finished only by what claimed
  it, and one never finished fails after half an hour. Asked again while
  it is still going, an action is that same run (its button greys out, a
  run in progress pulses); one asked of a runner while none is running
  says how to start one, and the page does not keep re-reading itself for
  it. `meetings runner` answers runs on another
  machine over the API, each in a fresh git worktree of the repository,
  with any headless command (`claude -p {prompt} --permission-mode plan`),
  holding a runner token (`meetings runner-token create`, or
  `/api/v1/meetings/runner-tokens`; only a digest is kept).
  `MEETINGS_AUTO_ACTIONS` (`question=agent`) asks one of every new
  question. New tables `meeting_moment`, `meeting_action_run` and
  `meeting_runner_token`, which `aegis update` adds to an existing stack.
- **A run's log, under the row that started it.** `app/core/run_log.py`: a
  background job, a worker task or a scheduled run, scheduled or run by
  hand, is bound as a run for its duration (the job runner, the worker's
  hooks on every backend, the scheduler's `scheduled_run`, `run_triggered_job`),
  and every line logged inside it, structlog's or the standard library's, is
  also kept under its id: a capped Redis list that expires with the task
  history (attached in `boot.apply_saved_overrides`, so every process has
  it), in memory on a stack without Redis.
  The Overseer's worker task rows and scheduler history rows open into it,
  live while the run is on; a finished scheduled run keeps its log on its
  history row. The jobs API names each job's run (`run_id`: the worker task
  the store handed it to). Work logs as it always did; nothing to call.

- **Replay a request on the Overseer map.** `app/core/replays.py` keeps
  the last 200 requests the server answered (its middleware starts and ends
  each), every hop `edges` sees noted in order with its real start, length,
  tables and the lines of code it was made through; no tracer or Logfire
  needed. `/overseer/replay/<id>` plays one a level at a time, the Server
  opened up when it went past one service, then each service it ran in
  opened up to its pieces in only the lanes it used, the first opening on
  the way in (ingress, Server) and, on one screen, the answer going back
  out, each drawing only what the request went through (a hop
  the model has no line for drawn as seen), the current hop said under the
  controls; its Hops view lists every hop at its line of code. Every
  answer carries `X-Request-Id` and every line logged during it
  `request_id`, so Routes' Execute and an error's occurrence link to their
  request. The player is generic (`static/js/timeline.js`,
  `macros/player.html`): steps in, `data-play-state` out, CSS for the look,
  optionally in scenes with chapters.

### Changed

- **A new shield, and Illiana's own.** The Aegis shield is now the docs'
  logo and favicon, and the favicon of every generated app (the htmx
  pages and the Flet dashboard); the chat button wears Illiana's rose
  shield.

- **Illiana signs off on a clean change.** A pull request with nothing
  new against her rules gets her review too, her seal of approval in
  place of silence: "Nothing new against any rule I hold. This has my
  seal of approval."

- **Only what a click acts on lights up.** The teal hover border marks a
  card you can click (a stat tile with a link, a fold's header, a landing
  feature) and nothing else; a card the pointer merely passes over stays
  as it is. A document's page thumbnails take a thicker teal ring. Every
  primary button (Save, Add, Search) is now as tall as an action button
  (Read pages); only a sign-in form's full-width submit stays larger.

- **Illiana works in code mode, as the finance assistant does.** Her
  reads run inside one script (`run_code`): fetched, counted and joined
  there, only the answer printed back, so a question over several reads
  is one model step. The sandbox's rules (Monty's subset: one whole
  script, top-level `await`, print plain data) moved out of the finance
  prompt into `chat/code_mode.py` and ride the setting: added to any
  agent's prompt, after its persona, while its code mode is on, once. On
  by default with PydanticAI and a database.

- **A stack keeps its port across restarts.** `make serve` / `poe serve`
  take the host port the last run published (`.env.ports`) while it is
  still free, before scanning up from the base, so a URL saved for a stack
  (an MCP client's, a bookmark) keeps reaching it when other stacks start
  first. A base set in the environment (`WEBSERVER_PORT_BASE=...`) still
  wins.

- **The AI service's spend says where it went.** Each window its node
  carries (today, 7 days, all time) splits the cost by vendor, by what
  it was for (chat, live calls, transcription) and by voice or text, so
  Illiana can say what voice cost against chat. Its figures are in
  cents, as said aloud: a ledger's fractions of a cent had her reading
  $0.012 as twelve cents.

- **Illiana reads errors.** Her default grant adds the `errors` tool, so
  "which service has the most open errors?" is read, not guessed.

- **A line of the app's code in a chat reply links to it.** A path set as
  code (`app/core/cache.py:10`) opens in Overseer > Code at that line,
  while that page is on and shows the file.

- **A component's memory warning says how high.** "Memory at 87% on
  my-app-worker-1", not only "Memory high".

- **Overseer's Logs read in the development console's colors.** Every
  line leads with its level (info green), then the message, its logger in
  blue and its fields, its attribution among them, as cyan keys and
  magenta values. A console line's `[logger]` and the `key=value` pairs
  after it are read into fields (`runtime.parse_log_line`), and one
  `runtime.message_of` gives the message without them, so a console line
  reads as its JSON twin everywhere: Logs, the Flet dashboard, the MCP
  `logs` tool (now with `logger` and `fields`) and error grouping (a
  development console error with no traceback groups as its JSON twin,
  so those issues regroup once).

- **Local wears the host OS's mark.** The container sees only Linux, so
  `make serve` names the machine's OS (macOS, Windows, a Linux distro by
  its os-release, Omarchy by its own directory) as `HOST_OS`/`HOST_OS_URL`;
  the Overseer's Local card wears that page's favicon and says which OS.

- **Deployments' actions fold into a Deploy menu and More.** Both deploys
  sit behind one Deploy menu, each with a line on what it costs
  (`menu_item`'s new `hint`); Back up now stays a button; Rehearse a
  restore joins rolling back and destroying in More.

- **What a stack is made of, said once and read everywhere.** Services group
  by their `category` (App, AI, Data) in `aegis services` and the setup
  wizard, `ServiceType` gone; the wizard asks "Add Payment? Stripe checkout,
  ..." rather than a description posed as a question. The docs nav files
  each part under its category (Browser under Compute, Deploy under Stack)
  and labels experimental what the spec says, held by tests.
- **A generated app says what it has.** Its README lists exactly its
  components and services (with where to reach each, Redis included when it
  is on), written from its answers at generation and on update; its docs get
  a *What It Is Made Of* page built from its code. `<app> ontology export`
  writes the same model as Markdown, a Backstage `catalog-info.yaml`
  (validated against Backstage's schemas) or OpenTelemetry resource
  attributes.
- **Traces name their process.** The webserver, worker and scheduler report
  as `service.name` webserver, worker and scheduler under one
  `service.namespace` (the project), with the build as `service.version`.
  Dashboards keyed on the project name as `service.name` need the namespace.

- **A meeting is called what its calendar calls it.** A meeting sent to a
  link on an agent's calendar, by the calendar or by hand, keeps the
  event's title (`meeting.title`), and the lists, the page header, the
  drawer and the Flet pane show it, the link under it; a link on no
  calendar still reads as its link. The send form offers the links the
  bot was sent to before. Overseer's meetings search is a plain search
  row like every other page's, and a primary button is now the height of
  the fields beside it, everywhere. A theme that keeps coming up no
  longer leads with everyone who said it (each line names its speaker), a
  long position wraps instead of running off the drawer, the calendar's
  meetings lose their colored bar, and a series opens in a wider drawer.
  Any meeting on the calendar opens with what its invite says, in both
  Overseers: when, whose calendar, where it stands, the organizer, what
  they wrote on it (Google's join and dial-in lines left out), its link,
  everyone invited, and the call the agent went into. An invitee whose
  email plainly names someone who spoke on that link (`lisa.atalese@`,
  `drferro@`) reads as that person, with their color; anyone else stays an
  email. The admin calendar API carries each invite's emails, and
  `GET /api/v1/meetings/admin/calendar/{event_id}` the whole of one.

- **Meetings keeps its logic in domains.** The bot's run, Meet's page, the
  call's audio and the bot's sign-in move to `domains/bot/` (the run's row
  keeping in `domains/bot/row.py`), the notes writer to
  `domains/notes/writer.py`, and every statement the service ran to a
  `queries.py`. The models become a package, one module per domain.
  `app.services.meetings.service` still offers `run_meeting`, `send_bot`,
  `transition`, `heartbeat`, `fail_interrupted` and `write_captions`, loaded
  when used; `app.services.meetings.models` still offers every model.
- **The README's and the docs' component and service tables come from the
  specs.** `aegis/core/catalog_docs.py` renders them between markers in
  `README.md`, `docs/components/index.md` and `docs/services/index.md` (the
  two mermaid overviews go), `make readme` rewrites them, and a test fails on
  drift. Deploy, finance and research now appear; each part's `description`
  carries the README's wording, `PluginSpec.title` names the few parts whose
  name is not their title, redis links to its own page, and meetings is
  flagged experimental. The shadowed `docs/index.md` is deleted.
- **AI and finance are reached through their facades, and the facades cost
  nothing to import.** Code outside a service imports it from
  `app.services.<x>.service` only. A facade that is a package (AI's and
  finance's) offers what its `if TYPE_CHECKING:` block imports, each name
  loaded on first use (`app/services/shared/facade.py`), so importing the AI
  facade went from about 1 s to what every app module already loads.
  `AIService` and `FinanceService` keep their import path. The parts
  pattern's **Other services through their facade** rule is now enforced.
- **Illiana's pull request review reads as her talking to you.** Each rule
  that fired is said once, with her note on it and its places (folded past
  three); her summary no longer repeats what the findings and the touched
  parts already show, and what the change touches is folded away.

### Fixed

- **An update regenerates a Postgres stack's migrations with the database
  down.** With no Postgres to reach, `migrate_gen` replays the revisions
  on scratch SQLite, each schema an attached database, and a revision
  adding a key from a table in a schema to `user` (finance's auth link)
  could not replay there: the update failed and rolled back. SQLite holds
  no key across its databases, so on that scratch replay such a key is
  left out, as SQLite would leave it, and one an existing revision adds
  is not written again.

- **The Flet dashboard can make changes on the local dev build.** In
  Docker it called the API at the webserver's container name, which a
  change without auth is refused at, so it offered no Restart and no
  secret fields; and the secrets list itself was behind the change check.
  It now calls its own process and sends the page it was opened at as its
  origin, so the API refuses a change from it exactly where it refuses a
  browser's (a LAN address, a domain, a deployed build), and its socket
  refuses another site's page. (#1894)

- **An open dropdown in a table stays open.** A row's hover tint redrew the
  row, and with it a menu in it, so moving onto the menu closed it; a row
  holding a field is no longer tinted. (#1894)

- **A voice not in the catalog is said so.** Using a voice, model or engine
  the catalog does not have from Overseer's voice page was a 500; it is
  now an error message, and the profile is left as it was.

- **A broken `run_code` script over MCP is an error again.** pydantic-ai
  2.62 hands a script's failure back as a retried tool return, which read
  as a result. (#1890)

- **A deploy stack with a database and no scheduler imports.** A file two
  extras groups list now ships when either is on, so the off-site backup
  module is there. (#1882)

- **A broken `run_code` script over MCP is an error again.** From
  pydantic-ai 2.62 a script's syntax error comes back as the tool's
  return, marked retried, instead of as a retry prompt, so `run_code`
  handed it to the client as a result and recorded the call as a success.
  Only a successful return is a result now; on any pydantic-ai version
  the client is told why the script failed.

- **A meeting whose bot failed on a long error says it failed.** An
  error carrying a browser's whole call log was longer than the failure
  column holds, so Postgres refused it and the meeting never left
  "joining". Every kept failure (a meeting's, its notes', a guide's, a
  series') is cut to fit, in one place.

- **Spend is whoever it is done for.** A ledger row whose caller names no
  user is now the user being acted for (bound once, as a chat turn and a
  meeting's bot do), instead of nobody's: the meeting bot's speech, which
  passed no user, was unattributed. Nothing has to pass a user down.

- **OpenAI realtime speech is two seconds quicker a line.** Each line
  waited on OpenAI's side of closing its session after its audio was
  already whole; it no longer does.

- **Workers reach the webserver.** The scheduler and every worker were
  pointed at `localhost` for the app's own API, which inside a worker's
  container is the worker itself, so whatever ran there and asked the app
  how it was (Illiana in a meeting, among others) heard "the webserver did
  not answer". In a container the app now reaches its API by the
  webserver's service name.

- **`ai conversations` runs again.** The asyncio.run -> await port
  (#1821) left `await list_conversations(...)[:limit]`, which slices the
  coroutine before awaiting it: a TypeError on every run. (#1835)

- **The twin, and the app's health, answer without Redis.** Observed
  calls and the containers' last reading are read from Redis; with none
  to reach (Redis down, or a shell, or CI) every twin answer failed, and
  so did the whole health status, though neither needs it. A reader now
  goes on without them, and the log says the cache did not answer.

- **Documents with AI on the memory backend imports.** The vision reader
  imported the active model and the usage recorder, which only a database
  backend has, so a documents + `ai[pydantic-ai]` stack failed at import.
  On the memory backend there is no vision reader: scans stay unread with
  a reason, as in a stack without AI. The `documents_auth` matrix row now
  carries `ai[pydantic-ai]`.

- **A Gemini preview no longer spins for hours.** A Gemini speech model
  out of its quota (the free tier's is ten requests a day for each)
  answers 429 at once, and its SDK retried that on the answer's
  Retry-After, hours. Its client now retries only a server's own trouble;
  a 429, or a try with no answer in 20 seconds, is said on the lite model
  (its quota is its own), and when neither can, it fails at once with
  Google's reason in the log. Each voice's Listen also plays on the model
  picked below it, not always the voice's default.

- **A database the scheduler cannot read says so.** Its persistence check
  turned any database error into "no persistence", so its health said the
  jobs table was not found while it was there; the error now reads as
  itself.

- **The scheduler closes its Redis clients as it stops.** Left open, each
  was closed after its event loop and logged "Event loop is closed" on
  every restart. It closes them through `boot.release()`, the same call
  the webserver makes before it serves.

- **A restart is not an error.** A process told to stop (a dev reload, a
  deploy) ends on `KeyboardInterrupt`; below error level that is no
  longer filed as an issue on the Errors page.

- **The worker endpoint tests no longer take ten minutes.** Their client
  ran the backend's startup hooks and never its shutdown hooks, so what
  the hooks started was still running as each test's loop closed, and
  Python waited 300 seconds for it; they now shut down as their siblings
  do.

- **Gemini's voice library loads.** Its first answer takes about five
  seconds and the app gave up at five, so it never loaded; it also read
  only the first of eleven pages. It now reads every page (about two
  thousand voices in some fifty accents) in the background, so no page
  waits on it. Its voices take the tone their descriptions say, and the
  prebuilt 30 it lists again are left out. The editor's Voice step is
  rebuilt to hold them, as the model catalog holds its models: a search
  and checklists (accents grouped by language, only those of the voices
  in view), the first 50 matches with how many more, the chosen voice
  pinned above; the Models table leaves the library out. "American" and
  Gemini's "General American" are one accent.

- **The card keeps lighting until she stops talking.** A call saves her
  answer when it is written, before it has all been heard; the card she
  drew moved into the saved answer and stopped following her. It is now
  followed wherever it is, by its own address, until the next question.

- **A job's wiring is its part's.** A job has no box on the map, so its
  wiring card drew the part that runs it alone; it now draws the lines
  that part is joined by.

- **A card with no rows is not drawn.** Drawn before its lookup came
  back, a table showed "Nothing here yet" under an answer naming six
  jobs; `draw_card` now refuses it and says to draw from what the lookup
  returned.

- **A card drawn again takes its place.** On a call, a chart she drew a
  second time for one answer showed twice until the turn was saved; it
  now replaces the first, as the saved answer does.

- **A bar chart measures from zero.** Its axis started at the lowest
  value, so two workers at 190 and 199 MB drew one bar as nothing.

- **A chart of nothing is not drawn.** An idle worker's task counts came
  back as a bar chart of zeros; a chart whose every value is 0 is
  refused, and said in words.

- **A call's card stays with its turn.** A turn that ended with nothing
  said lost track of the cards, so the next one she drew showed under
  the following answer instead of its own.

- **A call ends on a goodbye, not a noise.** A turn with no words in it
  (a noise, her own voice heard back) read as "that's all", and she said
  goodbye and hung up.

- **A card stays up while she talks about it.** A call reloads the
  thread as each turn is saved, mid-sentence, and every card in it was
  drawn again; the card already up is now moved into place.

- **A job's next run says its time zone.** It was read back from the
  scheduler's store as a local time with no zone, so a reader could not
  tell it was UTC; it is UTC, and says so.

- **Illiana sees the scheduler's jobs.** A component's details are cut to
  what fits a prompt; the cut (500 characters a detail) dropped short
  lists too, such as the scheduler's jobs and when each runs next. It now
  keeps up to 2,000, a few dozen short rows; a schema is still left out.

- **A code path plays smoothly.** Read function by function, a code path
  folds onto a few parts on the map, and it relit the same line over and
  over (Auth to Database, once a table). A hop through parts an earlier
  one lit now joins it, its table named there, and the rest play a beat
  apart.

- **Cards stay put on a call.** Each saved turn reloads the thread; its
  cards no longer load again (a flash of "Loading the chart..." each
  time): a drawn card's markup is kept by its address and put straight
  back.

- **A call shows wherever the chat is.** Leaving the Chat page mid-call
  kept the call talking with nothing on screen to show it, and the
  drawer's phone then read idle, so pressing it hung up the call you
  could hear. The chat that comes in next now shows the call as it
  stands: phone pressed, the call bar with its time, engine and cost.

- **A route defined inside a function can be walked.** The dry path
  names a handler written inside the function that adds it (every chat
  surface's routes) and reads its source there, so a chat page's route
  has a code path like any other.

- **Hot reloads leave no Stripe forwarder behind.** On Linux the
  `stripe listen` the test-mode webhook forwarder starts now stops with
  its server; a reload that timed out shutting down left one running
  each time.

- **Chat follows a card to the bottom.** A settling answer no longer
  drops the thread's hold on the newest message: its card reloading made
  the page shorter for a moment, which read as the reader scrolling up.

- **Speech files carry their own format.** `ai speak` names its file by
  what the model answered in (`speech.wav` from `gpt-realtime-2.1-mini`,
  not WAV bytes in a `.mp3`), and `ai record` plays its reply the same
  way.

- **A voice design saved over the API is checked.** `POST
  /voice/design` (the Flet editor's save) refuses a voice the catalog
  lacks or a speed out of range, as the form does; a speed past what the
  model takes is shown and saved as its most, not shown as one thing and
  spoken as another. Realtime speech keeps its tokens in the usage
  ledger, not only its cost.

- **Speech billed by the second is priced.** `gpt-4o-mini-tts` replies
  never said how long they were, so the usage ledger priced them at
  nothing. Their length is now read from the MP3 itself, for a whole reply
  and a streamed one alike.

- **The voice editor offers only the speed a model takes.** The speed
  slider spans the model's own range (up to 1.5 on
  `gpt-realtime-2.1-mini`, 4 on the speech endpoint) and is gone on
  Gemini, which has no speed to set. Fine-tune stays open while its
  choices are picked, in both Overseers, instead of shutting on every
  pick.

- **Every voice listed plays.** On `tts-1`, marin, cedar, ballad and verse
  failed with a 503 (the model knows nine of OpenAI's thirteen voices),
  and marin and cedar were listed first. A preview now plays on a model
  that speaks the voice, a voice profile refuses a voice its model does
  not speak, and `gpt-4o-mini-tts`, which speaks all thirteen and takes
  delivery instructions, is the default speech model.

- **An uploaded document never runs as the app.** A document's content
  was served inline as the type it was uploaded with, so an SVG or HTML
  file's script ran on the app's origin with the viewer's session. Now
  it is sandboxed and never sniffed as another type (PDFs, viewed in the
  browser's own sandbox, keep opening inline).

- **A refusal never blanks the page.** An htmx action the server refused
  with a JSON 422 (a service's error, FastAPI's validation) swapped that
  JSON into the page; it is an error toast now.

- **A generated CLI command no longer ends in "Event loop is closed".**
  Commands ran their own `asyncio.run`, so the shared cache's Redis pool
  was torn down after its loop was gone and printed a traceback after a
  command that succeeded. Every command in `app/cli` is now `async def`
  and runs on `main()`'s one loop, which closes the cache on it; Ctrl+C
  in an async command exits 1 like a sync one instead of printing a
  traceback. `tests/_cli.invoke` catches a command's `sys.exit` and keeps
  its `print()` output, and the CLI tests of async commands use it.

- **A cancelled query ends as a cancel.** A statement cancelled
  mid-flight (Ctrl+C, a client gone) leaves its connection invalid, and
  the database activity listeners read its `info` inside the rollback
  that cleans it up: that raised "Can't reconnect until invalid
  transaction is rolled back" in place of the cancel.

- **A tool's result lands on its own call.** Calls to one tool made at
  once finish in any order, and each result was attached to the latest
  unanswered call of that name: the trail (Overseer's, and the chat's)
  showed Auth's question with Documents' answer. Matched by call id now,
  and a card drawn rides the call that drew it, not the last one listed.

- **A table card takes the columns a model writes.** Columns naming only
  the values (the label column left out) drew a refusal and a second
  round trip on most tables; they now draw with the label column
  unnamed. A kind asked for by name (a table) wins over the kind the
  numbers would pick.

- **An assistant's every turn no longer waits 30 seconds on SQLite.**
  Her app map (a memory module) asked whether the caller is an admin
  while the prompt's render held SQLite's write lock, and the lookup
  opened a second session, so every turn waited out the lock, then went
  without the map. The render settles who is asking before it opens its
  session.

- **A pie card draws.** A doughnut's legend entries are its slices, which
  carry no dataset index, and the legend filter read a guide flag off
  `datasets[undefined]`: it threw, and the card stayed blank. Its legend
  now also goes below the ring where a phone has no room beside it.

- **An async query is counted from the code that awaited it.** The frame
  walk (`app/core/frames.py`) now reads the greenlets an async session's
  statement was switched from, where its caller waits; before, a query from
  an async session was a hop from nothing (the map's traffic missed it) and
  a held transaction named the outermost coroutine rather than its caller.

- **A line of code is plain text while Overseer > Code is off.** Every
  `path:line` Overseer shows (what a part should fix, a route's dry path, a
  replayed hop) linked to the Code page even when that page was off.

- **The map's Traffic counts a call within a part once.** A service's
  calls through its own sub-part (Auth to its users) were counted as calls
  into and out of it, so a service querying through one read twice its
  traffic.

- **Illiana's `ontology` tool no longer fails on a part that read Postgres's
  catalog.** Postgres reflection (the database browser, the scheduler's
  table checks) queries `pg_class`, `pg_namespace` and the rest, and each
  was counted as a hop to an `object:pg_*` table the model has no node
  for. `ontology.observed.overlaid` laid those on as edges, so asking about
  `component:backend` or `component:scheduler` raised
  `KeyError: 'object:pg_class'` and ended the chat. A pair seen at runtime
  is an edge only when both ends are nodes of the model or outside hosts.
- **The meetings bot no longer leaves a call people are in.** It counted
  itself alone from the moment it joined, by Meet's People count alone:
  sent a minute early by the calendar, or with that count reading 1 in a
  call where people were talking, it left after two minutes. Alone now
  starts once the others have gone, and anyone whose captions are moving
  is there; a call nobody comes to, it leaves after fifteen minutes. Leave
  hidden for a moment (what Meet puts over the call when someone joins)
  no longer ends its run either: only gone for ten seconds, or a page
  saying the call ended or it was removed. When it leaves on its own it
  logs why, with what the page said.
- **virtualenv 21.14.12** (four advisories in 21.14.1), which brings
  packaging 26. Packaging 26 accepts pre-releases by default; a plugin's
  `aegis_version` still accepts a pre-release CLI only when it names one
  itself, as pip has it.
- **A Postgres stack on Python 3.13 starts again.** The database startup
  hook's `schema_gaps` annotated with `Any`, imported only on SQLite; 3.14
  defers annotations, so only 3.13 raised `NameError` at import and the
  backend did not start.

### Removed

- **The media queue stub.** `queues/media.py` shipped in every arq stack
  with no tasks and no worker serving it, and took the `media` name from
  the plugin that owns it. A guard now requires every template queue to
  declare tasks and a compose service. (#1875)

- **`POST /voice/settings`**, which answered with merged settings and
  saved nothing. `POST /voice/use` changes the voice, on the active
  profile.

## [0.16.1] - 2026-10-20

### Added

- **A plugin's own page on the htmx Overseer.** `PluginWiring.overseer_pages`
  (`OverseerPageWiring`: the rail entry, the module with `SECTIONS` and
  `section_context`, the templates folder, the group) registers the page in
  `overseer_sections.py` the way each in-tree page is, and a plugin's
  `FileManifest.extras` group is written only while its answer key is on, so
  the page's files arrive with `include_htmx` and not before.

### Changed

- **Overseer worker page: a failing queue leads, red as a whole.** Each queue
  card is a fold (open to start, remembered across the live re-send) whose
  header is its name and state; a queue that is failing is toned on the whole
  card, not only its badge, and sorts first whatever order the queues were
  declared in.

### Security

- **certifi 2026.10.19.** certifi 2025.8.3 has GHSA-6q48-6c7w-9gw2; aegis's
  lock moves to the fix (it comes in only through other packages).
- **Documents stacks get Pillow 13.** Pillow 12.3.0 has eight advisories
  (GHSA-p4wg-p73j-c528 and seven more), all fixed in 13.0.0; the template's
  `pillow>=11,<13` kept every documents stack below the fix. It is now
  `>=13,<14` (OCR uses only `Image.open`), and aegis's own floor is 13.0.0.

### Fixed

- **An AI stack switched to the ollama provider works without the inference
  component.** `ollama` is a provider on every AI stack, but the Ollama URL
  (`settings.ollama_base_url_effective`) existed only on a stack generated
  with an Ollama mode, so every model call failed; and the AI health check
  imported the inference component's client, warning every 30 seconds. The URL
  now follows the Ollama settings, and the health check asks Ollama's own
  `/api/tags`, for the configured provider and for auto-discovery alike.
- **A large object goes up in parts.** The S3 store sends anything past 8 MB
  as a multipart upload (`PART_BYTES`), so neither the webserver nor the
  store holds a whole half-gigabyte body for one request; the Overseer's
  upload takes the same path.

## [0.16.0] - 2026-10-20

### Added

- **Meetings: what keeps coming up.** An owner's meetings on one link are a
  series (a recurring meeting keeps its link), and once a second one has
  notes the `meeting-themes` agent writes what it keeps coming back to: each
  theme with every line it was said in, who raised it and whether it was
  answered, and the run over time as cards: settled, shifted, still open,
  the mood. In Overseer (Meetings > Series), the Flet dashboard and
  `/api/v1/meetings/series`; each meeting's threads end with the themes it
  is part of.
- **Tabs within a view.** `tabbed` and `tab_panel` (layout.html) switch in
  the browser, keep the tab picked when the view re-reads itself, and show a
  hidden panel when a link points into it. A meeting (its notes, threads,
  transcript and who talked), a person's guide and a series each read a tab
  at a time; a meeting the bot left shows as done, not greyed out.
- **Meetings: what the bot says when it joins is a setting.**
  `MEETINGS_ANNOUNCEMENT` (`{name}` the name it joins as) is who it says it is,
  set in Overseer > Meetings > Settings; "What is said here is transcribed."
  always follows it.
- **A plugin's worker queue gets a worker.** `PluginSpec.worker_queues` names
  the queue modules a plugin ships under `app/components/worker/queues/`, and
  a stack with the worker component now emits a `worker-<name>` container for
  each (one process, `<NAME>_WORKER_PROCESSES`, `_MEMORY` and `_CPUS` to
  tune, bind-mounted in dev). Before, a plugin could register a queue that
  nothing ran: jobs sat queued until their record expired.
- **Meetings: the calendar.** A month of every agent's calendar in Overseer
  (Meetings > Calendar), on the Meetings page (the invites the viewer is on,
  or every one without auth) and in the Flet dashboard: whole weeks, today
  marked, each meeting in its agent's color with where it stands, moved a
  month at a time or filtered to one agent; a meeting the agent was sent into
  opens. Times are the viewer's: the browser sends its time zone in a `tz`
  cookie (`viewer_zone`, and `SectionRequest.zone` for Overseer sections).
  Read by `GET /api/v1/meetings/admin/calendar`.
- **Meetings: settings in Overseer.** `MEETINGS_JOIN_FROM_CALENDAR` (on: agents
  join the meetings on their calendars) and `MEETINGS_KEEP_AUDIO_DIR` are
  `Configurable`, so Overseer > Meetings has a Settings tab. The card macro
  takes `hover=False` for a card whose parts light up on their own.
- **Meetings: invite the agent, it comes.** Each minute, every meeting on an
  agent's calendar that is starting (with a link the bot joins, not
  cancelled, not over) has the agent sent in, once, even if that meeting is
  then deleted, owned by the first on the invite with an account here, the
  organizer first; nobody's when no one has. What the bot joins is one rule
  (`JOINS`), shared by the bot and the calendar.
- **Meetings: each agent's calendar.** An agent's Google Calendar, by its
  secret iCal address (`MEETINGS_BOT_CALENDAR_SECRET`, another agent's under
  `__<NAME>`), is read every minute by the scheduler and kept as one row per
  time each meeting happens, with its link to join: repeating meetings
  expanded, moved and cancelled times followed, a meeting taken off dropped
  unless the agent was sent into it.
- **Meetings: people, and notes and guides as rows.** Everyone the owner's
  calls name is one person across their meetings (a participant is that
  person as one call named them, matched as written or ignoring case and
  spacing), so their guide, threads and "me" follow them from call to call;
  picking who you are in a meeting unpicks anyone else in it, and your own
  guide is not among the guides. Notes and guides are kept as rows citing their
  transcript lines by foreign key instead of JSON: a name the model gives
  points at its person (or stays as written for someone no call named), a
  commitment keeps its id when the notes are written again, so later
  follow-ups still point at it, and deleting a meeting takes along whoever
  spoke only in it (with their guide) and whatever elsewhere cited only its
  lines. A meeting with no owner reads the threads of the meetings with no
  owner only, not every owner's. A notes or guide rewrite that fails keeps
  what it had; a note on a guide edited while the guide is being written is
  no longer written back over. Search covers commitments, follow-ups,
  contradictions and positions too, from one indexed query.
- **Meetings: commitments, contradictions and positions.** The notes' own
  model pass also writes who said they would do what (for whom, by when),
  which earlier commitments came up again (done, dropped or still open),
  what was said one way and the opposite way (in one meeting or against an
  earlier one, both sides' lines linked), and where each person stands on a
  topic and when it shifted, each citing the lines it came from and checked
  like the notes. Kept with the notes, shown in
  Overseer's meeting drawer, and gathered per person on their guide under
  Meetings > People, in htmx and Flet; `GET /api/v1/meetings/{id}/threads`
  and its admin twin.
- **Meeting agents: several bot accounts, each signed in as itself.** The
  meeting bot joins as one of several Google accounts, each with its own name
  in the call and its own sign-in, kept under its own secret
  (`meetings login --agent work`). Every meeting is sent as one (the first
  unless another is picked: `meetings join --agent`, the API's `agent`, the
  send forms), and Overseer > Meetings > Agents lists each, in htmx and
  Flet, with whether its sign-in still works and the meetings it is in now.
  A stack from before agents keeps its sign-in and its meetings as the first
  agent's, with nothing to do.
- **Search every meeting.** Every word said in a meeting and every part of
  its notes, searched by words: the line, its meeting, who said it and when.
  PostgreSQL full-text search (a GIN index the meetings revision adds) and
  SQLite FTS5 (tables kept by triggers, made with `create_all`), no new
  dependency. `GET /api/v1/meetings/search?q=` and its admin twin; a search
  box on Overseer's Meetings page and a Search tab in Flet, a hit opening the
  meeting at its line; and a `meetings_search` tool granted to Overseer's
  chat, so "what did Lawrence say about pricing?" is answered with the lines
  linked.
- **Slow queries say what they touched.** Overseer's Redis slow log names
  each command's key (as `COMMAND GETKEYS` reports it) and that key's family,
  in both UIs; the live charts' history keys are a family of their own
  instead of falling under the shared cache.
- **Worker consumers no longer pile up.** A taskiq worker joins each queue's
  consumer group under its host's name (a container's id) instead of a fresh
  uuid each start, and on startup removes consumers idle an hour that hold no
  job: every restart and dev reload used to leave one behind.
- **Redis families in their own terms.** Pick a family on Overseer's Redis
  page: what it is for, how much it holds and has passed through (a stream's
  every entry since it began), how many came in the last minute and hour,
  drawn a minute at a time, each reader group and how far behind it is, and
  its newest entries as their fields and when each came. Read from the data,
  nothing stored; figures count in the family's own word
  (`KeyFamily(holds="event")`).
- **Container history past the hour.** The containers' and host's charts keep
  each minute's highest value for a day and each five minutes' for a week, so
  a spike outlives the hour; their range chips add 2h, 6h, 12h, 1d and 7d.
  The history is kept as compact lists (a few megabytes for a week), in a
  series store of its own (`app.core.series_store`) rather than the cache. New charts:
  processes, and Events, a dot wherever a container restarted, exited or its
  health check failed or recovered. A stopped container shows its exit code.
- **Saved queries.** Query's **Saved** menu keeps a tab, by its name, in the
  app's database for every admin and opens it again as a tab on any machine;
  saves and deletes are audited. A table the database component owns
  (`saved_query`), migrated last so existing revisions keep their numbers.
- **Tables say who owns them and how they changed.** Each table shows the part
  owning it (from the ontology), linking to that service on Overseer's map,
  whose pieces link their tables back; the picker and the rows' summary show
  the change since the day's first count (`+12 today`).
- **Relationship lines say what each key does.** Hover a line: one to one or
  many to one, optional or required, and what ON DELETE does, as the models
  declare it.
- **How to work with each person.** For everyone who speaks in an owner's
  meetings, a guide read from what they say: what they care about, how they
  like their information, how they decide and commit, and what lands with
  them, each point citing the lines it rests on, and only how they work.
  Written after each meeting's notes from the latest ten meetings with
  them (metered `meetings:guide`), with the owner's own note kept and read
  each time. Shown under Overseer > Meetings > People (htmx and Flet) and
  served by `/api/v1/meetings/people` and its admin twin.
- Meetings: the notes and the person guides are written by agent rows,
  `meeting-notes` and `meeting-guide`, seeded at startup, so their prompt,
  model and sampling are edited in Agents with a prompt history. Without a
  row, the built-in prompt runs on the model in force. In a guide, the lines
  each point rests on now fold under it.

- **The meeting bot runs on the worker.** Where the stack has a worker, each call
  is a job on the worker's own `meetings` queue (arq, Dramatiq or TaskIQ),
  run by a `worker-meetings` container that does not reload on code changes,
  so editing the app, restarting the webserver or deploying no longer ends
  a call, and several calls run side by side. A stack without a worker runs
  the bot in the webserver, as before. A bot that cannot be started fails
  its meeting with the reason, a meeting left before the bot starts is over
  at once, and a call delivered twice is never joined twice. `WORKER_WATCH=false`
  keeps any worker from reloading in dev.
- **A table in the Overseer.** Database > Tables shows one table across the whole width, picked from the schema's tables, on three tabs: Rows, Schema (its `CREATE TABLE` statement) and Relationships, with a link that queries it. Rows pages through a table's rows, laid out like Logs: by the table's key, so a deep page costs what the first does; sorted only where an index serves it; secret columns never read, other text redacted; each read stopped after 5 seconds and taking no SQLite write lock. Off outside dev until `OVERSEER_DATABASE_ROWS_ENABLED` is on.
- **A table's relationships in the Overseer.** Database > Tables > Relationships draws the table as Overseer's map does: the tables pointing at it, it, and the tables it points at, joined by lines, each node's keys on hover (composite keys whole) and leading to its own relationships; a row on Rows opens to the rows its keys point at and those pointing at it. The ontology's link edges now carry the column they point at (`to`).
- **A read-only query in the Overseer.** Database > Query runs a statement written in an editor across the top of the window that highlights SQL, completes tables and columns, underlines syntax errors and unknown tables as you type (in the browser, no request; columns are left to the database), and keeps statements as tabs in the browser, and shows its rows in the same scroller under it: writes fail because the connection cannot write (a read-only transaction; SQLite's `query_only`, with `ATTACH` and `PRAGMA` refused), one statement at a time, 200 rows, stopped after 5 seconds, every run audited. Secret columns read as empty on SQLite however a statement reaches them; on PostgreSQL a statement reading a table that holds one is refused, as is a superuser login outside dev.
- **Rows filter by picking a column.** Pick a column (never one holding a secret, binary or JSON), how it compares (=, ≠, <, ≤, >, ≥) and a value; each filter is a chip that removes it. Any other column can be filtered, indexed or not (text and true/false only matched, never ordered, so hidden text cannot be spelled out), read within the 5-second limit; a value is read as its column's kind (a date as shown); a column the table lacks says so instead of failing. Every read of a table's rows is audited (`database.rows`), as every query is.
- **Sorting and export on a table's rows.** On Rows and a query's answer, a header sorts by its column (on Rows, an indexed column orders the whole table), and Export downloads the rows shown as CSV or JSON or copies them as CSV, JSON, Markdown or tab-separated for a sheet, formulas defused.
- **Sign-in cookies are named for the project** (`<project>_session`, `<project>_refresh`, from `PROJECT_NAME`). Two Aegis apps on one host (`localhost:8000` and `:8002`) shared `aegis_session` and `aegis_refresh`, overwrote each other's sign-in, and each refused the other's refresh token, so every reload sent you back to sign in. The OAuth state cookie and Overseer's sidebar preference are named the same way. Signed-in users sign in once more after upgrading. Two copies of the same project on one host still share them; give one a different `PROJECT_NAME`.
- **Every card's border goes teal on hover**, the map's nodes included (one shared `.hover-card`).

- **Run meetings from Overseer.** Send the bot from Overseer's Meetings
  page (htmx and Flet); the drawer and the Flet pane follow a meeting live
  while the bot is in or the notes are being written, and have what the
  Meetings page has: which speaker the owner is, their action items first,
  and the notes written again. Each speaker has a color of their own in
  the meeting, in the transcript and on the action items they own (shown
  first). Both pages share one read of a meeting (`MeetingsService.read`)
  and one way to send the bot (`send_bot`).

- **The meetings service.** `aegis add-service meetings` keeps the calls a
  meeting bot is asked to join, who was in each and what they said: a
  meeting's link, platform (Google Meet, Teams or Zoom, read from the link;
  any other link is refused), the name the bot joins as and its status;
  its participants, optionally linked to a user; and the transcript, timed
  from when the bot joined. It brings the browser component (#1508).
- **The meeting bot joins Google Meet.** `meetings join <link>` (or
  `POST /api/v1/meetings`, which runs it in the background) opens the call
  in the browser container, asks to join, waits up to five minutes to be
  admitted, says in the chat that it is taking notes, and leaves when the
  call ends, when it is removed, when it is alone, or when asked
  (`meetings leave`). Each step is on the meeting row, moved only from
  the status the bot expects, so a leave request is never lost; a refused
  or unanswered join ends as `failed` with the reason. The run writes a
  heartbeat: the webserver checks every minute and marks failed a meeting
  whose process died (a crash, or a killed `meetings join`), and leaves
  one another process is still in alone. Meet's page
  is known in one module, `meetings/meet.py` (#1509).
- **The meeting bot signs in to Google.** `meetings login` opens Chrome
  on your machine at Google's sign-in; sign in as the bot's own account,
  quit Chrome, and the sign-in is kept encrypted in the secrets store
  (`MEETINGS_BOT_LOGIN_SECRET`), where every bot run finds it, so Meet
  lets the bot into calls that turn guests away. It needs the secrets
  component. Without a sign-in the bot joins as a guest.
- **The meeting bot keeps a transcript.** It turns on Meet's captions in
  its own view and keeps them, one line per speaker's turn, named and
  timed from when it was said (`meetings show <id>`). A long turn Meet
  trims on screen as it grows is kept whole. Once admitted it answers
  what Meet puts over the call (a notetaker's "Join now" notice, camera
  tips), which otherwise cover the chat, captions and Leave. Nobody else's view changes; the chat
  message still says it is taking notes.
- **Meeting notes.** Once the bot has left, the active model reads the
  transcript and writes the meeting's summary, decisions, action items
  (who, what, and by when if it was said) and open questions, each citing
  the lines it came from. Metered as `meetings:notes` in AI spend, and
  written again on request over the old ones. Needs the AI service on
  pydantic-ai with a database (#1512).
- **The meeting bot hears the call.** Its browser reads every audio
  stream the call sends, as 16 kHz mono, and hands it to the bot a second
  at a time over the connection it already drives the browser with; each
  second goes to whoever Meet's captions say was talking then. Kept as
  one WAV per speaker when `MEETINGS_KEEP_AUDIO_DIR` names a folder
  (#1510).
- **A Meetings page.** `/meetings` on the htmx frontend: send the bot to a
  call, follow it while it joins and talks (the page keeps itself
  current), and read what came of it: the summary, your action items
  first, then everyone's, the decisions and open questions, each jumping
  to its line in the transcript. Say which speaker is you and "yours"
  follows; your next meeting remembers it (#1513).
- **Meetings in Overseer.** Services > Meetings lists every owner's
  meetings for the admin; one opens in the drawer with its notes,
  transcript and how long each speaker was heard, where the bot is asked
  to leave or the meeting is deleted with everything kept of it. The Flet
  dashboard has the same as a Meetings card and modal, over new admin
  routes (`/api/v1/meetings/admin`).
- **Background work ends cleanly at shutdown.** The webserver cancels what
  `background()` still has running and gives it five seconds to finish its
  own cleanup, instead of leaving it to the event loop's teardown.
- **A chat turn's scope comes from the server, and carries a subject.**
  A turn has a `subject` beside its user: an app's own scope key, a
  project's id say. The AI service keeps it on a new conversation, lists
  conversations by it, binds it for the turn's tools (`current_subject`)
  and hands it to memory-module fetchers (`FetchContext.subject`), so a
  project's briefing works the way a user's does. Each chat surface mount
  now streams through its own `/stream` route: who the turn is for and
  what it is about come from the mount, never from the browser, and a
  conversation it continues must be the mount's own. A mount decides them
  per request with `bind` (a FastAPI dependency: the signed-in user, the
  active project) and can refuse a turn before the model with `gate` (a
  plan, a daily budget). The API's `/chat/stream` and the mounts share one
  SSE writer (`api/ai/sse.py`) (#1566).

- **A route's dry path.** Overseer > Server > Routes has **Dry path** beside
  Execute: every hop a route can take, read from the code without sending a
  request (handler, injected dependencies, service methods, tables read and
  written, components, queued tasks, outside providers), each opening at its
  line in Code, with the parts it crosses lit on the map and a stop, with
  its reason, wherever the walk cannot see further. Admins can ask the
  `ontology` tool for the same with `route="GET /api/v1/..."`.

- **A chat mount for an app's own users leaves the operator's controls
  out.** `ChatSurface(operator_controls=False)` drops the model and voice
  chips with their routes (each sets what the whole install answers with);
  the microphone and a reply read aloud stay. A mount's `bind` may set it
  per request, so the people who run the install (an admin) keep the chips
  in the same chat. A live call needs the controls and a mount not bound
  per request: its socket serves the declared mount.
- **An answer from an earlier day replays dated.** History reaches the model
  with `[answered 2026-07-21]` before an assistant reply from before today,
  so a figure quoted weeks ago reads as true when written instead of
  standing beside today's with equal weight.

### Fixed

- **`aegis add-service` on a stack with a worker keeps one queue file.** A
  service's queue ships one file per worker backend; the add now keeps the
  stack's own at the canonical name and drops the others, as init does,
  instead of leaving modules that import a backend the stack never
  installed.
- **`aegis remove-service` leaves a stack whose migrations still run.**
  Removing the last service with tables dropped `alembic` from the
  dependencies while the `alembic/` folder stayed, so the folder shadowed the
  package and every migrate command failed to import; and the service's
  tables stayed in revisions no model described. Alembic now stays pinned
  while the folder does, and the removal writes one more revision that
  exports the service's tables and drops them, as plugin removal does.
- **A removal leaves a `.env` the app starts with.** Removing a service or
  plugin kept every key it set in `.env`, which the app's Settings refuse,
  so the app would not start. The keys the removal took out of
  `.env.example` are now commented out in `.env`, values kept.
- **An htmx stack with the AI service on its memory backend starts.** The
  Overseer's AI partials imported a module that loaded `app.core.db` at the
  top, and a memory backend has no database, so the web frontend failed at
  import. (#1569)
- **`aegis update` from a template checkout brings worker backend changes.**
  A git diff of the template names `broker_taskiq.py`; the project, and both
  renders, carry it as `broker.py`, so the change was skipped without a merge
  or a conflict. Each variant now also counts under its rendered name.
  (#1750)
- **A Postgres stack passes its own backup tests.** The off-site test builds
  backup names from the backup module's prefix and suffix (`.dump` on
  Postgres), and the restore drill's tests skip off SQLite, the only engine
  the drill restores. (#1751)
- **The pull request reviewer's test ignores the project's `.env`.** It
  compared the reviewer's 8000 tokens against `AI_MAX_TOKENS`, which a
  project may set to 8000; it now compares against the shipped default.
  (#1752)
- **An AI service on the memory backend passes its own tests beside a
  database.** Two tests took a database in the stack (another service's) for
  a stored AI backend; they now ask what the AI service itself keeps.
- **The error store is bounded by bytes, not just by count.** It kept up to
  10,000 occurrences of up to 64 KB each, more than the stack's 64 MB Redis,
  and its keys carry no TTL, so `volatile-lru` could not evict them: an error
  storm (one failing job retried across thousands of items) filled Redis and
  every write in the app failed. The store now keeps a byte total and prunes
  the oldest past `ERROR_TRACKING_MAX_BYTES` (16 MB); a store from before is
  counted once. (#1743)
- **A generated stack's tests run on every GitHub runner.** The `ai[rag]`
  stack's vector store moves to chromadb 1.x, which carries its own index:
  the 0.x line depended on a native `chroma-hnswlib` wheel that dies with an
  illegal instruction on runners without the CPU extensions it was built
  for, killing an xdist worker and every test on it. An existing
  `data/chromadb` upgrades in place on first open, one way: keep a copy if a
  0.x rollback must stay possible.
- **CodeQL runs on public repositories only.** Code scanning is not available
  to a private repository on a personal plan, so the Security workflow's job
  skips there instead of failing every push.
- **Seeding the model catalog reads each table once**, not once per row:
  a voice stack's tests that seed it failed the N+1 gate.
- **Overseer charts draw again.** A second page script's `mount()` replaced
  the charts' own; a test now refuses a name declared twice across the page
  scripts.
- **Database rows that could not be read say why.** A huge number in a
  filter or page link, or a table not migrated yet, showed an error page;
  each now says so in place of the rows. A ≠ filter keeps the rows holding
  nothing in that column, as SQL's `!=` did not.
- **A Python 3.13 project starts again.** The chat surface named its own
  class in an annotation Python 3.13 reads eagerly, so the webserver
  stopped at import with `NameError: name 'ChatSurface' is not defined`.
- **Two stacks with storage run side by side.** `make serve` now moves the
  storage (S3) host port off 8333 when another stack has it, as it already
  does for Postgres, Redis and the browser.

- **Overseer > Code resolves a name re-exported from a package.** A relative
  import in an `__init__.py` was read one package too high, so a name a
  package re-exports (`from app.services.system import get_system_status`)
  did not lead to its definition.

### Changed

- **Overseer > Code on a deployed stack without auth stays off**, even with `OVERSEER_CODE_ENABLED`: with no one to sign in, Overseer is anyone's to read, so the setting now counts only on the build that was never deployed (the same rule holds a table's rows).

- **Every service keeps its logic in `domains/`.** A service's top level
  is now only the standard files (`service.py`, `models.py`, `queries.py`,
  `health.py`, `tools.py`, a settings mixin in `settings.py`...), its
  subsystems are packages under
  `domains/`, what it talks to stays under `adapters/`, and callers outside
  a service import from its `service.py` (update imports):
  - auth: `users`, `user_*`, `refresh_tokens`, `session_history`, `orgs`,
    `memberships`, `invites` -> `domains/users/`, `domains/sessions/`,
    `domains/orgs/`; import from `auth.service`.
  - blog: `slugs`, `tags`, `summary` -> `domains/posts/`; `transfer`,
    `serialization` -> `domains/transfer/payloads`, `.../formats`.
  - comms: `email` -> `domains/email/messages`; `twilio`, `sms`, `calls`
    -> `domains/telephony/client`, `.../sms`, `.../calls`; `webhooks` ->
    `domains/inbound/webhooks`; a new `comms.service` is the way in.
  - payment: `service_base` -> `domains/base`; `providers/` ->
    `domains/providers/`; `refunds`, `disputes` -> `domains/charges/`;
    `subscriptions` -> `domains/subscriptions/plans`; `webhooks_billing`,
    `webhooks_subscription`, `stripe_events` -> `domains/webhooks/`
    (`billing`, `invoices`, `subscriptions`, `events`); `reporting` ->
    `domains/reporting/revenue`; `catalog` -> `domains/catalog/cache`;
    `email_helpers` -> `domains/notifications/emails`.
  - ai: `config` -> `domains/llm/config`; `usage_recording` ->
    `domains/spend/recording`.
  - insights: `views/` -> `domains/views/`. finance: `write_tools` ->
    `domains/writes/lookups`. research: `refresh` ->
    `domains/watches/refresh` (`registry` stays: plugins register there).

### Security

- **The dev stack is reachable from localhost only.** Every port the dev
  compose publishes binds `127.0.0.1` (and `make docs-serve` too), so without
  the auth service no one on the same network can read Overseer, a table's
  rows included.
- **No third-party script runs unverified.** htmx, its SSE extension, Alpine
  and Chart.js carry the hash the browser checks (`integrity`), their
  versions pinned; the Query editor's CodeMirror ships with the app
  (`static/vendor/codemirror.js`) instead of loading from esm.sh.
- **A model can mark a column secret.** `info={"secret": True}` on a column
  hides it in Rows and Query, of any type, and the names caught now include
  private and signing keys, one-time codes, recovery codes and salts, in
  errors and logs as well.
- **Query on PostgreSQL runs as a reader that cannot see secrets.** Each
  statement runs as a role per login granted each table's known columns but
  its secrets (one that a migration adds stays unread until a restart),
  which also drops a superuser's powers; a secret table's
  other columns can now be queried, and a superuser login works outside dev.
  Where the login cannot create roles, the older refusals stay.
- **Query on PostgreSQL refuses what its plan cannot show into.** SQL run
  inside a function (`query_to_xml`, `table_to_xml`), the planner's samples
  of every column (`pg_stats`) and ending another connection passed the
  check for tables holding a secret; each is refused now. A table keyed by
  text pages by offset, so its key's values no longer ride in the page
  links unredacted.
- **Only the default agent sees the system status.** The live health of the
  stack's services went into every agent's prompt; it now goes only to the
  default ops assistant, as usage and the model catalog already did. An
  agent that answers an app's own users no longer sees the app's
  infrastructure.

## [0.15.1] - 2026-10-11

### Added

- **The browser component.** `aegis add browser` runs Playwright's
  run-server in its own container (the official image, with the 2 GB
  `/dev/shm` Chromium needs); the app ships only the client and connects
  with `connect()`. Its health check makes one request to the server and
  launches no browser. Overseer shows it in both UIs: a Flet card and
  modal, and an htmx Compute entry with its own container page (#1507).
- **Overseer's reads over MCP.** `health`, `errors` and `logs` are tools,
  granted by default, so an outside assistant reads what Overseer's pages
  show. Every MCP call records its transport, client, session, the user
  it acted for, token, arguments, response and error; a `run_code` call
  keeps each read its script made. Overseer > MCP > Activity opens each
  call to its detail, in htmx and Flet. Calls older than 30 days are
  pruned in the background.
- **`aegis add`, `add-service`, `update` and `plugins update` say when to
  rebuild.** When a command changes the project's dependencies, its next
  steps start with `make rebuild`.

### Security

- **`/health/detailed` hides connection passwords.** Postgres and Redis
  health put their URLs, password included, into the response, which was
  public in prod. Every health message and metadata value now passes
  through one password filter, plugin checks included.
- **`/health/detailed` is gated like `/docs`.** Open in dev, HTTP Basic
  once `DOCS_USERNAME`/`DOCS_PASSWORD` are set, 404 outside dev until they
  are. Callers on loopback (the CLI, the dashboard) still pass.
- **MCP tokens reach Overseer's reads only for admins.**

### Fixed

- **`aegis add mcp` merges cleanly on a 0.15.0 project.** MCP's lifespan
  moved out of `main.py` into backend startup and shutdown hooks (#1523).
- **The version gate reads projects stamped `HEAD` or `dev`.** It fell
  back to a warning, so `aegis add` from a newer CLI ran as a partial
  upgrade with conflicts across the whole gap. It now compares the CLI
  release that generated the project and points to `aegis update`;
  `--force` still goes through (#1532).
- **Overseer's Logfire panels load with Logfire SDK 5.** The SDK now
  requires `min_timestamp`, so all three queries failed. Each passes its
  window, and row caps go through `limit=` (the exceptions list asked
  for 200 rows and got the SDK's default 100).
- **htmx brings deploy.** Container stats, logs and disk read Docker
  through deploy's socket proxy; without it those Overseer pages were
  empty.
- **Revisions written by `aegis add` and `add-service` pass the project's
  lint.** They were written after the format pass; the generator now
  formats what it writes.
- **`make migrate-fix` and `make migrate-reset` run without a terminal.**
  `migrate-fix` applies by default instead of crashing on EOF;
  `migrate-reset` refuses instead of crashing.
- **`aegis deploy --rolling` starts services added since the last
  deploy.** After `aegis add deploy`, `socket-proxy` stayed down (#1519).
- **The Flet worker modal opens.** It started its live feed from a click
  handler's thread, which has no event loop, and crashed (#1522).
- **A Flet Logs modal left open no longer slows the app.** It kept every
  followed line, and Flet diffs that list on the event loop, so every
  request waited longer the longer it stayed open. It now holds the newest
  1000 lines. The Logs follow, the Container section's re-read and the
  documents activity feed stop when the tab closes, instead of running for
  the hour Flet keeps a closed tab's session.
- **The `aegis-accent` colour exists.** It was referenced but never
  defined, which failed the Tailwind build as soon as a page used the
  scheduler clock.

## [0.15.0] - 2026-10-09

### Added

- **The research service.** `aegis add-service research`: outside posts and
  threads, collected by saved searches (watches) into one store, refreshed
  nightly with the scheduler, and read through `/api/v1/research`, the
  `research` CLI and three read-only tools, `research_search`,
  `research_thread` and `research_history`. Sources are plugins that
  register in their own `sources.py`; each item is stored once per source,
  with the numbers every source has as columns and the rest checked by the
  source, and its numbers are also kept a day at a time, so when a thread
  took off outlives the thread. Watches and
  what they found are their owner's; a source that fails skips only its
  own watches (#1422).
- `.copier-answers.yml` now records `include_insights`, so add, remove and
  update no longer have to infer it from files on disk.

- **MCP activity is on the record.** With the database component, every
  call an outside assistant makes is kept by client (tool, read or
  proposal, result, time, size) in the mcp component's own table, apart
  from the chat agents' tool calls. An MCP page in Overseer (Flet and
  htmx) shows what a client is served, how to connect one, and each
  client's reads and proposals.
- **MCP tokens.** With the auth service, each person makes, lists and
  revokes their own MCP tokens on Overseer's MCP page (Flet and htmx),
  with `<app> mcp-tokens`, or through `/api/v1/mcp/tokens`. A token's
  scope is its grant (read, or read and propose; never a write), only its
  hash is kept, its value is shown once, and a revoked token fails on its
  next use.
- **MCP over HTTP.** With the auth service, the webserver serves the MCP
  tools at `/mcp` for clients elsewhere. Every request carries an MCP
  token: no token, a 401 and no tools. A call acts for the token's owner,
  and a client sees and calls only what the token's scope reaches.
- **run_code over MCP.** With the AI service's code mode, an MCP client
  can send a script that calls the read tools as functions; the app runs
  it in the same sandbox its agents use, with the same limits, and only the
  result crosses back. Proposals and writes are never inside the sandbox.

- **A component's database-only files follow the database.** Adding the
  database to a project later brings deploy's history and mcp's activity
  record, with their migrations; removing it takes them away. Which files
  and migrations wait on the database is read from each component's
  manifest, not a hand-kept list.

- **The MCP component: an outside assistant reads the app's tools.**
  `aegis add mcp` adds `<app> mcp`, a FastMCP server over stdio for Claude
  Desktop, Claude Code or a local model. A client sees only the tools
  granted in `MCP_TOOLS` (finance's read tools by default), and never a
  write; every call is recorded with the client that made it. It needs no
  AI service: finance's tools now load without it, and `load_tools()`
  registers every tool module in any process.

- **An MCP client can propose changes; only you can make them.** Granting
  `propose`, `pending` and `withdraw` lets a client file cards in the
  app's approval queue, filed as `mcp:<client>`; nothing changes until a
  person approves it, and a client sees and withdraws only its own cards.
  `MCP_OWNER_USER_ID` says whose cards (and whose data) a stdio client
  acts for. The queue's tools moved to `app.services.change_queue.tools`
  so they exist without the AI service.

- **Change types carry their contract, and register themselves.** A
  `ChangeExecutor` takes a `description` (when to propose it), and
  `change_type_contracts()` returns every type's title, description and
  payload JSON schema straight from its model. Agents read them through a
  new `change_types` tool (granted to the finance analyst), and a refused
  `propose` / `propose_many` returns them instead of bare names, so a
  product no longer copies payload contracts into tool docstrings (#1414).
  The queue imports every service's `change_types.py`
  (`load_change_types`, like the model registry's `models`), so a project
  registers its own types in its own service, never by editing
  `change_queue/__init__.py`; finance's moved there (#1415).

- **Overseer without auth.** The htmx Overseer ships with the web frontend,
  not with auth: without the auth service it is open, its writes included,
  and with it, admins only as before. `overseer_access` is the one module
  that knows which (`tests/web/test_overseer_open.py` walks every route
  signed out); the Secrets and Restart APIs mount without auth too, taking
  an `Actor` from `get_admin_actor` (`app.services.shared.deps`). The Server
  page's load-test runs no longer come back empty without auth.

- **Restart a container from Overseer.** Every Container card (htmx and
  Flet) has a Restart that asks first, then calls
  `POST /api/v1/runtime/containers/{name}/restart` (admins only with auth);
  every attempt is audited (`runtime.container_restart`), and a container
  that is not this app's is refused. The socket proxy allows exactly that
  one write.

- **Thresholds in color, and where a warning starts.** CPU and memory
  past a threshold take its tone across Overseer's pages: a container's
  live figure and memory bar, the home page's sparklines, and dashed
  warning and alert lines on the CPU and memory charts (each row and chart
  carries its status, for the Flet modal to follow). One rule decides, the host
  checks' own (`usage_status`), and where a warning starts is a setting,
  `WARNING_PERCENT_OF_THRESHOLD` (80% of each threshold by default).

- **Settings on each page, and easier to read.** A component's or
  service's page has a Settings section with its own group (Authentication,
  Database, Worker, Scheduler, AI, Server's traffic); Overseer > Settings
  keeps every group. `Configurable`'s owner is now the component's or
  service's registry key (`database`, `service_auth`), titled as the sidebar
  titles it, so a new setting lands on its page with no table to update,
  a page with none of its own included (its status, then Settings).
  Every row is its name with what it is beneath, then its value with where
  it comes from, and a test requires the description. `DATABASE_BACKUP_KEEP`,
  `ACCESS_TOKEN_EXPIRE_MINUTES` and `REFRESH_TOKEN_EXPIRE_DAYS` join them.
  The Database page's engine parameters section is now **Engine**, and a
  page of one section has no sub-menu.

- **Overseer's home: a list, cards or a map.** `/overseer` shows every
  sidebar entry: as a list (each container's state, uptime, CPU, memory
  share, Restart, Container and Logs), as cards (with CPU and memory
  sparklines, or a few of a health check's own figures), or as a map of the
  stack in tiers (`app.services.system.topology`), its connections drawn in
  the worse of their ends' tones. One stream keeps it live.

- **Container cards, and network and disk charts.** The Container section
  draws a card per instance with a fixed strip of figures (no more jitter),
  and charts network and disk I/O as bytes per second beside CPU and
  memory. The Scheduler and Cache pages open with a glance at their
  containers.

- **Approval cards in a chat-kit turn.** `ToolChatAgent.stream_turn` yields
  a `CardFrame` when a tool's result proposed or listed approval cards
  (`propose`, `propose_many`, `pending`): the cards' identities, for the
  caller to store with the turn and draw from the queue, as the Overseer
  chat does from its stored trace. The marker builder moved to
  `chat_transcript.card_component`, so both paths name a card the same way.

- **Approval cards in the htmx UI.** A change an agent proposes now shows
  as a card in the htmx chat, under the reply that proposed it, and in a
  "Waiting for your approval" list beside the thread: the change's title,
  its rows as the queue describes them, and Approve / Reject, which swap
  the card for its new state. A batch is one card with a per-row "skip".
  The routes live at `/partials/changes` (scoped to the signed-in user, so
  another user's card is a 404), and `change_queue.card()` builds the card
  for these routes and the JSON ones alike.

- **A Container section on every Overseer page with a container behind it.**
  Server, Worker, Scheduler, Redis, Database (Postgres), Storage, Ingress and
  Inference each gain a Container section in Overseer, htmx and Flet
  alike: one row per instance with state and health, CPU, memory against its
  limit, network, disk I/O, restarts, uptime, image and build, read from
  `app.core.runtime` by the containers sampler and refreshed every second
  while open; the section opens full, from the sampler's last reading.
  Without the deploy component it says so (and points at `aegis add
  deploy`) instead of showing empty numbers. Added once, for every page:
  the section registry and `BaseDetailPopup` add it (a tab in a tabbed
  Flet modal), and both share the rows (`ui_runtime.containers`).

- **Live charts from time series, starting with containers.** Anything the
  app polls can be a sampler (`app.core.series.Sampler`, listed in
  `services/system/samplers.py`): its numbers are kept an hour in Redis (or
  memory), one process sampling each tick, every second while someone
  watches and every 15 seconds otherwise; every viewer is served from that
  one reading. An LLM call records its tokens per second and latency as it
  finishes, with no polling. The Container section charts each container's
  CPU and memory over the last 15 minutes, drawn at once from history and
  sliding along every second, in Overseer's htmx pages and Flet modals
  alike; for Ollama on the host it charts each loaded model's memory, tokens
  per second and latency instead, over 15 minutes, 30 minutes or an hour
  (range chips; the choice stays in the address). Any `chart_panel` goes
  live with `live=True` and says why it is empty with `empty=`; charts read `percent`, `bytes`,
  `seconds` and times on round, clock-aligned ticks from zero, calls draw
  as dots rather than a line between them, and hovering anywhere over a
  chart shows every value at that moment.

- **A Logs section on every Overseer page with a container behind it.**
  After Container, in Overseer's htmx pages and Flet modals alike: every
  container's lines merged by time, JSON lines read as level, event and
  fields, plain lines' level read from their tag, tracebacks folded under
  the line they belong to, filtered by window (15m to All), level and
  text, with new lines appended as Docker writes them (followed, not
  polled). Shared by both UIs (`ui_logs`).

- **Overseer > Logs: every service's lines in one view.** A Logs entry in
  the sidebar (a Logs button in the Flet header) merges every container's
  lines by time, each naming its service and linking to its page, with a
  Services filter beside the window, level, order and text ones. Following
  can be paused here and in each page's Logs section, which also gains Top
  and Bottom buttons and a copy button on every cell. Lines read newest
  first by default.

- **Overseer > Deployments.** A Deployments entry in the sidebar (a
  Deployments button in the Flet header) shows where it runs (the cloud
  provider, read from the server's own metadata service, with a link to its
  console), where this project deploys to (from `.aegis/deploy.yml`), every
  provider `aegis` knows as a card with what it can do there, the live build and its
  commit, when the server went live, the last health check, the host's
  CPUs, memory, disk and Docker version, each deploy from the deploy
  history (who, from where, health, the backup before it, a rollback) with
  who deployed the live build, and the scheduled database backups with
  size and age. Read-only.

- **A progress bar along the top while a page loads.** A link to another
  page, any htmx request, or a section still waiting on its live stream
  (the Container section's first read) runs a thin teal bar; quick requests
  never show it.

- **Deploy history.** With a database, the deploy component keeps a
  `deployment` table (its own `deploy` schema on Postgres): one row per
  build that went live. The app writes a
  build's row when it first starts (every way code reaches the server,
  CI included), and `aegis deploy` adds who deployed it, from where, the
  health check, the backup and any rollback (its own and `aegis
  deploy-rollback`'s), through a new `deploy record` command run in the
  webserver container. Without a database the component
  still reads containers and logs, with no history.

- **Live voice from Steward.** Voice is priced and metered from the model
  catalog: transcription, speech and realtime land in `llm_usage` beside
  chat, and AI Costs counts them once. The chat surface mounts anywhere
  (`ChatSurface`, `chat_router`), with voice profiles, cards an agent draws
  mid-answer (trend, bar, compare, pie, table), and live calls: every
  realtime engine is reached through Pydantic AI over the mount's
  WebSocket, each finished turn is saved, and a cut-off call resumes
  within 15 minutes.

- **Session renewal.** The sign-in page renews a lapsed session from its
  refresh token and returns to the page asked for; htmx requests get a
  plain 401 so `auth.js` refreshes. Signing in retires the browser's
  previous session, so sessions no longer pile up per device. Admins can
  end any user's session or sign them out everywhere
  (`DELETE /users/{id}/sessions/{session_id}`, `DELETE /users/{id}/sessions`,
  both audited).

- **Worker load tests without an orchestrator.** The process that starts a
  run (CLI, API or Overseer) sends the tasks itself and records the run in
  Redis; progress and results are read from those tasks' history, the same
  on arq, TaskIQ and Dramatiq. One `LoadTestService` replaces three. The
  CLI is unchanged; `POST /tasks/load-test` returns at once.

- **`cpu_bound` for CPU work inside a task.** `app.core.concurrency.cpu_bound`
  runs CPU work in a thread, one at a time per event loop, so a task that
  computes no longer stalls the worker's other tasks, its claim keep-alive
  and its heartbeat.

- **A memory budget per service.** `tests/core/test_service_memory_budget.py`
  imports each installed service in a fresh interpreter and holds the
  memory it adds to a per-service budget, raised in the change that adds
  the weight.

- **`release_lock(session)`.** `app.core.db.release_lock` ends a transaction
  before slow work or a second connection. A request that opens a second
  locking transaction while holding one is recorded as "Waits on itself",
  naming the line.

- **The sentiment job is an agent.** It runs as a seeded `sentiment` agent,
  so its model, sampling and prompt are picked in Agents, and each verdict
  records the model that scored it. `AIServiceConfig.for_agent` is the one
  overlay of an agent's model and sampling.

- **`RateLimiter.check_key(key)`** limits by something other than the
  caller. Buckets whose window has passed are swept.

### Security

- **`X-Forwarded-For` is believed only from trusted proxies.** With
  `TRUST_PROXY_HEADERS` on, anyone reaching the app's port directly could
  send their own header for a fresh rate-limit bucket on every request, or
  a made-up IP in audit and session records. `TrustedProxyMiddleware` now
  believes the header only from a sender in `TRUSTED_PROXIES` (loopback
  and private ranges by default), and rate limits, session IPs, audit,
  traffic and the connections panel all read the same address.
  `TRUST_PROXY_HEADERS=true` keeps working.

- **No open redirect after sign-in.** `next=//host` and backslash paths
  passed the redirect check. One rule, `is_local_path`, now covers the
  sign-in, register, OAuth and payment redirects.

- **Refresh tokens are stored as digests.** Only their SHA-256 is kept.
  Refresh tokens issued before the upgrade stop validating, so those users
  sign in once more.

### Fixed

- **`aegis update` from an installed CLI brings files new to a stack.** A
  `uvx` or pip install has no template repository, so the update could not
  tell which template files changed and skipped every file the project did
  not have yet. A 0.14.0 htmx stack without AI updated with no
  `components/macros/icons.html`, and every Overseer page failed to render.
  The changed files are now read off the old and new renders when git
  cannot say.

- **htmx stacks pass `make check`'s frontend lint.** Four `forEach`
  callbacks in `app.js` returned a value (Biome), and djlint flagged entity
  references, two `<img>` tags without a size, a non-spaceless tag in an
  attribute and a duplicate `hx-swap`. A test now runs the project's pinned
  Biome and djlint over the template.

- **A busy worker is no longer reported dead.** Liveness counted only
  consumers that read the stream in the last 30 seconds; a worker working
  through its claimed jobs reads nothing for a while. It now also counts a
  fresh heartbeat.

- **Workers claim only what they run, and keep a running job's claim.**
  Each TaskIQ queue reads at most its concurrency instead of 100, and
  Dramatiq prefetches as many messages as it has threads, not twice that.
  A running job's claim is refreshed until it finishes, so a job longer
  than 10 minutes is no longer handed to another worker and run again.
  arq marks its workers busy and honours a deploy's pause, so a rolling
  deploy's drain ends.

- **Worker processes fit their containers.** The load-test and system
  queues default to one process; a test checks every worker's processes
  fit its memory limit.

- **Workers no longer load the system service or AI voice.** `KeyFamily`
  moved to `app.core.key_family`, and `app.services.ai` no longer
  re-exports voice.

- **The reload supervisor holds no app.** The webserver entrypoint no
  longer imports the app on the reload path: 201 MB down to 49 MB, and an
  out-of-memory server no longer leaves the supervisor holding the port.

- **Slow work no longer holds the SQLite write lock.** The sentiment job
  held it across a model call (about 6 minutes every hour); it and the
  finance analyst now release it first.

- **Every Redis client connects where this process reaches Redis.** The
  job store and arq's `WorkerSettings` used the compose hostname, so a
  webserver or `make worker-test` on the host could not reach the worker's
  Redis. All of them now use `redis_url_effective`.

- **Tests never write to your live database or Redis.** On the host, the
  suite ran startup migrations through `DATABASE_URL_LOCAL` and counted
  its requests in the dev stack's traffic panel. Both are blanked or held
  in memory, with guard tests.

- **One clock for today's date.** `app.core.time.today()` is the one
  source; the Flet finance modals and insights event dates were on the
  host's local date. A guard test fails any other calendar read in `app/`.

- **Research: a thread a source can't give is skipped, not the watch.** One
  unreadable thread no longer throws away every other find, and its stored
  replies are not marked deleted.

- **The chart island passes Biome.** Three `forEach` callbacks in
  `static/js/charts.js` returned a value (`useIterableCallbackReturn`).

- **A signed-in chat turn reads only its own finances.** The finance
  tools (`ledger`, `accounts`, `categories`, `bills`, `bill_candidates`,
  `tags`) read every user's rows; they now read the turn's owner, and a
  turn without one (an install without auth) still reads everything. The
  `tags` lookup had read the no-auth bucket, so signed-in users saw none.

- **Approval cards cost the same queries however many there are.** A
  queue of cards looked up each card's transaction, category and tags on
  its own. Change types now describe their cards together, so a list, a
  batch, or "approve all" runs a fixed number of queries. The Overview
  banner reads a count (`GET /api/v1/changes/count`) instead of every
  card, and the `pending` tool reads only the last two weeks.

- **A change that is not yours is a 404 on every route.** The JSON
  approve and reject answered 400 ("pending change not found") and the
  batch routes 200 with nothing done, where the htmx cards answered 404.
  Both routers now resolve the card or batch through one dependency
  (`change_queue.deps.owned_change` / `owned_batch`); approving a card
  already decided is still a 400.
- **Approval cards read each row once.** A batch's approve and reject
  resolve the rows already read (`change_queue.approve_rows` /
  `reject_rows`, and `approve_row` / `reject_row` for one), where they read
  every row a second time; the htmx card routes read a card or batch once;
  `withdraw` no longer reads its row twice.

- **Overseer reads once for every viewer.** The Redis keyspace map and the
  worker queues are samplers now, like the containers: one SCAN and one
  worker health check a tick however many pages are open, and a queue's
  trend no longer resets when a page reconnects. Ollama's status is one
  connection and one `/api/tags` read instead of four of each; the
  inference sampler notices model loads and evictions as it reads, so the
  Activity tab keeps pace with the chart; and the Flet Ollama modal shows
  the sampler's reading instead of polling Ollama itself.

- **Copy buttons show on every Overseer page.** The icon sprite was only on
  the chat, so a copy icon elsewhere (the Logs rows) drew nothing.

- **The Overseer sidebar keeps its scroll.** Picking an entry low in the
  sidebar redrew the sidebar and sent it back to the top; a sidebar link
  now replaces only the page beside it.

- **A select's caret sits inside its padding.** The filter dropdowns drew
  the native caret flush against the border.

- **The Docker runtime keeps one client.** Every read used to open its own
  connection to the socket proxy; the backend now keeps one for the app's
  life and closes it on shutdown.

- **Chat proposals are filed under the signed-in user.** On a stack with
  auth, `propose` and `propose_many` filed every card with no owner, so
  approving one answered 404. The turn's owner is now part of its identity:
  `memory_user(..., owner_user_id=)` binds it, the chat, stream and voice
  routes pass the session's user (never the `user_id` the request names),
  and a chat-kit turn takes it from `ChatScope.owner_user_id`. `pending` and
  `withdraw` see only that user's cards, and on a stack with auth a turn with
  no signed-in user files, lists and withdraws none.

- **Server > Connections tells a reconnect from a new page.** Every page
  navigation counted as a reconnect of `/overseer/events`, and a section's
  stream read "Reconnecting" for 30 s after you left it. An event stream's
  first frame now names its connection record; only the browser's retry,
  which sends that back as `Last-Event-ID`, links to it. A stream that
  closes reads Closed; WebSockets keep their grace window.

- **The Inference page asks Ollama once a tick for everyone.** Each
  viewer's Models table polled Ollama four times a second; it now reads the
  inference sampler's last reading.

- **The Container section reads in a tenth of a second, not two.** Docker's
  default stats call waits a second for a second sample; it now takes one
  sample (`one-shot`) and measures CPU against the previous read, so CPU
  shows "-" for the first few seconds.

- **Live updates no longer throw in the browser.** Every Overseer live-stream
  update raised a TypeError in the page's swap handlers (`app.js`, `chat.js`),
  which read a swap target that stream updates do not carry.

- **`aegis deploy-provision` finds your SSH key.** `--ssh-key` defaulted to
  `~/.ssh/id_ed25519.pub` and stopped on a machine with only an RSA key; it
  now takes the first of `id_ed25519.pub`, `id_ecdsa.pub` and `id_rsa.pub`
  that exists, and says where it looked when there is none. Found on the
  first live run against Hetzner, which otherwise created, served over HTTP
  and destroyed its server as designed.
- **`aegis deploy` ends with links that answer.** It printed the bare IP
  after provisioning gave the app a name, and an Overseer link that, behind
  Traefik, only ever answers 403 until `ADMIN_IP_ALLOWLIST` includes your
  address. It now prints the provisioned name and, until the env file it
  ships sets `ADMIN_IP_ALLOWLIST`, how to open the Overseer. The rolling
  deploy prints the same summary.

- **A provisioned server answers over HTTPS.** TLS lives in Traefik's
  static config and the prod compose labels, rendered only for projects
  generated with `ingress_tls`, which is off by default: a provisioned
  server answered on port 80 and nothing listened on 443. Once its name
  resolves, `deploy-provision` now turns HTTPS on for that name through the
  same step as `aegis ingress-enable` (now one shared function), and a
  re-provisioned server's new name replaces the old one. It asks for
  Let's Encrypt's address up front (`--email`, else a real `author_email`)
  and stops before creating anything without one.
- **A stack whose only table was the secrets component got no alembic.**
  `pyproject.toml` decides alembic from its own copy of which features
  ship a migration, and that copy lacked secrets: `migrate_gen` failed at
  init on a database-and-secrets stack. It now lists secrets and deploy
  history. Three more copies decided the same thing on their own:
  `aegis update` (which then never wrote those tables' revisions), the
  updater's migration-skill check, and Postgres startup's choice of alembic
  over `create_all`. The Python ones now call
  `get_services_needing_migrations`; the two template ones are held to it by
  a test, and the unused `_include_migrations` in `copier.yml` is gone.
- **A SQLite database survives `aegis deploy`.** Nothing mounted
  `/code/data` on the server, so a SQLite stack's database lived inside the
  container and every deploy (`down`, then `up --build`) started an empty
  one. The app containers now mount the server's `data/`, which `aegis
  deploy` already kept (rsync never deletes it) and backed up. Postgres
  stacks were unaffected.
- **`BUILD_ID` reaches the deployed app.** The generated `.env` ended
  without a newline, so the `BUILD_ID=` line `aegis deploy` appended joined
  the last line, a comment: every deployed app ran as `dev`, image label and
  cache namespace included. The `.env` template ends with a newline, and the
  stamp rewrites the line rather than appending it.
- **`aegis init` no longer makes the bot the author of your commits.** It
  wrote `Aegis Stack <noreply@aegis-stack.dev>` into each project's own git
  config, so every later commit there carried it. It now sets that identity
  only where git has none (a fresh CI machine).
- **`aegis deploy`'s health check goes through HTTPS when TLS is on.** Port
  80 redirects every request to HTTPS, and `curl` without `-L` counts the
  redirect as a pass, so the check passed without reaching the app. It now
  requests the app's own name over HTTPS, pinned to the server, and the
  closing links say `https://`.

### Changed

- **A plugin's template files are left to the project.** The scaffold's
  `pyproject.toml` excludes `src/*/templates` from the plugin repo's ruff and
  limits its pytest to `tests/`: plain `.py` template files are linted and
  tested inside a generated project, under its rules. A `create-plugin` skill
  in `.claude/skills/` walks a plugin from scaffold to published repo.
- **Each service declares its own tools.** `load_tools()` imports every
  service's `app/services/<service>/tools.py`, found on disk like `models`,
  `change_types` and `scheduled_jobs`, so a plugin or a hand-written
  service registers tools with no edit outside its package (#1420). The AI
  service's lives in `ai/tools.py`; finance's `ai_tools.py` and
  `ai_write_tools.py` are now `tools.py` and `write_tools.py` (update
  imports), and `app/core/tools.py` is no longer templated.
- **Each service declares its own scheduled jobs.** A service lists its
  jobs as `JOBS` in `app/services/<service>/scheduled_jobs.py`, and the
  scheduler and the worker read them all through
  `app.core.schedule.service_jobs`, found on disk like `models` and
  `change_types`. A plugin or a hand-written service schedules jobs with no
  edit outside its own package, and removing a service takes its jobs with
  it. `app/components/scheduler/jobs.py` and `SERVICE_JOBS` are gone:
  `ServiceJob` and `LONG_RUNNING` now import from `app.core.schedule`, and a
  project's own entries move into their services' `scheduled_jobs.py`. An id
  or a function name claimed twice, or a `scheduled_jobs.py` without `JOBS`,
  fails at startup (#1419).

- **Finance's tools no longer re-export the propose family.** Import
  `propose`, `propose_many`, `pending` and `withdraw` from
  `app.services.change_queue.tools` (formerly
  `app.services.ai.domains.chat.change_tools`), not
  `app.services.finance.ai_tools`. `current_owner_user_id`,
  `current_agent_slug` and `current_conversation_id` live in
  `app.core.tools`, bound together by `acting_as()`.

- **The tool registry moved to core.** `register_tool`, tool effects and
  `mcp_servable` live in `app.core.tools` and ship with every project, so a
  service's tools exist whether or not the AI service is installed. AI
  agents resolve their tools from it as before
  (`app.services.ai.domains.chat.tools.resolve_tools`); update imports of
  `register_tool` and friends to `app.core.tools`.

- **A tool that declares no effect is treated as a write.** `register_tool`
  without `effect=` logs a warning and registers `"writes"`, so it never
  runs unseen inside code mode or reaches an MCP client; a rebind cannot
  change a tool's effect. Every shipped tool declares its effect.

- **The approval queue's calls name their owner in an auth build.**
  `owner_user_id` has no default on `propose`, `approve`, `withdraw` and
  the queue's reads, so a forgotten owner fails loudly instead of reaching
  every user's cards. `approve_batch`, `reject_batch` and the finance
  service's change-queue methods are gone; `approve_rows`, `reject_rows`
  and the `change_queue` functions are the one path. A change type's
  `describe` now takes a list of payloads and returns one card body each.

- **Overseer > AI > Usage picks its window from the app's range chips.** The
  same `1d` to `All` row as every other time window (`ranges.py`), in the
  address as `?days=30`, instead of its own `24h`, `7d`, `30d` and `All time`.

- **`aegis deploy-provision` and `deploy-destroy` are marked experimental**
  in the CLI reference. They have run end to end against a live Hetzner
  account with an `sslip.io` name (server, HTTPS certificate, deploy,
  destroy); the `--domain` path through Cloudflare is tested only against a
  mocked API.

## [0.14.0] - 2026-10-02

### Added

- **Database activity: who held the lock.** A transaction held longer than
  `DATABASE_SLOW_TRANSACTION_SECONDS` (2 s; 0 turns it off, and it is on the
  Overseer Settings page) and a statement that found the database locked are
  recorded with the process and the app code behind each (found along the
  task's awaits for an async session), kept an hour in Redis when the stack
  has it, and shown on a new Activity tab of Overseer's Database page,
  htmx and Flet alike. `database is locked` names its culprit instead of being guessed
  from timestamps.

- **Agent tools declare what a call does.** `register_tool(..., effect=...)`
  takes `read` (the default), `proposes` (files a change the user approves)
  or `writes` (changes state at once), replacing the `native_write` flag.
  Anything but `read` stays a visible native call in code mode, and
  `mcp_servable()` hands an outside assistant only `read` and `proposes`
  tools, never a direct write; a test holds every registered tool to its
  declared effect.
- **The propose/approve queue is shared, not finance's.** Any service can
  make a change proposable: register a `ChangeExecutor` from
  `app.services.change_queue` at import, and agents file it with the
  built-in `propose` / `propose_many` tools (plus `pending`, `withdraw`,
  `withdraw_batch` for their own cards). The queue ships with finance or
  with AI on a persistent backend; its table is `pending_change` and its
  routes moved from `/api/v1/finance/changes` to `/api/v1/changes`. On
  update, existing `finance_pending_change` rows are copied over with
  their ids, so cards in old chats still resolve, and the old table is
  dropped.

- **The deploy component, and `app.core.runtime` to read where the app runs.**
  `aegis add deploy` (or `deploy[compose]` at init) adds a socket proxy, the
  only container that touches the Docker socket: no network, read-only, and
  answering only the container list, stats, logs, `/info` and `/system/df`.
  Container inspect is refused, so nothing through the socket returns another
  container's environment. Every project gets `app.core.runtime` (services,
  stats, logs, disk, host); with the component it reads the project's own
  containers through the proxy, without it the app's own process.
- **`aegis deploy-provision`: a server in your own Hetzner account, one
  command.** It shows the monthly price, creates the server with the
  project's own setup script as cloud-init, points a name at it (a
  Cloudflare record with `--domain`, otherwise an `sslip.io` name), waits
  until it resolves and hands off to `aegis deploy`. The server, the bill and
  the data stay yours. Every resource is recorded the moment it exists; a
  failure offers to delete what was created, and a rerun resumes.
  `aegis deploy-destroy` removes the server, its DNS record and the uploaded
  key. Tokens come from `HCLOUD_TOKEN` and `CLOUDFLARE_API_TOKEN`.
- **Overseer > Settings: the settings that are not secrets.** Annotate a
  `Settings` field with `Configurable("Owner")` and it is listed on a new
  Overseer Settings page, grouped by what reads it, with its value, where it
  comes from and its default. With the secrets component installed, one that
  `.env` does not set can be saved there, with `my-app settings set|reset`, or
  through the secrets API (`GET /api/v1/secrets?setting=true`); the value is
  checked against the field's type (a `bool`, `Literal`, `Enum` or a named
  list such as `choices=timezones` is picked from a list, never typed), kept
  in the same store, and applies when
  the app restarts, in every process: the webserver, scheduler and worker now
  apply saved values (and the active model) as they start through one
  `app.core.boot`. `.env` still wins. Marked out of the box: health,
  traffic, account lockout, worker history, the scheduler timezone, sentiment,
  the finance lookback and the insights project settings; a generated test
  fails if a marked setting is read at import, where a saved value could
  never reach it. The Flet Secrets modal lists them too.

- **Secrets: finance and insights keys, provider pickers, sending domains.**
  Plaid (`PLAID_CLIENT_ID`, `PLAID_SECRET`, needed when Plaid is enabled
  and checked against Plaid on paste), SnapTrade, and the insights GitHub
  and Plausible tokens are declared on the Secrets page and read through
  `secrets.get` at the moment of use; a project's or connection's own
  tokens stay on their rows, on the same encryption helper. Provider
  settings can be picked instead of typed: the from address offers the
  Resend account's verified domains (and is checked against them), the
  Twilio number and messaging service the account's own, in both
  Overseers and at `GET /api/v1/secrets/{name}/choices`. Overseer > Comms
  and the Flet Email tab list Resend sending domains with a Check, and
  Add domain shows the DNS records to create; the comms API serves them
  at `/api/v1/comms/domains`. An unconfigured channel links to the
  Secrets page. With the component installed, the Flet Comms tabs' Edit
  and `ai add-provider` save keys in the store (checked, audited) instead
  of writing `.env`; both commands it touched are now async.

- **The secrets component: API keys set while the app runs.**
  `aegis add secrets` adds an encrypted store behind `app.core.secrets`:
  keys are encrypted with a dedicated `ENCRYPTION_KEY` (generated into
  `.env`, never `SECRET_KEY`), kept in their own `secret` table, read live
  by the webserver, worker and scheduler through the shared cache (which
  holds only ciphertext), and never shown again apart from their last four
  characters. Set, replace, remove and test them from the component's page
  (Overseer > Components > Secrets, which replaces the top-level page),
  the Flet dashboard's Secrets card, `my-app secrets set|list|delete|test`
  (hidden prompt or stdin, never argv) or the admin API at
  `/api/v1/secrets`. A key set in `.env` still wins and reads as
  read-only. Each key is checked with its provider when pasted (OpenAI,
  Anthropic, Google, Groq, Mistral, Cohere, OpenRouter, Resend, Stripe,
  Twilio): a refused key is never stored, so a typo fails at the paste.
  Keys also say whether something enabled needs them: the active AI
  provider's key reads Missing when unset, the providers you could add
  read Not used, and health turns amber only for a missing needed key.
  Every write is audited without the value. `database` is the first
  backend; the `secrets[...]` axis leaves room for external managers.
  `aegis add` now generates and runs the migrations of any component that
  owns tables, not only the scheduler's.

- **One interface for credentials, and an Overseer Secrets page.**
  `app.core.secrets` ships in every project: `await secrets.get(name)`
  reads a credential, `.env` is the default (read-only) backend, and a
  writable store (the secrets component, below) plugs in behind the same
  calls, with `.env` still winning. The code that reads a key declares it (`SECRETS`); AI
  providers, Resend, Twilio, Stripe and GitHub/Google OAuth do. The new
  **Overseer > Secrets** page lists them by owner with their source and
  last four characters, never a value, and the `.env` line to add for any
  that are missing. The bundled services read their keys through it at the
  moment of use (comms, payment, AI providers, voice, RAG embeddings,
  OAuth), so every key read on those paths is now async; a setting of your
  own can stay on `settings`, and typing it `Credential` lists it on the
  page. `OPEN_ROUTER_API_KEY` is now a
  setting, and the LLM7
  provider is registered under the key it actually reads, `LLM7_API_KEY`.
- A troubleshooting page for stale or truncated files in dev containers on
  macOS Docker Desktop.

### Security

- **The Overseer is admin-only.** Every Overseer page, live stream and htmx
  action needed only a signed-in account, and with registration open by
  default that was anyone: a new account could list every route, read
  handler and migration source, peek at live Redis values, administer users
  and load models. One dependency on the pages router now admits admins
  only: an email in `ADMIN_USER_EMAILS`, or the `admin` role under
  `auth[rbac]` (`AUTH_ENABLED=false` still passes). Non-admins get an
  "Admins only" page that says how to get in; fragments and streams answer
  403. With `AUTH_ENABLED=false` it opens without signing in (a request
  with no session now resolves to the dev user). `require_admin`, for
  routes you protect yourself, uses the same definition; the API's own
  operator routes keep their existing checks. **Before upgrading, add your
  email to `ADMIN_USER_EMAILS` in `.env`**, or the Overseer will refuse you.
- **Signing a session out ends it at once.** Revoking a session (logout,
  "Sign out" on a device, "Sign out everywhere else", a password reset)
  only revoked its refresh token, so its access token kept working until
  it expired, up to `ACCESS_TOKEN_EXPIRE_MINUTES` later. Access tokens now
  carry their session's id (`sid`), and each request checks that the
  session is still live. The web `/logout` now revokes the session on the
  server too; it only dropped the browser's cookies. A refresh revokes the
  old token and issues its successor in one commit, so a session is never
  briefly without a live token. Tokens issued before the upgrade have no
  `sid` and expire as before.
- **"Sign out everywhere else" keeps this device signed in from any
  client.** Which session was the caller's came from the refresh cookie,
  which a bearer client (the Flet dashboard) never sends, so it signed the
  caller out with the rest and never marked a session "Current". It comes
  from the access token now, and the web Overseer's Sessions list marks
  "This browser" without a sign-out button.

### Fixed

- **A comma inside brackets stays in its item.** `--components
  "inference[ollama,docker]"` split at the inner comma and crashed, in
  `init`, `aegis add`, `aegis remove` and `aegis remove-service` alike (the
  inference docs' own `aegis add inference[ollama,docker]` hit it, and so
  could the "Recreate this stack" line `init` prints). Every list now splits
  only on top-level commas.
- **`payment[stripe]` is accepted.** The payment service declared no
  options, so spelling out its provider was refused as an unknown value; it
  now declares `provider` (Stripe, the only one today).
- **The Overseer's Logfire analytics work on Logfire 5, and stay inside the
  query budget.** Logfire 5 moved the query client out of
  `logfire.experimental`, so on new projects the health check reported
  "query client not installed" and the trace analytics stayed empty; both
  locations are tried now. The three queries run one at a time instead of
  at once (the read token's concurrency limit answered with 429s), results
  are cached for 10 minutes instead of 2, and the cache and failure backoff
  live in an owner-only file keyed by the read token, so a hot reload no
  longer starts over and queries again. The observability docs now say to
  use a read token per deployment: the budget belongs to the token.
- **`aegis update --to-version <short sha>` advances `_commit`.** Run from
  uvx, the target was resolved with `git ls-remote`, which matches ref
  names and never commits, so after a conflicted update `--finish` printed
  "Update finished!" with `_commit` still at the old baseline and the next
  update re-applied everything. The target is now resolved to a full SHA
  when the update starts (an abbreviated SHA through a bare, treeless
  clone), stored with a conflicted update for `--finish`, and an update
  whose target resolves to nothing stops before changing a file.
- **Bad `--components`/`--services` input is a one-line error, not a
  traceback.** `redis[`, `payment[paypal]` and other malformed or unknown
  bracket values now print what was wrong (and the valid choices) and exit 1.
- **Building a model no longer writes its key into the process environment.**
  `model_for` stamped the provider key into `os.environ` on every call, so it
  outlived the call and answered for every model built after it (and leaked
  between tests). The key now goes to the model's own provider client
  (pydantic-ai's provider for the same name).
- **arq's media queue records its jobs in task history.** Each arq queue
  carried its own copy of the worker and job hooks, and the media queue's had
  lost the task-history calls, so its jobs never appeared there. The hooks now
  live once in `app/components/worker/arq_hooks.py` (arq stacks only), and
  every queue assigns them in its own `WorkerSettings`, where arq reads them.
- **Projects on Python 3.13 import again with the AI service.** A method
  annotated with its own class (`AIServiceConfig.from_settings ->
  AIServiceConfig`) raises `NameError` at import on 3.13, which evaluates
  annotations when the `def` runs; 3.14 defers them, and new projects, CI and
  the live app all run 3.14, so nothing caught it. The AI, RAG, speech-to-text
  and text-to-speech configs, the RAG config's `TYPE_CHECKING`-only
  `Settings`, and three test fakes now use `Self` or a quoted name, and
  `test_template_annotations_py313.py` reads every template module (`.py.jinja`
  rendered with every option on) for an annotation 3.13 cannot evaluate yet.
- **Adding an option to an installed service leaves the project as `init`
  would.** `aegis add-service "ai[...,voice]"` on a project with `ai` added the
  voice-only files but left every file it already had as first rendered: the
  speech API was a one-line stub the router never mounted, and `AIService` had
  no `stt` or `tts`. An option upgrade now creates only what the new option
  adds and re-renders the service's existing files through the same 3-way
  merge shared files get, so an edited file keeps its edits. It no longer
  re-creates files the project deleted. Auth level upgrades take the same path
  instead of overwriting a fixed list of files, edits and all.
- **An option that is off ships none of its files on any add path.** Adding a
  service copied option files that sat inside one of its always-copied
  directories: `ai` without voice brought the whole voice package and a stub
  speech router, `ai` without RAG its chat context modules, and `auth` without
  org or OAuth their modules. The manifest now gates every file `init` removes
  for an option, and a test holds the two to each other.
- **`add-service` writes no bracketed answer keys and re-adds no database.** A
  component a service pulls in by option (`database[sqlite]`) was looked up as
  `include_database[sqlite]`: never found, so an installed database was added
  again and the junk key stayed in `.copier-answers.yml` for good. Answer keys
  drop the options now.
- **An add formats only what it wrote.** It ran `make fix` over the whole
  project, reformatting files the project keeps as they are; it now runs ruff
  on the files the operation changed.
- **No migration from the host while the dev stack holds the SQLite file.**
  The containers' open connections then read a torn copy through Docker
  Desktop's file sharing ("database disk image is malformed") until they
  restarted. `add-service` now refuses before writing anything and says to
  stop the stack, run it, and start the stack again; every other path that
  migrates from the host refuses at the migration.
- **AI routes keep provider and service errors in the log.** The chat, chat
  stream, conversation, speech and voice preview routes returned exception
  text, which can carry keys, URLs or SQL; they log it and return what failed.
  A transcription or synthesis stream that fails before its first chunk is a
  503 now, not a broken response.
- **Transcription works with the gpt-4o models.** OpenAI's
  `gpt-4o-transcribe` and `gpt-4o-mini-transcribe` reject `verbose_json`,
  which every call sent; only Whisper models get it now.
- **Form fields no longer show a double border when focused.** DaisyUI's
  inputs, selects, text areas and file inputs drew a focus outline offset
  outside their border (the chat model picker's search box, the Voice
  section's fields); they now focus like the rest of the Overseer, with
  the border turning teal.
- **A new column no longer turns the query baseline into new findings.** queryspy
  knew a repeated statement by its whole SQL, select list included, so adding a
  column renamed every SELECT on that table, the baseline read as all new, and
  the fix was a 40-minute sweep of every stack. Generated projects now key a
  statement on its shape, its SQL with the selected columns collapsed
  (`tests/_queryspy_shape.py`): a new column changes no entry, while a new
  WHERE, join, `DISTINCT` or a call site in another function still counts as
  new. The shipped baseline and the per-stack fixtures are rewritten in shapes.
- **The dev Plaid tunnel carries only Plaid.** `make serve` started a cloudflared
  quick tunnel to the whole webserver in every finance stack with Plaid, credentials
  or not, which put an app with no login on a public trycloudflare.com address. The
  tunnel now starts only when the env file has `PLAID_CLIENT_ID`, and a tunnel guard
  middleware refuses every request Cloudflare forwarded (404, or a closed
  websocket) unless it is `POST /api/v1/finance/webhook/plaid`.
- **`aegis add` no longer sends you to `aegis update` for parts it just
  updated.** It named every installed service whose templates mention the
  new component, even though the add had re-rendered them; it now names only
  a service with a file the add could not bring up to date (a conflict, or
  an edited file it kept). The add also reported files it had just written
  as "Merged template changes into your customized file": the comparison
  read ruff's import ordering as an edit, and now looks past formatting the
  way the pristine check already did.
- **Adding a component no longer drops a test for a frontend the project
  does not have.** The scheduler and worker listed their web Overseer page
  tests unconditionally, so `aegis add scheduler` on a project without htmx
  added `tests/web/test_overseer_scheduler.py` and broke test collection.
  They ship with htmx now, as every service's do.
- **`aegis add scheduler --backend sqlite` writes the scheduler's
  migration**, as `init` does. Only Postgres got one, so a project that
  gained the scheduler later failed its own revisions-match-models check.
- **The dev Tailwind watcher restarts when it stops rebuilding.** It could
  keep running while ignoring every change, so new classes never reached
  `app.css`. A small supervisor now restarts it when it exits, or when a
  template, script or stylesheet changed and no build followed; a build is
  Tailwind's own "Done in" line, since it skips rewriting an unchanged
  `app.css`.
- **The scheduler describes a job's schedule one way.** Two copies of the
  formatter disagreed on cron ("Cron: hour=2, minute=0" against "Cron
  schedule"); both paths use one now.
- **Delete confirmations say what the delete does.** The dashboard said
  "Permanently delete ... This cannot be undone" for users and
  organizations, which are soft-deleted and restorable; both dashboards
  share one wording now.
- **Hints name the project's own CLI**, not `my-app`, in the load-test and
  insights empty states and the payment CLI.
- **Finance tests no longer depend on the date they run.** They seeded
  fixed dates while the service reckoned "today" (its 30- and 90-day
  windows, the budget month, what is overdue) from the real clock, so the
  suite failed on dates nobody chose: two tests broke on 2026-09-27 and
  2026-09-30, and moving the clock forward broke up to 19. The test
  conftest now pins the finance calendar to one day
  (`@pytest.mark.real_clock` opts out); the service, its API and the
  provider syncs read the date only through `current_date`, which the
  guard now enforces for the UTC forms too; and tests that drive finance
  code date things by the same clock. Swept all 1,440 finance tests with
  the clock moved to month ends, a leap day and 2030: all pass.

### Changed

- **Breaking: the pending-change routes moved from `/api/v1/finance/changes`
  to `/api/v1/changes`.** The propose/approve queue is shared now, so its
  routes are no longer finance's. The old path is gone, with no alias. Every
  caller inside the template (the chat panel's cards and the finance
  modal's approvals section) was updated; anything outside it that calls
  `/api/v1/finance/changes[...]` must switch to `/api/v1/changes[...]`.
  The paths under it are unchanged.

- **App containers run their program directly, and the webserver shuts
  down cleanly.** Every app container started as `uv run entrypoint.sh`
  wrapping `uv run <program>`: two idle `uv` processes per container and a
  lock check each on every start, although the image is synced at build.
  The entrypoint now `exec`s each role's program from the venv, under
  `init: true` (tini) to reap children and pass signals on; in dev one
  `uv sync --frozen` still lands a dependency added on the host. Measured on
  a generated stack: about 25 MB less per app container (scheduler and
  workers 108 MB to 83 MB, webserver 248 MB to 221 MB). The webserver's
  branch also lacked `exec`, so `docker stop` killed it by signal (exit
  143) before its shutdown hooks ran; it now exits 0 after "Application
  shutdown complete".
- **With a worker, scheduled jobs run on the worker.** The scheduler ran
  every job in its own process, and "Run Now" ran it inside the webserver,
  on the event loop that serves every page and under the webserver's
  limits. Scheduled jobs are now listed once, in `SERVICE_JOBS`
  (`app/components/scheduler/jobs.py`). In a stack with a worker, the
  scheduler enqueues each by name onto the system queue, and the worker
  registers the same list as tasks: arq, TaskIQ and Dramatiq alike, with
  a longer timeout for the long jobs. "Run Now" and `tasks trigger` repeat
  the stored call, so a manual run lands on the worker too, and the API
  response says where it ran (`ran_in`). The heartbeat stays in the
  scheduler. The Scheduler page's run history now times the enqueue; the
  run itself is on the Worker page. Stacks without a worker are unchanged.
- **Successful scheduled runs no longer log.** APScheduler wrote two INFO
  lines per run, the heartbeat's alone every 15 seconds. Failures still
  log.
- **Backups only where your edits are at stake.** Regenerating a file
  nobody had edited left a `.backup` beside it (`CLAUDE.md.backup`,
  `Makefile.backup`, ...) holding nothing but formatting. A file is now
  backed up only before a merge rewrites a version you changed.

### Added

- **`aegis plugins search` reads the plugin directory** at
  aegis-stack.io/plugins: what is published, whether it is verified, the
  `aegis-stack` versions it supports, and how to add it. Installed plugins
  are marked. It used to say the registry was not available yet.
- **Plugins have their own docs section** (overview, creating, publishing),
  the CLI reference covers `aegis plugins`, `remove-service`,
  `deploy-cd-setup` and `deploy-exec`, and the README mentions plugins.

### Fixed

- **`aegis remove <plugin>` takes out everything `add` put in.** It deleted
  only what the plugin's manifest listed, so a file the manifest forgot
  stayed behind: crawl4ai's tests, importing modules just deleted, broke the
  project's suite. Remove now also deletes what the plugin's template tree
  rendered, except paths aegis's own templates produce.
- **Removing a plugin keeps its data, and the project stays consistent.**
  `aegis remove <plugin>` left the plugin's tables in the database and its
  revision on disk with no models behind it, so the project's own drift
  check failed on every project that had removed one. Remove now writes a
  revision that exports each of the plugin's tables (JSON lines under
  `STORAGE_ROOT/plugin-exports/`) and drops them; re-adding the plugin
  recreates them and restores the newest export, loading the columns that
  still exist and skipping rows the table refuses. Both steps run inside the
  migrations, so a deployed database does the same when it migrates. The
  project gains `app/cli/migrate_drop.py` and `app/cli/plugin_data.py`.
- **A plugin with migrations no longer makes `pyproject.toml` look edited.**
  Its alembic pin was written outside the template, so every later change
  merged the file instead of re-rendering it; the template now pins alembic
  for such a plugin. The pin check also read the dependency list only up to
  the first `]` (inside `uvicorn[standard]`) and could add a second pin.
- **`aegis plugins create` names the real file to edit**, not
  `src/aegis_stack_<name>/plugin.py`.
- **`aegis plugins info` reports a plugin's project command.** It said
  "CLI: no" for crawl4ai, which adds `crawl`; it now shows the project CLI
  and any `aegis` sub-command separately.
- **`aegis deploy*`, `init` and `remove` help no longer print a literal
  `\n`** after each example.
- **The finance analyst test no longer fails as the calendar moves.** The
  demo seed anchored on the real date while the note was written for a fixed
  one; once they drifted a month apart the note's cash section went missing.

## [0.13.2] - 2026-09-25

### Changed

- **The worker modal's live feed connects when the modal opens.** Every
  dashboard tab used to open `/events/worker/stream` and start a 10 Hz
  flush loop at page load, then discard every event until someone opened
  the worker modal - one long-lived stream and Redis subscription per tab.
  Both now start on show and stop on hide; the stream's per-connect
  baseline means the counts are the same. Its log lines carry the page's
  `session_id`, so several tabs no longer read as one listener started
  twice.

### Fixed

- **Startup no longer stamps past a migration that never ran.** Adoption
  stamped every pending revision whose objects already existed, so
  APScheduler's job table (built by the scheduler on first boot) proved
  the scheduler revision ahead of AI revisions that had not run, and the
  version moved over their DDL. Adoption now stops at the first revision
  it cannot prove, and startup upgrades one revision at a time, adopting
  again after each, so a revision is adopted only once the ones before it
  exist. Order comes from the revision chain, not string comparison.
- **Only migrations that touch the LLM catalog empty it.** Every AI
  revision cleared the catalog tables before its DDL, so any AI change
  (a new voice table) wiped the synced catalog until the next sync. The
  clear is now emitted only when a revision's upgrade operates on those
  tables.
- **The scheduler survives a failed job-store write.** APScheduler 3.x
  retries loading due jobs but not the write-back after a run; a failed
  `update_job` (SQLite "database is locked") escaped before the timer was
  re-armed, so the scheduler never woke again while its process stayed up
  and Docker never restarted it. A failed pass now logs and retries after
  `jobstore_retry_interval`.
- **The scheduler shares the object store again.** Its own `volumes:` list
  replaced the shared one (YAML merge keys never join lists), so it lost
  `storage-data` and every scheduled job ran against a private, empty
  `/data/storage`. The backup mount moved onto the shared block, and a test
  holds every app container to the store and every mounted volume to a
  declaration.
- **The scheduler healthcheck runs the heartbeat module.** The beacon path
  and the 60-second window lived in the module and again in an inline
  compose string; `python -m app.components.scheduler.heartbeat` now
  decides. The dev asset watcher no longer inherits an HTTP healthcheck for
  a server it does not run, so it stops reading unhealthy.
- **AI chat errors reach the client as what they are, and no further.**
  `ProviderError` and `ConversationError` subclass `AIServiceError`, and the
  handlers caught the base first, so both surfaced as a 503. The chat
  endpoint, its stream, voice chat and `/ai/health` also sent unexpected
  exceptions' text to the client; it is logged instead. The `ai record`
  command creates its speech file rather than naming one with
  `tempfile.mktemp`.

- **A failed `add-service` leaves the project as it found it.** A failure
  after the first file was written - migration generation, say - left the
  service's code in the tree, the answers file saying it was enabled, and
  no schema: the project would not start, and a retry stopped at "already
  enabled". The command now requires a clean git tree, marks a backup
  point, and resets to it on any failure, so it can simply be run again.
- **Adding a service re-renders what other installed services branch on
  it.** A service's files were copied once and never rendered again, so a
  template that depends on another service's flag kept its first render:
  `add-service auth` left the scheduler, worker, blog, comms, insights, AI
  and htmx routers without the auth guards they render once auth exists,
  and finance and payment models without their owner keys. Those files now
  go through the same three-way merge as shared files, and only the ones
  whose output changes are touched.
- **Adding auth to an existing finance project creates the owner keys.**
  Generated together, finance's owner columns reference `user`; added
  later, none did, and nothing said so. Beyond the models not re-rendering,
  the generator dropped a new key whose column an index already covered,
  and routed keys on existing tables to whichever revision ran first. The
  keys now land in the finance/auth link revision, after the sentinel row
  they point at, so Postgres accepts rows owned by it; both paths produce
  the same schema.

- **A closed dashboard tab stops polling within a minute, not an hour.**
  Page loops check whether their tab is still open, and the check read
  Flet's connection object, which Flet keeps through a disconnect and drops
  only when the session is reaped, an hour later by default. So the
  30-second grace never started: a closed tab kept refreshing the dashboard,
  flushing the worker modal and listening for worker events for that hour,
  and held a granian worker open across a reload. The check now reads
  `page.expires_at`, the state Flet itself sets on disconnect and clears on
  reconnect.

## [0.13.1] - 2026-09-23

### Changed

- **Owner scoping lives in one place.** `get_owner_user_id` was defined
  twice, identically, in the finance and documents services; it is now one
  dependency in `app/services/shared/deps.py`. The 47 hand-written
  "filter by owner unless standalone" branches and 31 "store a standalone
  owner as 0" conversions are two helpers beside `owner_clause` in
  `app/services/shared/queries.py`. Behaviour is unchanged.

### Fixed

- **`make serve` in an htmx project no longer strips the developer's own
  virtualenv.** The entrypoint decided it was in a container by
  `$DOCKER_CONTAINER`, which the dev `build-static-watcher` never set, so
  the watcher ran `uv` against the host's `.venv` through the bind mount:
  a Linux interpreter went in, and the host's next `uv` rebuilt the venv
  without pytest, ruff or ty. A container is now recognised by the file
  its runtime writes into every one (`/.dockerenv`, podman's
  `/run/.containerenv`); `DOCKER_CONTAINER` still forces it.
- **On Postgres, chat turns and usage rows are stored again.** asyncpg
  rejects a timezone-aware value for a `timestamp without time zone`
  column: a conversation's first turn failed to persist, and
  `record_usage` swallowed the same error, so the usage ledger recorded
  nothing, costs read zero and the per-user daily budget never tripped.
  Both write naive UTC now, through `utcnow()` and a new `as_stored()`.
  Saving a thread is one membership query instead of one select per
  message.
- **Calls routed through a provider are priced.** A model reported as
  `deepseek-v4.1-flash` never matched the catalog's
  `openrouter/deepseek/deepseek-v4.1-flash`, so it cost $0.00. The lookup
  now matches the name exactly or as a whole trailing segment, and the
  price is cached in the shared cache instead of queried on every turn;
  the catalog sync clears it.
- **In a stack with auth, a finance category someone creates is theirs.**
  The category table was designed per owner (a NULL owner is a shared
  seed), but every writer created shared rows and every reader returned
  all of them, so one user's typed or imported categories appeared in
  every other user's picker. Categories and aliases a user creates now
  carry their owner; pickers, alias resolution, budget suggestions and goal
  parsing see the seeds plus the caller's own. Alias precedence also sorts
  NULL owners last, which Postgres had reversed. Stacks without auth are
  unchanged. Categories created before this stay shared: nothing records
  who made them.
- **The webserver is no longer the most throttled container in the stack.**
  A compose `cpus` limit stops a process for the rest of each period once
  its share is spent, and the webserver - the one process a person waits
  on, and a single event loop - was capped at 0.5 while background workers
  got 1.0. Measured on a running stack it was frozen in 11.8% of periods.
  It now defaults to 2.0 (override with `WEBSERVER_CPUS`), the scheduler
  to 0.5, and a test keeps every background container at or below the
  webserver.
- **The worker and scheduler stop tracing a UI they never load.**
  `install_auto_tracing` hardcoded `app.components.frontend`, so every
  process announced frontend tracing at boot. Only the web process asks
  for it now.
- **`select_field` works in a plain form.** The htmx dropdown bound its
  value with `x-model` only, so a `<form hx-post>` never sent it. Pass
  `name=` and it posts through a hidden input.
- **Installing a plugin with a dashboard card no longer fails `make check`.**
  The generated card render test graded every discovered card against a
  table of the framework's own cards, and a plugin cannot edit that file,
  so any plugin card failed on arrival. A card with no recorded count is
  now treated as a plugin's and skips only the count check; the framework
  keeps its own cards in the table with a test of its own.
- **A granian reload no longer leaves nothing serving the port.** Granian
  waits on a stopping worker forever by default, and a worker holding an
  open dashboard session never finishes stopping. With reload on, a stuck
  worker is now killed after five seconds and replaced.
- **Pinning a loop that is not installed fails with a sentence.**
  `make serve LOOP=rloop` without rloop died inside granian's worker, and
  `bench engines --loop rloop` lost every result the sweep had already
  measured. The loop is now checked before the engine starts, and a sweep
  drops it and carries on.

## [0.13.0] - 2026-09-22

### Added

- **Pick the ASGI server and its event loop.** `WEBSERVER_ENGINE`
  (`uvicorn` or `granian`) and `WEBSERVER_LOOP` are typed settings, both
  defaulting to what shipped before, so `make serve` is unchanged.
  `make serve ENGINE=granian` / `LOOP=...` switch for one run, granian
  refuses a loop it cannot run instead of starting on another, and uvicorn
  can now run on zuvloop. `bench engines` measures the choice on your own
  routes and sweeps the loop axis (`--loop uvloop --loop asyncio`). A new
  ASGI Server docs page names each difference by its symptom.
- **Documents read scans locally before asking a model.** A Tesseract OCR
  tier sits between a PDF's text layer and the vision model; a page that
  reads as words and figures is stored with `method = "ocr"`, anything
  thinner still goes to the model, and a machine without Tesseract behaves
  as before. Pages are now extracted concurrently and land one at a time,
  about 3.3x faster on a multi-page scan.
- **One markdown renderer for anything a model wrote.** Server-side marko
  with GFM (tables, strikethrough, autolinks) that escapes raw HTML in the
  source, so a model can format but never inject markup. Every dashboard
  markdown view gains a copy button that hands over the raw source, not the
  fenced display.
- **Every chat tool call is recorded**, keyed to its turn, so an agent with
  twenty tools can be reasoned about: which are never reached for and how
  often a turn spends its whole call budget. The usage ledger now actually
  stores `duration_ms`, which it accepted and silently dropped at every
  call site.
- **A generated project gates its own CI on N+1 queries.** It ships
  `.queryspy-baseline.json` and its test job runs strict against it;
  `make check-queries` / `check-queries-baseline` do the same locally.
  Each stack in the matrix now owns its own baseline.
- **Cached payloads are namespaced by the deployed commit.** `aegis deploy`
  stamps `BUILD_ID` into the server's `.env`, so a deploy never serves a
  cached response shaped by the previous code.
- **A dashboard session outlives the webserver process.** The rotating
  refresh token persists in client storage (never the access token), so a
  deploy or hot reload no longer sends every user back to login.
- **Any worker job can report where it got to**, and the system worker is
  sized for the imports and extractions it actually runs rather than
  maintenance chores, which an 18,000-row finance import was OOM-killed on.
- **SQLite backups take a consistent snapshot** rather than copying a file
  that may be mid-write.

### Changed

- **The chat store and usage ledger are async.** They were the last
  request-path code on the sync SQLite engine, where a slow model turn could
  freeze the whole webserver on "database is locked".
- **The dashboard repaints the component that changed, not the board.**
  Cards, the table and the diagram reuse their controls across refreshes,
  and a modal that already knows a component's status applies it to that
  card directly.
- **Oversized modules became packages** under the module size budget: the
  insights and modal-sections surfaces, eight dashboard modals, the finance
  insight rules, `cli/rag.py` and others. Import paths are unchanged.
  `BaseCard`, which no card could inherit from, is deleted.
- **A generated project's test app is built once per session**, with
  dependency overrides cleared around each test; on a downstream suite this
  took the full run from 22 to under 10 minutes.
- **The README is wired per plugin.** Each plugin spec declares its own
  README lines, so a new service can no longer be absent from the README
  its project ships with.
- Windows users meet `uv run poe` in step 3 of Installation, before the
  first `make` that would not work for them.

### Fixed

- **sqlmodel is pinned below 0.0.45**, which rejects every naive UTC
  timestamp the template writes; a fresh project resolved 0.0.46 and failed
  3,617 tests. A project generated while 0.0.45+ was installed has
  revisions naming its `UTCDateTime`; `alembic/env.py` keeps that name
  resolvable below the pin, so those projects still update and migrate.
  The arq worker no longer dies on its own event loop, and the generated
  suite now sees database locks.
- **`add-service` checks template version compatibility** like `add` and
  `remove` already did, and a foreign key onto a sentinel row gets a
  migration signature, so adding auth to a finance project that has been
  used migrates instead of installing code with no schema.
- **`auth[oauth]` on `add-service` enables OAuth** instead of being parsed
  and dropped.
- **An `ai` stack without a database boots.** Three modules imported
  `app.core.db` at module scope.
- **documents + auth passes its own API suite** on a fresh init, and the
  combinations nobody generated are now exercised.
- **A corrupt Flet tree stops every loop on the page**, not only the
  dashboard refresh, and a guard checks the control actually being updated
  (the documents modal failed to open).
- `api/llm` and `api/rag` modules are named `routes`, so the package export
  no longer shadows the module.
- A blog page of posts costs the same queries as one post.
- Add and update write the same answers init does; the vestigial
  `scheduler_with_persistence` question is removed.
- The test suite no longer rewrites the developer's global git identity,
  and `uv add --dev` no longer uninstalls pytest.
- A failed old-template render during `update` aborts loudly instead of
  turning every file into a conflict.

## [0.12.1] - 2026-09-14

### Fixed

- **A column added to a table that already has rows gets a value for them.**
  Revisions are derived by diffing the models against a scratch database
  that is empty by construction, and every database the revision then runs
  on is not. A 0.10.1 project with the ai service updated its files and
  then failed to migrate: `org_id` arrived NOT NULL with nothing to fill
  the rows that predate it. This is not an ai problem - SQLModel renders
  `Field(default=True)` as a Python-side default the database never sees,
  so any service adding any required field to an existing model shipped the
  same failure, and only `X | None` fields were safe. A NOT NULL column
  added to an existing table now carries a server default taken from the
  model's own default, so fresh and upgraded databases stay identical. A
  required column with no default at all stops generation and names itself,
  rather than dying inside alembic on someone's data. For the one case this
  release has to cross, `ServiceMigrationSpec.cleared_tables` empties the
  derived LLM catalog before the DDL and the next `llm sync` writes it
  again; `llm_usage` is history and is never touched.
- **The upgrade matrix checks that the database moved, not just that the
  merge was clean.** An update whose migration failed still exits 0, so
  every pair passed while a real 0.10.1 ai project could not migrate at
  all. Each pair now asserts the database reached the revision the update
  wrote, and the generator's backfill has fast unit tests that run on every
  pull request rather than only in the nightly suite.

## [0.12.0] - 2026-09-14

### Added

- **`aegis deploy-exec`: one command against a deployment, scriptably.**
  `deploy-shell` opens an interactive shell, so it cannot be piped, put in
  a runbook or run from CI, and the alternative was hand-writing the ssh
  plus the whole compose-file chain. Forget one `-f` and the command runs
  against a container assembled from different files than the deployment
  itself. `deploy-exec` resolves the same invocation the deploy uses and
  streams the output back.
- **An N+1 gate that runs on every database stack.** Generated database
  projects get queryspy in the dev extra and a `make check-queries` target;
  the plugin is inert on a plain pytest run. The framework's stack matrix
  runs its existing pytest step with `--queryspy-strict` against one
  baseline fixture covering all 14 database stacks, since entries key on
  paths relative to the generated project: a new finding fails, the known
  ones do not. `make queryspy-baseline` (`STACKS=a,b` to limit it)
  regenerates the fixture from the working-tree templates, so a model
  change that rewrites statement text is one command rather than a hand
  edit of a 364-entry file.
- **`app/core/graphql.py`: a small, injectable GraphQL client.** Nothing in
  a generated project spoke GraphQL before, and the first consumer needs to
  (GitHub's REST stargazer list cannot enumerate past 40k stars; the GraphQL
  connection can). `GraphQLClient(endpoint, headers=, timeout=, transport=)`
  owns one connection pool and a single `query()`, and turns the two things
  every caller gets wrong into typed errors: a `200` that carries an
  `errors` array raises `GraphQLError`, and any `httpx` failure raises
  `GraphQLHTTPError` instead of leaking the transport's exception types.
  `transport` is the seam - tests pass `httpx.MockTransport` and never
  monkeypatch `httpx`. Endpoint-agnostic on purpose; an API-specific
  client subclasses it. REST callers are deliberately untouched.

### Changed

- **The models are the schema, and migrations are generated from them.**
  90 hand-written table declarations used to restate what SQLModel already
  said, and the two drifted. `aegis init` and `aegis add` now run the
  generated project's own migration generator in its venv: replay the
  existing revisions onto a scratch database, autogenerate the difference
  against the model metadata, prune to additive operations, write one
  revision per service. Ownership comes from where a model lives, cyclic
  foreign keys emit once both tables exist, and a generated revision
  declares its own stamp signature so startup re-adoption reads it off the
  revision rather than a parallel table. A Postgres oracle asserts the
  diff against the models is empty, and every generated project carries
  the same check on SQLite. `migration_generator.py` drops from 5,080
  lines to 775, and a documents-only stack ships a migration at last: the
  gate is now the same function that decides which services need one.
- **`aegis update` derives the answers it used to invent.** A question
  added after a project was generated has no answer in that project's
  `.copier-answers.yml`, so copier rendered with the template default: a
  guess about the project, made silently, before anything else ran. The
  answers are now re-derived from the project itself and written before
  copier runs, so every downstream step sees one picture. `ollama_mode`
  comes from the URL the project actually talks to, the finance provider
  flags from the settings it renders. What genuinely cannot be derived is
  computed rather than listed: an answer can only be missing if its
  question was added after the project was generated, which git records,
  so the at-risk set is a diff of `copier.yml` against the oldest
  supported release (7 questions, not the 53 a hand-kept list claimed).
- **A conflicted update reports every conflict, and can be finished.** The
  report only listed `.rej` files, but our 3-way merge leaves inline
  `<<<<<<<` markers instead; on one project 60 such files went unmentioned
  and `make check` died on the first of them. The written tree is now
  scanned for markers as well, and both kinds print with their own
  resolution step. Nothing ever completed the job either: the conflicted
  run records its target in `.git/aegis-update-pending.json`, and `aegis
  update --finish` refuses while any conflict remains, then runs the
  missing migrations and post-generation tasks, advances the baseline,
  clears the record and drops the backup tag.
- **An update says what changed before you deploy.** Two facts are knowable
  at update time and invisible afterwards, and both now print in one
  "Before you deploy" block. Any active `.env` key the updated `Settings`
  no longer declares is named, with its replacement where one is known,
  because the alternative is a first-boot crash loop on a pydantic "extra
  forbidden" error with nothing pointing back at the update. Behavior
  changes come from a registry where whoever changes runtime behavior
  declares it once: the version that introduced it, the stacks it applies
  to, and the setting that restores the old behavior. Nothing is inferred
  from a diff, and `.env` is reported on, never edited.
- **An update re-locks, exports orphan scheduler jobs, and scopes the image
  tag.** `uv sync --upgrade` runs on the update path and on `--finish`, so
  a conflicted update re-locks once completed. The scheduler sweep writes
  the rows it is about to delete to `DATABASE_BACKUP_DIR` first, logs the
  path at WARNING, and deletes nothing if the export cannot be written.
  `AEGIS_STACK_TAG` defaults to the project's own slug instead of a shared
  `aegis-stack:latest`, and an update names a project still on the old
  default.
- **A provider is described once.** A provider used to be stated nine
  times across four files: the enum, a capabilities table, an API-key map,
  a model-class if/elif chain, a dependency map, a module map, a key-URL
  map, a supported-providers tuple and the factory's base-URL branches.
  Adding one meant editing all of them, and three tests existed only to
  police the gaps. They are one registry now, beside the enum, and
  OpenRouter is one of the entries.
- **`/health/` is a liveness probe; component status moved to
  `/health/detailed`.** The basic endpoint walked every component on each
  call, and Docker, Traefik and the dashboard all polled it, so an idle
  stack spent measurable CPU checking itself. `/health/` now answers in
  constant time with an empty `components` field, and `/health/detailed`
  reads a shared status cache: one full walk at most every ten seconds no
  matter how many callers ask (`STATUS_CACHE_TTL_SECONDS`). Idle CPU on a
  full stack dropped from 13.4% to 0.26%.
- **The scheduler proves it is alive with a heartbeat file, not an HTTP
  probe.** `heartbeat.py` touches `/tmp/aegis-scheduler-heartbeat` on a
  schedule and the compose healthcheck checks its age; the two worker
  services drop their redundant healthchecks. The Flet frontend keeps one
  health session per page instead of one per view (`session_health.py`).
- **`system/health.py` is split by component.** Redis, ingress,
  observability and Ollama checks live in `health_cache.py`,
  `health_ingress.py`, `health_observability.py` and `health_ollama.py`,
  each gated on its component; the module drops from 1456 lines to 714.
- **A scaffolded plugin pins the aegis-stack that made it.** The scaffold
  emitted an unpinned `aegis-stack` dependency, so `pip install
  aegis-stack-<name>` could resolve an older aegis-stack whose `PluginSpec`
  has no field the plugin sets, and the failure landed on the plugin's user
  as a validation error nobody could place. The floor is now the scaffolding
  version.
- **A plugin does not have to be on PyPI.** `aegis` never installs plugins
  itself, so a path or git-URL install is discovered through the
  `aegis.plugins` entry point exactly like a published one. The Plugins page
  documents the source-only path and the `aegis-stack-plugin` GitHub topic
  the directory finds them by, and says what the two listing sections
  differ on: a published plugin resolves by version and carries an install
  command, a source-only one carries its repository link and pins nothing.

### Removed

- **The `finance_import` question.** It shipped with the finance service as
  one of three sub-flags and, unlike the other two, was never wired to
  anything: no template file referenced it, no `aegis` code read it, no
  other question depended on it. Every finance project since has been asked
  whether to include Quicken/OFX/CSV import and got the import surface
  either way. The importers, models and CLI surface ship on the finance
  service alone, which is what the code always did, so deleting the
  question changes no output.

### Fixed

- **The conflict report told users to delete their own code.** The printed
  step read "keep the right side of each block", and the right side is the
  template render. An inline marker block exists only where both sides
  changed the same region, so that advice was wrong in exactly the cases it
  printed for: on one project it would have dropped `.dockerignore` entries
  for a 20 GB archive, three worker services, every task registration and a
  static assets mount. The steps now say each block is a hand merge and that
  both changes usually have to survive, and the markers are labelled
  `your project` / `old template` / `new template` instead of `current` /
  `other` and unreadable temp paths.
- **`LOGFIRE_TOKEN` in `.env` passed the guard but never reached
  `logfire.configure()`.** The guard reads it through pydantic-settings,
  which loads `.env`; logfire resolves its own token from `os.environ`,
  which `.env` never populates. The two views disagreed, the guard passed,
  and `configure()` raised. Because the app factory installs auto-tracing at
  import time, the application stopped importing at all outside a container,
  where compose exports the token for real.
- **`--to-version HEAD` left a project permanently unversioned.**
  `_template_version: HEAD` is not a version, so every later compatibility
  check parsed it to nothing, returned UNKNOWN and fell off the end of the
  validator with no warning: that project was never told its CLI and
  template had diverged again, across a major version included. A
  non-version ref is now placed against the template's release tags, UNKNOWN
  warns instead of passing silently, and a run that used `--template-path`
  says outright that the project is pinned to a path only that machine has.
- **A pending resume swallowed the flags you just typed.** The resume branch
  was taken before any flag was read, so `--to-version`, `--template-path`
  and `--dry-run` were discarded without a word, and the flags are corrected
  precisely when the first run went somewhere unintended. `--dry-run` was
  worse than silent: with pending state it ran post-generation tasks,
  advanced the baseline and deleted the backup tag, which is the recovery
  point the dry run exists to protect. A disagreeing flag is now refused by
  name, and a dry run reports the pending target and touches nothing.
- **Updates delivered migrations the project predates, and stopped
  reporting a failed upgrade as success.** A project generated before a
  revision existed never received it, because migration generation was
  wired into `add-service` but not into `update`; it now runs before the
  upgrade, so the database is never stamped past a revision that lands
  afterwards. A failed `alembic upgrade` was discarded by the caller, and
  the command printed "Update completed successfully" over a migration that
  never applied. The app was what crashed, on its first request.
- **An update planted an empty file for every gated-off template that
  changed.** A whole-file Jinja gate that is off renders to a lone newline.
  `init` sweeps those stubs; the two update paths that create new files had
  no equivalent, so a project with no worker collected
  `tests/components/test_worker_registry.py` and friends. Both paths now
  apply the same rule: a rendered file with no non-whitespace content is
  absent, not new. `__init__.py`, the one legitimately empty file, is kept.
- **A merged `pyproject.toml` could silently break every Python merge that
  followed.** The template and one project had each added a `[tool.djlint]`
  table in different places; the textual merge kept both and called it
  clean, after which every ruff normalization failed on the duplicate table
  and formatting read as edits in every `.py` file. One update reported 139
  conflicts, 95 of them from this. Files carrying ruff's config now merge
  last, and a merged `pyproject.toml` that no longer parses is reported as
  a conflict instead of being handed to the tools that cannot read it.
- **Startup re-adoption stamped nothing, and a deploy lost what was
  removed.** The stamp pass built an inspector inside a session block and
  used it after the block closed, so every lookup raised on a dead
  connection and every raise was swallowed by a bare `except`: the column
  map was always empty, only table signatures could ever match, and a
  version pointer below the last table-signed revision replayed that DDL on
  every boot.
- **A non-Ollama project shipped the whole Ollama surface as dead code.**
  Only the importers were gated, not the files, so the card, the modal, the
  health module and two stubs rode along, and one of them could not import
  at all in that mode. The prune now covers them, on update as well as
  init. In the same pass, the settings surface stopped re-deriving an API
  key variable from the provider slug, which reported OpenRouter's key as
  missing while the model worked.
- **Every async session ran the schema with its foreign keys off.** The two
  SQLite pragma hooks had drifted: the sync one enabled foreign keys, the
  async one set the busy timeout, and each was missing the other's. So the
  engine the application uses left its constraints unenforced, and the
  engine the CLI uses failed instantly on a busy database instead of
  waiting. One helper now applies both. Transactions also open with `BEGIN
  IMMEDIATE`: a deferred begin takes no lock until the first write and then
  has to upgrade from the read lock it holds, which is the one case
  `busy_timeout` deliberately does not cover, so a second writer failed at
  once instead of queueing.
- **`STORAGE_ROOT` reached every container.** The compose anchor put it on
  its environment list, but a service that declares its own list replaces
  the anchor's wholesale, and four services do. Inside those containers the
  variable was empty and object storage fell back to the code directory: in
  dev the bind-mounted checkout, in prod a path that vanishes with the
  container while the storage volume it was meant to use stayed empty. The
  value moves to the Dockerfile's `ENV`, which every container sees.
- **A bill's amount described rows that were never its payments.** Almost
  every stream in a real ledger has no expected amount, so the number on
  screen is the average of what was claimed. Attaching a payment backfills
  the payee's other unclaimed rows, which is right, but the net was the
  whole payee rather than the bill, so unrelated rows of that merchant were
  averaged into the bill's amount.
- **A Postgres project's test suite runs.** Every project's tests run on
  SQLite (``tests/conftest.py`` points ``DATABASE_URL`` at a throwaway
  file), but three things only worked on a SQLite project: the async URL
  converter in ``app/core/db.py`` did not know ``sqlite://`` (so
  ``create_async_engine`` got a sync driver and nothing collected), the
  test guard redirected only the async session factory (so a sync
  ``db_session()`` lookup after a write hit a database with no tables:
  Postgres migrations open with ``CREATE SCHEMA``, which SQLite rejects), and
  the SQLite busy-timeout test skipped on dialect rather than on whether the
  project wires the knob. The CI matrix generates no Postgres project, so
  nothing caught it. A generated test now asserts the sync and async
  app-owned sessions share one database.

## [0.11.1] - 2026-09-10

### Changed

- **A plugin's migration can declare how to prove it ran.**
  `MigrationSpec` gains `stamp_signature`, the composer carries each
  plugin's migrations into `_plugins`, and `migration_signatures.py`
  appends plugin entries. Startup re-adoption now stamps a plugin's
  migration on a database that already has its tables, instead of
  replaying the DDL on every boot.
- **`API_BASE_URL` follows the port the app is actually published on.**
  `make serve` shifts `WEBSERVER_HOST_PORT` when 8000 is taken but never
  persisted it, so every CLI that calls this app's own API fell back to
  a hardcoded `localhost:8000`. The resolved port is now written to
  `.env.ports` and read by `Settings`, and `APIClient` uses it.
- **`aegis deploy` no longer fills the host it deploys to.** Rollback
  snapshots live in the deploy directory, which is the build context on the
  server, so `COPY . /code` baked every retained snapshot into the image;
  `.dockerignore` now excludes `backups/`. Nothing reclaimed the images or
  build cache a deploy left behind either, so both are pruned once the
  health check passes (dangling images, and cache older than a week), and a
  deploy refuses to start below 10 GB free instead of dying inside the
  Dockerfile's `apt-get` with the files already synced. On the project that
  hit this, six weeks reached 307 images and 851 cache records on a 77 GB
  host; the image itself was 3.65 GB, of which 2.52 GB was snapshots.
- **Scheduled database backups survive a deploy, and restore.** The job
  wrote to a relative path, which inside the scheduler resolved to the
  container's writable layer: 7.4 GB of dumps, discarded on every container
  recreation. The directory is now `DATABASE_BACKUP_DIR`, mounted from a
  named `backup-data` volume, and `pg_dump` writes the compressed custom
  format restored with `pg_restore --clean --if-exists`. Plain `.sql` dumps
  written before this still count toward retention and restore through
  `psql`.
- **A plugin names itself once and every dashboard surface honours it.**
  `get_component_subtitle` now prefers the `subtitle` a health check
  declares in its metadata, and both the stack view and the architecture
  diagram route their fallback through it. A plugin is in no label
  registry, so the stack view showed a blank description and the diagram
  showed the raw health id.
- **Plugin dependencies can name a service variant.** A plugin declaring
  `required_services=["auth[org]"]` now gets auth at org level: installed
  fresh at that level, upgraded when the project has a lower level, left
  alone when it already satisfies the request. The spec's options say
  where a variant lives in the answers (`answer_key`) and whether its
  choices are ordered levels; `add-service auth[org]` on basic auth uses
  the same rule, and the level-specific migrations are generated on both
  paths. Unordered mismatches are refused, not swapped (docs, Plugins).
- **Plugin packages are named `aegis-stack-<name>`.** `aegis plugins create`
  now scaffolds `aegis-stack-<name>` with the `aegis_stack_<name>` import
  package, replacing `aegis-plugin-<name>`. `aegis-stack-` is the one
  prefix this project owns on PyPI (rationale: docs, Plugins, Naming). The
  install identifier is unchanged: `aegis add <name>`.
- **Scaffolded plugins carry directory discovery metadata.** `pyproject.toml`
  gains `keywords = ["aegis-stack", "aegis-stack-plugin"]` and an
  `Aegis Plugin` project URL, the README explains how a published plugin
  gets listed on aegis-stack.io, and the generated test pins the
  `aegis.plugins` entry point value. A new Plugins page under Reference
  documents create, discovery, publish and naming.
- **Experimental is a field on the spec.** `PluginSpec.experimental` replaces
  the "Experimental:" prose that prefixed finance's registry strings.
  `aegis services` and the init wizard badge experimental services in the
  warning colour, and `aegis add-service` prints one warning line for them
  without prompting. Finance is the first to carry the flag.
- **`hx_replace()` template global and no htmx attribute settling**: one
  helper emits the "re-request and replace this element" attribute set
  (`hx-get`/`hx-target`/`hx-select`/`hx-swap="outerHTML"`/`hx-push-url`)
  for filter forms, pagers, and list links, so a self-selecting request
  can no longer nest a copy of its target. `attributesToSettle` is empty
  because settling copied the old `style` back onto swapped elements and
  undid Alpine's `x-show`.
- **Row actions and dialogs in the macro kit**: `data_table` takes
  `row_id` and a `{% call(row) %}` actions block, renders `status` cells
  (`badge`) and signed or toned money, and exposes `table_row` for the
  single-row answer to an action; `dropdown` + `menu_item`, `confirm`,
  `badge`, and `oob` macros; native `select`, `date_input`, `checkbox`,
  `search_input`, `field`, `text_input`, `money_input`, `textarea` form
  controls. `rendering.trigger()`, `close_dialog()` (sent after settle so
  the swap cannot re-open an empty dialog) and `navigate()` (HX-Location).
  `navigate()` also closes the dialog on the plain trigger, since htmx
  follows HX-Location rather than settling the response.
  The dashboard shape as macros: `page_header`, `figures`, `stats_strip`,
  `ranked_rows`, underline `tab_bar`/`tab_item`, `chip`, `range_chips` over
  one window vocabulary (`web_frontend/ranges.py`), and `action`. The one
  modal has one definition: `hx_dialog()`/`hx_dialog_post()` globals and
  `dialog()`/`dialog_done()` on the server. `card` and `chart_panel` take
  no title where the page already names them.
  `stat_tile` takes a caption and attributes (a clickable cell), `progress`
  macro, `cents_to_input` as a template filter. Chart marker series
  (`{"points": true}`). Test kit gains `triggers()`,
  `oob()`, `table_rows()`, `card()`, `stat()`, `chart_data()`.
- **Finance**: `goal_response()` and `envelope_response()` are public in
  the goals and envelopes API so a single-card re-render shares them;
  `hydrate_streams()` / `visible_streams()` /
  `candidate_items()` in the recurring API, shared by the list endpoint and
  any single-row re-render; `FREQUENCY_LABELS`, `BILL_FREQUENCY_OPTIONS`
  and `frequency_label()` in the service constants (the Flet frontend
  imports them); the one-clock ratchet now covers the finance API and the
  web frontend, with the remaining local-clock reads fixed.
- **htmx macro kit split by concern**: `components/macros/{form,layout,
  table,feedback}.html` replace the single `macros.html`, and the kit gains
  `data_table` (the one table), `card`, `stat_tile`, `dialog` (native,
  mounted once by the base layout, opened by any swap into `#dialog-body`)
  and `chart_panel` with a lazy-loading, token-colored Chart.js island.
- **htmx web frontend: themes are config.** Colors are `--aegis-*` tokens
  defined per `[data-theme]` in `input.css`; `tailwind.config.js` maps the
  `aegis-*` class names onto them, so a theme is a block of variables and
  a rebrand is a value edit. Two ship (`aegis`, `aegis-light`); `theme.js`
  applies the stored choice before first paint and the `theme_toggle()`
  macro switches it. Templates use tokens only (no `text-white`, no hex),
  and a test keeps it that way.
- **htmx web frontend: one route, two render paths.** `rendering.render()`
  serves a full page (`layouts/page.html`) or a bare fragment
  (`layouts/fragment.html`) from the same handler based on `HX-Request`,
  with `Vary: HX-Request` and a `status_code` passthrough for validation
  re-renders. The htmx config gains `responseHandling` so a 422 swaps and
  other 4xx/5xx raise `htmx:responseError`; the SSE extension loads after
  core. `main.py` is now wiring only: `assets.py` (fingerprinted URLs,
  cache policy), `filters.py` (`money`, `short_date`, `pct`), and
  `rendering.py` own the rest. The unused `strftime` filter is gone.
- **htmx feedback is an `HX-Trigger` toast.** `with_toast(response, text,
  tone)` plus a live region mounted by the base layout replace the
  sessionStorage-and-reload snackbar. `app.js` no longer re-executes
  swapped `<script>` tags; the auth pages' components moved into
  `auth.js` as `Alpine.data(...)` registrations, so no page carries an
  inline script. `components/macros/feedback.html` adds `empty_state` and
  `error_banner`.
- **htmx projects ship a web test kit** under `tests/web/`: an `hx` client
  fixture, `add_template`, and DOM helpers (`select`, `one`, `none`,
  `text`) backed by lxml + cssselect in the dev extra, with the kit's own
  tests.

### Fixed
- **Tailwind dev watcher misses new templates**: on a Docker bind mount
  (Docker Desktop on macOS) the watcher never saw files created after it
  started, so a class used only in a new template never compiled. The dev
  compose runs it with `--poll`.

- **A plugin's settings mixin no longer fails `ruff check`.** The
  injected import landed after a module constant in `app/core/config.py`,
  so any generated project that installed a plugin declaring
  `settings_mixins` reported E402.
- **`aegis add <plugin>` restores the services card.** The shared
  `cards/__init__.py` imports `ServicesCard` once any plugin is present,
  but only the component install path ensured that module exists, so
  adding a plugin to a project with no services left a dangling import
  and the frontend died on boot with `ModuleNotFoundError`.
- **Generated projects pin `ty`** (like ruff already was). A pre-release
  type checker shipping new diagnostics weekly meant a fresh `make check`
  could fail on a day with no template change; a bump is now a reviewed
  commit that fixes new diagnostics alongside it.
- **Finance service reads one calendar clock** (`utils.current_date`,
  UTC). Rules, budgets, streams and the analyst defaulted to the host's
  local date while models, imports and the demo seed were on UTC; each
  evening in the Americas they differed by a day and the demo-dataset
  insight test failed. A generated ratchet test keeps `date.today()` out.
- **Finance models render the FK schema prefix per engine**, so SQLite
  stacks no longer trip ty's redundant-condition diagnostic.
- **Webserver dev reload no longer watches the host venv.** uvicorn's
  reload watched the whole working directory, which in the dev container
  is the bind mount with the host's `.venv` in it; a `uv sync` on the
  host restarted the server in a storm. `reload_dirs` is now the app
  package, matching the scheduler's and worker's watchers.
- **htmx dev stack no longer breaks host tooling.** The tailwind container
  installs `node_modules` into a named volume instead of the bind mount, so
  a macOS or Windows host never inherits Linux binaries that make
  `make lint-frontend` fail.
- **Generated `test_app_js_is_loaded` no longer fails once assets are
  built**: it accepts the fingerprinted path as well as the source path.
- **`aegis add <plugin>` creates the plugin's tables.** A third-party
  plugin's `migrations` were never written: `add_plugin` skipped the
  migration tail in-tree services get, and the generator only resolved
  names from the static registry. The plugin's revisions are now rendered
  straight from its spec (`generate_plugin_migrations`), with alembic
  bootstrapped when missing, schema dropped on SQLite, and re-adding the
  plugin never stacking a duplicate revision.

## [0.11.0] - 2026-09-06

### Added

- **Agents and memory modules**: the AI service gains first-class agent
  rows (system prompt, model pin, granted tools, editable from the
  dashboard and the CLI) and memory modules that are fetched into
  context before a turn, so an agent opens a conversation already
  briefed rather than spending its first turns discovering the
  situation. Documented under `docs/services/ai/` (agents, memory
  modules, providers, API, CLI).

- **Code mode**: an agent flagged `code_mode` writes one Python script
  that calls its granted tools as functions, run in a sandbox, instead
  of a chain of tool round-trips. Writes never ride the sandbox: a tool
  registered as a native write stays a visible call in the trail. The
  finance service ships host tools for it (ledger, accounts, bills,
  quotes) and a research-agent guide.

- **An embeddable chat surface**: a reusable `ChatPanel` control
  (streaming transcript, resume-latest, per-surface history, model
  picker) and its first consumer, a Chat tab in the finance modal bound
  to a seeded finance assistant. Answers carry a hover-to-copy button.
  The assistant can list its own open and recently decided cards with
  `pending()`, retract a superseded card whole with `withdraw_batch`
  and a reason the user sees, and redraw cards on request instead of
  retyping their rows; a withdrawn card reads "withdrawn", not
  "rejected".

- **Finance write surface**: agents propose ledger mutations through a
  `propose`/`propose_many` queue and nothing runs until the user
  approves. Every proposal is a `finance_pending_change` row rendered
  by one component registry on the in-chat card and the Review >
  Approvals queue; batches share one card with a per-row veto.
  Registered change types cover categorize, assign payee, tag/untag,
  split, and recurring match. Money movement is deliberately not on the
  list.

- **Finance planning surfaces**: budgets with envelopes that auto-credit
  on a schedule, goals stated as accounts (a goal can be sized in months
  of measured expenses rather than a fixed sum, resolved on read),
  net-worth history, spending summary, and a secured-debt link that
  records which property secures a liability so equity and LTV derive
  from it everywhere accounts are read.

- **Finance findings**: deterministic rules (large transaction, fee,
  overspend, price hike, missed payment) raise findings on the Review >
  Attention tab with the house severity dot and a dismiss.

- **Finance documentation**: a page per tab and per domain under
  `docs/services/finance/` (accounts, bills, projected, budget, review,
  investments, imports, chat, API, CLI), with screenshots from a demo
  household redesigned to have something to show: two earners on
  different rhythms, thin cash with the surplus invested, a carried
  card, a quarterly property tax, and a Review tab with work in it.
  `make docs-serve` resolves a free port like every other host publish.

- **Imports ask which account a statement belongs to**: a single-account
  CSV or QIF with no target no longer fails with a bare 400. The preview
  says the account is missing, the client asks, and the review dialog
  names layout and target ("Chase Credit Card layout into Amex") so a
  statement aimed at the wrong account is caught before Import.

- **Storage component**: `include_storage` adds an `S3Storage` backend
  for any S3-compatible bucket (boto3, SigV4, presigned URLs) behind the
  same `ObjectStorage` protocol the filesystem backend implements, with
  SeaweedFS in the dev compose stack, a health check, and a card and
  modal. Documented under `docs/components/storage/`.

- **Documents on the worker, with a jobs surface**: document extraction
  reads each page once (text layer where there is one, the vision model
  where there is not) and keeps the readings; with a worker in the
  stack the run is a queued job on arq, dramatiq, or taskiq alike, and
  without one it is the same in-process task as before. The generic
  jobs surface (a job record, two SSE streams, an in-process runner and
  a Redis-backed store) is documented for the next consumer. Documents
  also gained a lifecycle: supersession chains, a typed-title
  protection gate on delete, and a channel recording how the paper
  arrived. Documented under `docs/services/documents/`.

- **Init blueprints**: `aegis init` can start from a named blueprint
  (the first is `finance`) that selects the components and services a
  purpose needs, with a guided picker and a `blueprints` command to list
  them.

- **Plugins register their own CLI verbs**: a component or service spec
  declares the `aegis` subcommands it contributes, and the generic
  schema engine gates migrations on what the stack actually selected.

- **Document store service**: an optional `documents` service that keeps
  the paper an application accumulates - scans, statements, letters,
  forms - with ingest, tagging, listing, download, and soft delete.
  Documents ride the storage seam, so a row records a content-derived
  key and never a path: the same scan uploaded twice is one document and
  one object, which makes a retried upload or a scanner that runs twice
  free rather than duplicative. What a document MEANS - a case, a
  deadline, a claim it proves - is deliberately absent; that belongs to
  whatever consumes it.

- **Chat attachments outlive the turn that carried them**: images are
  stored on receipt and the message records where they went, so a
  reopened conversation still shows the screenshot it is discussing and
  a replay no longer depends on session memory still holding megabytes.
  Re-attaching the same image costs nothing (content addressing), and a
  storage failure never costs the user their message: the question still
  reaches the model, the picture is simply not kept.

- **Finance rows say whose money they describe**: a `finance_subject`
  table plus a nullable `subject_id` on accounts and recurring streams.
  Households manage money for other people (a parent in care, a child's
  savings, an estate), and with a single owner column those sat beside
  the household's own indistinguishably, so every total quietly mixed
  two people's money and "what were his resources on this date" was not
  a question anyone could ask. Null means the household's own, so every
  existing ledger and query reads exactly as before; accounts can be
  narrowed to one subject, or to the household alone.

- **Durable storage for bytes, addressed by content**: `app/core/storage.py`
  introduces the seam every future backend implements - put, get, exists,
  delete - with a filesystem backend and a named docker volume behind it.
  Keys are derived from the payload's SHA-256 rather than from a filename
  or a path (`sha256/ab/cd/<digest>`), so storing the same bytes twice is
  one object and adopting object storage later is a byte copy: the same
  key resolves identically on a disk and in a bucket, with no database
  change and no key rewriting. Callers keep the key and the backend name,
  never a path.

- **Payee assignment through the approval queue**: a
  `transaction.assign_payee` change type completes the curation write
  surface. The payload names the payee rather than an id, because the
  payee may not exist yet; approval find-or-creates it by normalized
  name, so two spellings cannot mint two rows. Batch-capable through
  `propose_many`, with the usual before/after card copy.

- **A house control for bare text inputs**: `StyledTextField` wears
  the shared input recipe as a control rather than each surface
  splicing kwargs into a raw field. The chat composer and the model
  picker's search both use it.

- **Durable readings from image turns**: attachment bytes ride one turn
  by design, but the extraction no longer dies with them. A generic
  `record_reading` chat tool (schema-forced, Pydantic-validated - the
  same door-guarding pattern as the finance queue) lets an agent record
  every line item it reads out of a receipt/order/document image; the
  turn stages it, finalize merges it into the conversation's stored
  metadata (bounded), and every later turn re-injects the recorded
  readings as context - "list the items again" works long after the
  image is gone. The finance assistant is granted the tool and
  instructed to record before answering. Reading items carry the
  source's own grouping (a shipment, a sub-receipt) so structure never
  flattens away, the assistant is forbidden from prorating category
  totals across charges, and the replayed-history budget now
  scales with the ACTIVE model's context window (5% of context in
  chars, floored at 6k for small local models, capped at 60k so a
  million-token model doesn't re-bill the whole transcript every turn;
  agent model pins respected) instead of a fixed small-model constant -
  so an agent stops "forgetting" allocations it computed minutes
  earlier.

- **Readable approval cards**: a proposal's dates read like "Aug 27,
  2026" instead of "2026-08-27" throughout the propose/approve queue
  (card, batch, and CLI-style subjects share the one formatter). Batch
  cards no longer flatten a multi-line proposal into one dot-joined
  string - each split's category and amount gets its own line, matching
  the single-card layout. Every card's plain (non-arrow) detail value
  now pops in accent teal - the same treatment an arrow's target already
  got - so the eye lands on what the proposal actually changes; a
  rejected or vetoed row never highlights. The approvals queue moved to
  its own Review > Approvals sub-tab (cards flow as a wrapping grid,
  with an empty state like every other queue); Overview now carries
  only a one-line "N pending changes awaiting your approval" banner
  that jumps straight to it - proposals are never invisible, and never
  bury the summary page.

- **Finance split transactions**: one purchase can now be carved into
  category lines. The parent row is never modified - lines live in the
  existing `finance_transaction_split` table, parts are stated as positive
  magnitudes and the unclaimed difference auto-fills as a remainder line
  under the parent's own category. Category reporting (budget actuals,
  budget summary, categories tab, spending totals, register category
  filter) swaps a split parent for its lines, while payee, cashflow and
  account math stay on the parent so nothing double-counts. Ships with
  split/unsplit API endpoints, a register split editor with a live
  remainder line, and a `transaction.split` change type on the agent
  propose/approve queue.

- **Chat image attachments**: the embeddable chat panel can attach
  images (screenshots, receipts) to a turn. Fully generic across the AI
  system: attachments ride the chat request body, the service hands them
  to the model as multimodal content (any vision-capable model on any
  provider), and history keeps a text marker of what was attached. The
  finance assistant uses this to read itemized order screenshots and
  propose a transaction split, with the approval card listing every line
  (item memo, category, amount, remainder) before anything is written.

- **Paste images anywhere on the dashboard**: Flet has no
  clipboard-image API, so a capture script spliced into the dashboard
  page posts pasted images to a new generic `/api/v1/pastebox` endpoint
  (bounded, drain-once, framework-level); consumer surfaces poll-drain
  it - chat pulls a paste straight into its attachment chips, so
  Ctrl/Cmd+V behaves exactly like the attach button. Staged chips show
  a clickable thumbnail of the actual image (full-size preview dialog),
  not just a filename. A "Receiving
  image..." busy indicator bridges the upload gap: the capture script
  announces the paste before uploading, and both the paste and picker
  paths show the same indicator until the chip lands.

- **Replay a chat message**: every user bubble (live or reloaded from
  history) carries a replay control that re-sends the same text as a
  fresh turn, riding whatever attachments are staged at that moment.
  Stored attachment markers are stripped on replay (image bytes ride
  one turn only), and a failed turn now restages its attachments
  instead of losing them - the recover-from-a-model-error path is one
  click. Sent images stay replayable from session memory (bounded to
  the last 8 image-carrying turns; never persisted), so a replay
  re-sends the original screenshots without re-pasting.

- **Agent proposal hygiene**: `transaction.split` payloads are validated
  at propose time (positive magnitudes, at least one part), so a card
  that can never execute is refused at the door and the error loops back
  to the agent. A new `withdraw` write tool lets an agent retract its
  own still-pending proposals - resolved as rejected with a "withdrawn"
  note so the audit trail keeps the mistake - instead of leaving bad
  cards for the user to reject by hand. Cards whose stored payload no
  longer passes a since-tightened rule stay resolvable: they render as
  their raw payload and can still be rejected or withdrawn (validation
  guards the door, never the cleanup). Card display rows are typed
  (`ChangeDisplayRow`) end to end through the registry, executors, and
  queue - plain dicts exist only in the frozen audit JSON and at the
  agent tool-result boundary.

### Changed

- **Add, remove, and update share one engine**: the hand-kept lists of
  shared files to regenerate are gone. A render-diff engine renders the
  template tree at the old and the new answers and three-way merges
  each shared file, with policy stated as a template-header annotation
  (user-owned, warn-if-diverged, no-backup) instead of a central table.
  Component-owned files stay declared on their own spec's `FileManifest`.

- **The AI service follows the service structure standard**: a facade
  package plus `domains/` (llm, chat, voice) in place of one
  flat directory of thirty-five modules and a 1,900-line service file.

- **The worker has one copy of each shape**: queue discovery, task
  metadata, and lifecycle hooks live once and each backend registry is
  the two answers that differ; worker health is a selector plus one
  module per backend, and a dramatiq stack that failed lint and typecheck
  unseen is clean again.

- **Forward-looking finance surfaces ask one schedule**: the projection,
  the month strip, and the budget outlook consumed their own loops and
  disagreed. `recurring/schedule.py` answers when a stream moves money,
  including overdue occurrences carried onto today; one account-scope
  rule and one read of a period's budget lines serve every surface.

- **Model vendors and labs are one thing now**: the catalog kept
  "who serves a model" and "who made it" in separate tables, which
  duplicated every organization that does both and could not say the
  two OpenAIs were the same one. A single `llm_org` table holds every
  organization, and `llm_org_role` records which hats each wears -
  maker, server, or both. A model row now carries two org references,
  `served_by_org_id` and `made_by_org_id`, and prices and deployments
  key on the org. Who made a model is resolved from the public model
  registry at sync time (following a derivative upload back to the
  weights it came from) rather than guessed from the model id, so a
  lab shipping under a new product name is picked up automatically
  and a model nobody published stays honestly unmarked.

- Generated projects default to Python 3.14. The RAG option no longer pins
  projects below 3.14 (onnxruntime now ships 3.14 wheels), so the interactive
  RAG compatibility warning is gone. Any supported version (3.11 to 3.14) can
  still be selected with `--python-version`.

### Fixed

- **`aegis update` left stale modules behind when the template moved
  them**: the removal pass compared each dropped file byte-for-byte with
  the old render, but init's post-gen step ruff-formats every file, so
  any module the formatter had touched read as "customized" and was kept.
  A 0.10.1 project updated to this release kept importable copies of the
  finance and AI packages at their old paths. Removal now looks through
  formatting the same way the sync loop does; a real edit is still kept
  and reported.
  The sync loop also compared against the unpruned template render, so
  an update from a local template checkout re-created storage, documents,
  and blog files in a project that selected none of them; both renders
  are now pruned the way init prunes before anything is compared.
- **Re-importing a statement counted every row as an edit**: an empty
  memo cell was treated as a change against a missing memo, and the demo
  seed left `original_description` empty, which no bank import does.
  Empty and missing are the same absence now, and the seed writes the
  description. Also: the import read the uploaded file before the
  server finished writing it and reported "file did not arrive"; it
  waits for the file to settle. `seed-demo --clear` removes proposals
  aimed at the transactions it deletes instead of leaving orphans.

- **Projection and budget double-counted card spend**: card-account
  streams were charged against cash and the card payment charged again;
  budget envelopes did the same. Card streams are out of the cash walk
  and a card payment suppresses the envelopes for what was spent on it,
  scoped to the cards the payment actually settles.

- **A fresh finance-plus-AI stack had several dead ends**: the reference
  seed rolled back on a fresh database, `llm status` raised on an
  ambiguous join, a fresh Ollama install showed an empty model picker
  (local tags are registered at startup and an empty catalog is never
  cached), the Review tab raised on mount from an inherited abstract
  loader, and three ranked lists clipped names to a few characters.

- **Chat writes locked SQLite**: many sequential tool calls each
  committing on their own connection raced the chat run's connection;
  SQLite now waits for a busy writer instead of failing at once, and a
  whole card withdraws in one transaction.

- **Adding a service to an existing project converges on fresh-init
  output**: a parity test diffs every file the documents service owns
  between a fresh stack and an add, and found a module no manifest
  claimed and a test shipped to stacks that could not import it. The
  `add-service ai` tests named tables and files a merged refactor had
  renamed.

- **The model picker was slow for three separate reasons**: the
  catalog ran one database query per vendor sequentially, each opening
  its own session, with the result limit applied per vendor so a
  request for 200 models fetched far more; the client awaited its
  three API calls one after another before the dialog could open; and
  every model row was built as controls up front, including inside
  collapsed groups, then rebuilt from scratch on every filter change.
  The catalog is now one query with the per-vendor fairness cap
  applied after it, the client fetches concurrently and caches for the
  session, and group rows are built on first expand.

- **Models nobody could call appeared in the picker**: the cloud
  catalog lists local-runner entries under an `ollama/` prefix, which
  is a runner namespace rather than a callable vendor. Those rows were
  filed under the local runner's own vendor and passed the "models
  this install can call" gate, so uninstallable models (and cloud
  variants needing a key the install has no concept of) were offered.
  The local runner's catalog is now owned by the local sync alone.

- **The demo dataset confirmed shopping habits as bills**: the seed
  confirmed every stream the detector found, which promoted
  discretionary rhythms (a few jittered orders a month) into
  commitments. A bill that can be missed eventually is: the household
  read as delinquent on a shopping habit the moment one gap outran the
  grace window. Only fixed-amount streams and income are confirmed now.

- **Clearing demo data left insights pointing at deleted rows**: the
  teardown released transaction back-references but not the insights
  raised about those accounts, transactions, and streams, so the stream
  foreign key refused the delete.

- **A seeding process registered no reading tool**: the fixture loader
  force-imports the modules whose tools must exist before grants are
  written, and the durable-readings module was never added, so
  `record_reading` silently got no row in any process that seeds
  without building a chat agent.

- **Overdue occurrences vanished from the balance forecast**: the
  projection fast-forwarded every stream past occurrences dated before
  today, so a day-late paycheck read as "you are $5,000 poorer for the
  next two weeks" - the walk started from a balance the check never
  reached and charged it nowhere. A stream's latest missed occurrence
  now carries to today's line (money still in flight, both directions);
  older misses stay with the insight rules' missed-payment chase, and
  one-time bills are unchanged.

- **The match picker offered nothing for income**: a candidate already
  carrying a merchant was treated as "identified as someone else", and
  paycheck deposits always arrive pre-labelled with the payroll
  processor's merchant - which never equals the human-named stream.
  Category agreement now outranks the merchant mismatch, so a deposit
  sharing the stream's own category stays offered; bills keep their
  noise protection.

- Generated projects on the AI memory backend now pass lint, typecheck and
  tests: `memory_user` and the active-model selector no longer leak into the
  memory backend, and DB-only endpoint tests are gated out.

- RAG chunking: an overlap at or above the chunk size no longer loops
  forever (default overlap is a fifth of the chunk size, larger values are
  rejected), documents that fit in one chunk are kept whole, a min chunk
  size at or above the chunk size no longer filters everything, and
  `estimate_chunks` no longer overcounts by one. The RAG service tests use
  `RAGServiceConfig` instead of a stale settings mock.

### Removed

- **The Transfers review queue**: the suggested-transfer lane
  (detection's suggest threshold, the confirm/reject endpoints and
  service methods, the Review > Transfers sub-tab, and the transfer
  response schemas) is gone end to end. Transfer detection now pairs
  ONLY high-confidence matches, automatically; a fuzzy near-miss simply
  stays visible as ordinary spend/income instead of queueing for a
  review nobody performed. Auto-pairing, category-classified flagging,
  and adjustment-pair handling are unchanged.

## [0.10.1] - 2026-07-20

### Added

- **Neon-aware deploy**: `aegis deploy` now reads the project's Postgres
  provider. For Neon projects it skips the local `pg_dump`/`psql` backup and
  rollback-restore steps and states that database backup and recovery are
  managed by Neon (branches, point-in-time restore) instead of silently
  no-opping. Localized in all nine CLI languages.
- **Orphan-proof organizations** (auth at the org level): deleting a user now
  soft-deletes any organization they solely own (a hard delete purges it,
  including its remaining invites and memberships), and a global admin can
  delete any organization. Together these guarantee an org can never be
  stranded with an unreachable owner. Cascaded deletions emit their own audit
  events alongside the user deletion.
- **Canonical brand palette**: generated apps single-source their brand
  accents in a new `BrandPalette` (teal, dark teal, amber, red). The Flet
  theme and the Pulse-style colors derive from it, fixing a drifted amber,
  and a parity test keeps the aegis CLI palette locked to the same values.
- **Finance service**: Plaid webhook tunnel auto-forwarding at startup,
  expanded connection sync, and richer account and liability API responses.

### Fixed

- **`aegis update` never silently overwrites**: files with no merge base
  (for example a service added after generation, or a failed old-template
  render) are now preserved and reported as conflicts with the template
  version written alongside as a `.rej` file, instead of being replaced with
  the template render. Files newly added by a template version are reliably
  created even when Copier fails to materialize them, so an update can no
  longer merge a new module's imports without shipping the module.
- **`aegis add`/`remove` converge on fresh-init output**: the Dockerfile
  regenerates while pristine (the htmx `css-build` stage now tracks
  add/remove htmx in both directions); stack-conditional wiring files
  (auth gates on the metrics, task-history, and load-test endpoints, CLI
  subcommand registration, scheduler job registration) regenerate instead of
  staying stale; option-gated files (auth org files, htmx auth pages, the AI
  RAG tab) are copied only when the project's configuration enables them;
  and the model-and-migration skill plus the LLM catalog API are installed
  when the first service that needs them arrives.
- **Regeneration fidelity**: ruff normalization during add/remove/update now
  runs under each file's real path so the generated project's
  per-file-ignores stay in force (`deps.py` re-export imports are no longer
  stripped), and regenerated files keep their trailing newline.
- **Generated projects lint clean**: the stack matrix now fails on any ruff
  violation in generated output (previously only a ruff crash failed it),
  and the latent violations this exposed were fixed (a duplicate blog modal
  method, an uppercase local variable in the insights collector, an unused
  variable in the finance tests).
- **AI service retrofit**: `aegis add-service ai` now ships the LLM catalog
  API, omits the RAG tab unless RAG is enabled, and a dashboard card click
  with no registered modal logs a warning naming the missing wiring instead
  of doing nothing.

## [0.10.0] - 2026-07-16

### Added

- **htmx web frontend** (`include_htmx`): an additive server-rendered web
  frontend component alongside the Flet Overseer, with a Tailwind build
  pipeline, landing page, and Docker wiring. Selection-gated like every
  component; existing stacks are untouched unless opted in.
- **SnapTrade brokerage integration for the finance service**
  (`finance_snaptrade`): a second aggregator alongside Plaid, proving the
  provider abstraction, so a SnapTrade-connected brokerage lands in the same
  tables and UI with zero schema changes. Connect portal flow, authorization
  adoption, and polling sync for accounts, positions, and activities within
  SnapTrade's polling budget. Supports both commercial keys (per-user
  registration) and personal `PERS-` keys (the key is the user; no
  registration). Securities reported by multiple aggregators merge to one
  catalog row via FIGI/CUSIP/ISIN.
- **Plaid live connectivity for the finance service** (`finance_plaid`):
  hosted-link connect flow, token exchange with AES-GCM-encrypted storage,
  account ingestion, cursor-based transactions sync, webhook handling, and a
  failure-isolated nightly sync job on the scheduler.
- **Finance categorization and insights**: internal transfer detection and
  pairing (a card payment no longer double-counts as spend),
  recurring-stream detection, and "wasting money" insights, recomputed
  post-sync and nightly; plus investment trades in the register and account
  detail.
- **Finance provider CLI commands**: `finance sync` refreshes every provider
  connection; `finance snaptrade connect` / `complete` drive the brokerage
  connect flow end to end from the terminal.
- **AI chat kit** (`app/services/ai/chat_kit`): a reusable conversation
  toolkit for generated projects (agent wrapper, token budgeting, context
  assembly, persistent history), with a TaskIQ broker for background AI
  work.
- **Agent skills**: generated projects now ship a selection-aware
  `CLAUDE.md` and `.claude/skills/` workflow skills gated by what the stack
  includes (add an endpoint, add a model and migration, add a scheduled job,
  protect an endpoint, change the stack). Skills ride
  `aegis add`/`remove`/`update`, so pre-skills projects gain them on update.
  The framework repo itself carries contributor workflow skills
  (add-service, add-component, i18n, release, template-dev) with a slimmed
  CLAUDE.md.
- **Windows-friendly dev commands**: generated projects now ship a
  `[tool.poe.tasks]` table (via `poethepoet`) covering the `Makefile`
  workflow, so `uv run poe <target>` (e.g. `uv run poe serve`, `uv run poe
  check`) can be used on Windows, where `make` isn't a native binary (after
  a one-time `uv sync --all-extras`). `make` itself is unchanged for existing
  users. The bash-only `resolve-ports.sh` / `find-free-port.sh`
  port-resolution scripts are replaced by a single Python implementation
  (`scripts/resolve_ports.py`, `scripts/dev_tasks.py`) shared by both
  interfaces.

### Changed

- **Connections tab redesign**: one card anatomy for every connection
  (collapsible, dot-style status indicators matching the rest of the
  Overseer, destructive actions behind a kebab menu), a fluid two-column
  grid, a Connect menu on the Accounts sidebar and Connections tab, and in
  sandbox mode a Plaid card with click-to-copy test credentials. The All
  Accounts register now folds investment activity in with transactions.
- **Disconnecting a provider connection is now instant**: local teardown
  happens in the request; the provider-side revoke runs after the response
  as a background task (it was always best-effort).
- **Larger default Overseer cards**: component tiles get room to render
  their metric grids cleanly at first paint. Thanks @GrCOTE7.

### Fixed

- **Second browser tab no longer renders blank**: the Overseer's route
  reentrancy guard was process-wide, so two sessions routing at the same
  instant (a second tab, a reconnect) blocked each other and the loser
  never built its view. The guard is now session-scoped.
- **Overseer modals no longer close on stray clicks**: detail popups are
  explicit-close only (backdrop click-through is opt-in), and every modal's
  Close is a themed button.
- **Finance provider syncs can no longer erase catalog data**: partial
  payloads (e.g. an activities row without pricing) update only the fields
  they carry, and the destructive SnapTrade delete-and-re-register recovery
  is gated on the specific "user already exists" error code instead of any
  failure. An undecryptable stored credential no longer blocks disconnect.

## [0.9.1] - 2026-07-12

### Added

- **Finance service (experimental)** (`aegis init --services finance`,
  `aegis add-service finance`): a personal-finance aggregator service, marked
  experimental in this release (schema, APIs, and CLI surface may change
  between releases). Ships a 33-table schema
  covering currencies and FX rates, institutions and connections (inline
  AES-GCM-encrypted credentials), accounts, liabilities, valuations, balance
  and net-worth snapshots, and a transaction ledger with splits, transfer
  pairing, and two-lane provider/import dedup. Ships file import for CSV
  (Chase and Quicken profiles), OFX/QFX, and QIF, a net-worth service, API
  endpoints, seeded demo data, and a full test suite. Optional flags gate
  Plaid (`finance_plaid`) and SnapTrade (`finance_snaptrade`) integration
  scaffolding. Requires database and scheduler; recommends worker.
- **Neon setup guide**: dedicated `components/database/neon.md` page in the
  tool docs, plus expanded database component docs.

### Fixed

- **`aegis update` no longer invents merge conflicts on pristine projects**:
  generated projects are ruff-formatted at init while template renders are
  raw Jinja output, so the byte-level 3-way merge misread formatting as user
  edits and conflicted wherever real template changes landed nearby. Python
  files are now compared and merged through ruff normalization, matching
  what the add/remove path already did, and the fallback path warns instead
  of degrading silently.
- **ruff is now a runtime dependency**: installs without dev extras (uvx,
  pip) previously had no ruff binary, so every Python merge silently fell
  back to the raw byte-level path. A test now guards the dependency.
- **`find-free-port.sh` false-busy on macOS**: Darwin allocates ephemeral
  source ports sequentially, so probing a port near a recent bind made
  connect() pick source == destination and fail with EINVAL, which read as
  busy for every candidate. The probe retries on EINVAL, keeping `make
  serve` port autodiscovery reliable in and near the ephemeral range.

## [0.9.0] - 2026-07-06

### Added

- **Neon Postgres provider**: new `postgres_provider` template question
  (`container` or `neon`). Local development keeps the Postgres container;
  production points at Neon, with pooler-safe connection arguments detected
  from the URL. No new dependencies. Guided and interactive init prompt for
  the provider on Postgres stacks.

### Fixed

- **`aegis update` backfills new template questions**: questions added by a
  newer template version (such as `postgres_provider`) are reconciled into
  the project's preserved answers file during update instead of being lost.
- **Stripe webhook forwarder no longer stalls on chatty output**: the
  dev-mode stripe-cli forwarder drains stdout in the background so a full
  pipe cannot block secret capture, with timeout handling around reads.

### Changed

- **Dependency pins hardened**: `typer` pinned to 0.26.8 (newer releases
  fail at class-body evaluation on Python 3.11/3.12); `copier` held below
  9.15 (9.15 relocates the answers file out of the generated project, which
  breaks `aegis update`), with a dependabot ignore rule so the ceiling is
  not silently widened.

## [0.8.1] - 2026-06-28

### Added

- **Traffic monitor ("who's hammering you")**: Overseer's Backend modal gains a
  **Traffic** tab showing top source IPs by request volume over a rolling
  window, flagging any single source that dominates traffic (read-time
  dominance check). A `TrafficMiddleware` tallies requests per client IP
  (proxy-aware via `get_client_ip`), backed by Redis when the component is
  present (shared across the webserver/scheduler/worker processes, survives a
  restart for the bucket TTL) and an in-memory store otherwise (per-process,
  resets on restart) — the same Redis-or-dict fallback `CacheService` uses, so
  the live panel works with or without Redis. Recording is fire-and-forget so
  it never adds latency to the request path. Admin-gated `GET
  /api/v1/traffic/sources` (open on auth-less stacks, matching `/health/`).
  Tunable via `TRAFFIC_MONITOR_ENABLED`, `TRAFFIC_WINDOW_HOURS`,
  `TRAFFIC_DOMINANCE_SHARE`, `TRAFFIC_DOMINANCE_FLOOR`.

### Changed

- **Rolling deploy no longer depends on `docker-rollout`**: `aegis deploy
  --rolling` now rolls the webserver in-process, starting a second replica
  and polling its container HEALTHCHECK status (`healthy`/`unhealthy`/
  `starting`) instead of shelling out to the `docker-rollout` plugin. The
  container's own HEALTHCHECK budget (`start_period + retries x interval`)
  is the single source of truth, so a slow-but-healthy boot is never rolled
  back by a wall clock, and no extra tooling needs to be installed on the
  deploy host. `--rollout-timeout` is now only a long runaway-guard ceiling.

### Fixed

- **`aegis update` records the correct template commit**: the commit stamped
  into the answers file after an update could be wrong, which skewed the
  starting point of the next update; it is now derived and verified
  explicitly.

## [0.8.0] - 2026-06-15

### Added

- **Guided `aegis init`**: a full-screen, interactive setup is now the default
  for `aegis init`, walking through components and services with a live review
  screen before generating. `--quick` keeps the classic one-line prompts, and
  tiny terminals fall back to quick mode automatically. `--no-interactive` is
  unchanged.
- **`tasks statistics` CLI command**: report overall scheduler statistics
  (total, active, and paused tasks) straight from the project CLI, mirroring the
  data behind the admin-gated `/scheduler/statistics` endpoint.
- **Authenticated load testing**: `api-load-test run` now authenticates by
  default so auth-gated routes work without manual login. `--as-admin` mints a
  bearer token for an `ADMIN_USER_EMAILS` address, `--as-user` for a regular
  account, and `--anon` opts out.
- **`HF_TOKEN` setting**: authenticates the RAG embedding-model download from the
  Hugging Face Hub, silencing the unauthenticated-request warning and raising
  rate limits. Optional; public models still download without it.

### Changed

- **CLI brand pass**: warnings are now amber (`#F5A623`, matching the frontend)
  instead of violet; status icons are monochrome text glyphs (`✓ ⚠ ✗ ℹ`) colored
  by state instead of emoji, so they align to the terminal grid and render
  consistently everywhere; the load-test report is themed (teal progress bar,
  dim labels).
- **Quiet RAG model load**: the embedding model now loads without progress bars
  or log noise in CLI output.

### Fixed

- **gpt-5 family and o-series models in AI chat**: these reject any non-default
  `temperature` and returned a 400; temperature is now omitted for them so the
  streaming chat works.
- **`llm` CLI commands now run**: `list`, `current`, `use`, and `info` were
  declared `async def`, which Typer never awaits, so they exited without doing
  anything; they now execute correctly.
- **Deprecation warning** in the AI chat streaming path (`result.usage()` is a
  property in pydantic-ai 1.x, no longer a method).

### Documentation

- **Installation guide clarity**: explain what `uvx` is and that it ships with
  uv, distinguish `uvx` (ephemeral run) from `uv tool install` (persistent
  install), and correct the uvx version note (latest on first run, cached
  thereafter; `uvx aegis-stack@latest` to refresh). The CLI language section now
  lists all 9 supported locales (`en`, `de`, `es`, `fr`, `ja`, `ko`, `ru`, `zh`,
  `zh_Hant`) in a table instead of only Simplified Chinese.

## [0.7.0] - 2026-06-08

### Added

- **Rolling deploys**: zero-downtime, code-only `aegis deploy --rolling`. The
  webserver rolls over while still serving traffic and the worker queue is
  paused so in-flight jobs drain cleanly before workers restart.
- **Free-port auto-discovery for `make serve`**: picks an open host port instead
  of failing with "address already in use" when the default is taken.
- **CI/CD scaffolding in generated projects**: a GitHub Actions deploy workflow
  generated out of the box.
- **Scheduler**: run a scheduled job on demand from the project CLI, plus
  scheduler fixes.
- **Payment service**: Stripe-backed payment capability, with end-to-end tests.
- **Performance middleware** in generated projects.

### Changed

- **`aegis update` is now idempotent**: after a clean update it advances the
  copier baseline (`_commit` / `_template_version`) so a re-run is a no-op and
  future updates don't re-apply changes that are already present.
- `aegis update --to-version` accepts both PEP 440 (`0.7.0`) and tag (`v0.7.0`)
  forms.
- Dependency: typer bumped to 0.26.7.

### Fixed

- Rolling deploy no longer rolls back a slow-but-healthy webserver: the
  docker-rollout wait is sized to the container's own healthcheck budget
  (`-t`), not a fixed 60s wall clock.
- `make serve` port detection no longer reports a busy port as free under load
  (a timed-out probe is treated as in-use, not free).

---

## [0.4.0] - 2025-12-07

### Added

#### TaskIQ Worker Backend
- Alternative worker backend using TaskIQ: `uvx aegis-stack init my-app --components "worker[taskiq]"`
- Full feature parity with arq backend
- TaskIQ-specific pool management, registry, and queue implementations
- Load testing support for TaskIQ workers
- Health monitoring integration for TaskIQ

### Fixed

- Windows compatibility: Removed Jinja2 conditional syntax from template filenames
  - Files with `{% if %}` in names caused OS Error 123 on Windows
  - Affected: `tasks.py` and `scheduler.py` in Cookiecutter templates

### Changed

- Release workflow now creates draft releases with auto-generated notes

---

## [0.3.4] - 2025-12-03

### Changed

- Docker build optimization: only build image for one service instead of all

---

## [0.3.3] - 2025-12-03

### Changed

- Version bump and dependency updates

---

## [0.3.2] - 2025-12-03

### Changed

- Version updates

---

## [0.3.1] - 2025-12-03

### Fixed

- Fixed `make serve` command by refactoring magic string handling

---

  ## [0.3.0] - 2025-12-01

### Major Features

#### Dashboard V2 - Complete UI Overhaul
- Light and dark theme support with system preference detection
- Component modal system - detailed info panels for each component:
  - Scheduler modal: Job stats, task history, next run times, cron expressions
  - Worker modal: Queue depth, job history, worker health, Redis connection
  - Redis modal: Memory usage, connection stats, key counts
  - Database modal: Table stats, connection pool info, query metrics
  - Backend modal: Route inspection, middleware detection, request stats
  - AI modal: Provider status, model info, conversation history
  - Auth modal: User count, session stats, JWT configuration
  - Frontend modal: Component tree, render stats, routing info
- Modern card-based architecture with improved visual hierarchy
- Enhanced health check visualization

#### New CLI Features
- `aegis update` rollback support - automatically restore on failed updates
- `--template-path` flag - use local template directories for development
- `--verbose` flag - control output verbosity across all commands
- Improved error messages with actionable suggestions for generation failures

#### Comms Service (New Service Layer)
- Communication service foundation for inter-component messaging
- Event-driven architecture support
- Service discovery patterns

### Added

- Copier integration testing for template validation
- CI/CD parallelization for faster builds
- Commit badges in generated project READMEs
- Scheduler environment variable configuration
- Enhanced Overseer documentation

### Fixed

- `aegis update` now correctly targets HEAD instead of latest tag
- Template path handling with `git+file://` URL format for Copier
- Dashboard rendering edge cases with component state

---

## [0.2.1] - 2025-11-10

### Fixed

- Minor bug fixes and stability improvements
- Added verbosity flag foundation

---

## [0.2.0] - 2025-11-05

### Major Features

  #### Dynamic Component Management
  - **NEW**: `aegis add` command - Add components to existing projects post-generation
  - **NEW**: `aegis remove` command - Remove components from existing projects
  - **NEW**: `aegis update` command - Update projects with latest template changes
  - **NEW**: Copier template engine support with version tracking
  - Projects can now evolve after creation (Copier-based projects only)
  - Intelligent dependency resolution (e.g., worker auto-adds Redis, auth auto-adds database)
  - File-level component management without full project regeneration
  - Automatic dependency installation and code formatting after changes

  #### Services Architecture (Business Logic Layer)
  - **NEW**: Authentication Service (`--services auth`)
    - JWT-based authentication with access and refresh tokens
    - User registration, login, and profile management
    - Password hashing with bcrypt
    - Protected API routes with FastAPI dependency injection
    - Database migrations via Alembic
    - User management CLI commands (`create-user`, `list-users`, `delete-user`, etc.)
    - Comprehensive test suite with 52+ authentication tests
    - Automatically includes database component

  - **NEW**: AI Service (`--services ai`)
    - PydanticAI integration for type-safe AI interactions
    - Multi-provider support (OpenAI, Anthropic, Gemini, Groq)
    - Streaming chat responses with markdown rendering
    - Conversation memory and persistence to database
    - Interactive CLI chat interface with rich formatting
    - Health monitoring for AI provider connectivity
    - Environment variable configuration
    - API endpoints for chat operations

  #### Enhanced Scheduler Component
  - **NEW**: SQLite-backed persistence option (`--scheduler-backend sqlite`)
  - Automatic database backup jobs when scheduler + database combined
  - Task monitoring API endpoints
  - Interactive CLI for viewing and managing scheduled tasks
  - Enhanced health checks with task execution tracking
  - Job statistics and history

### Added

  #### CLI Commands
  - `aegis add` - Add components to existing projects
  - `aegis remove` - Remove components from projects
  - `aegis update` - Update projects with latest templates
  - `aegis services` - List available services
  - `aegis components` - Show detailed component information
  - `aegis version` - Display CLI version
  - Template engine selection via `--engine` flag (copier or cookiecutter)
  - Interactive service selection during project creation
  - Component backend selection (e.g., `--scheduler-backend sqlite`)

  #### Developer Experience
  - **uvx support** - Run without installation (`uvx aegis-stack init my-project`)
  - Enhanced dashboard with component and service health cards:
    - Auth service card (user count, health status, database connection)
    - AI service card (provider status, model info, conversation stats)
    - Scheduler card (job stats, task history, next run times)
    - Worker card (queue stats, job history, worker health)
    - FastAPI card (route inspection, middleware detection)
    - Database card (table stats, connection pool info)
    - Redis card (memory usage, connection statistics)
  - Load testing CLI with visual progress indicators
  - FastAPI middleware and route inspection utilities
  - Rich terminal formatting for AI chat (markdown, code blocks, tables)
  - Comprehensive CLI tools for component management

  #### Testing & Quality
  - Migrated from mypy to `ty` for faster type checking
  - Extensive test coverage for auth service (52+ tests)
  - Extensive test coverage for AI service
  - Template parity tests (Cookiecutter vs Copier output validation)
  - Component addition/removal integration tests
  - Auth integration tests (registration, login, JWT flows, protected routes)
  - AI conversation persistence tests
  - Middleware and route inspection tests
  - Extended test matrix for component combinations
  - Clean validation workflow for template testing

  #### Documentation
  - Complete auth service documentation (API reference, CLI commands, integration guide, examples)
  - Complete AI service documentation (provider setup, API reference, CLI commands, integration)
  - Services architecture guide and dashboard integration docs
  - "Evolving Your Stack" guide - post-generation component management philosophy
  - Scheduler persistence and CLI documentation
  - Enhanced installation guide (uvx, uv tool, pip methods)
  - Integration patterns documentation
  - Component-specific CLAUDE.md files for AI development context
  - Release process documentation with PyPI/TestPyPI workflow

  #### Infrastructure
  - GitHub Actions workflow for automated PyPI releases
  - TestPyPI pre-flight testing workflow
  - PyPI Trusted Publishing (OIDC, no API tokens)
  - Template versioning and compatibility tracking
  - Copier template infrastructure with `.copier-answers.yml`
  - Post-generation task system refactored
  - Component file management utilities
  - Service dependency resolver
  - Manual updater for Cookiecutter-based projects

### Changed

  - **Default template engine** is now Copier (Cookiecutter still fully supported via `--engine cookiecutter`)
  - Type checker migrated from mypy to `ty` for improved performance
  - Enhanced dashboard UI with modern card-based architecture
  - Improved component dependency resolution logic
  - Better error messages with actionable suggestions
  - Scheduler component refactored with service layer separation
  - Worker health check registration improved
  - Database health checks enhanced with connection pool monitoring
  - Restructured CLI command organization into separate modules
  - Dashboard rendering optimizations

### Fixed

  - Dashboard rendering bugs with component state management
  - Worker type annotations and kwargs handling
  - arq worker info retrieval issues
  - Scheduler component integration edge cases
  - Database card rendering and refactoring issues
  - Redis component card state updates
  - FastAPI middleware detection for edge cases
  - Template generation with various component combinations
  - Health check caching race conditions

### Security

  - JWT-based authentication with secure token handling
  - Password hashing with bcrypt (cost factor 12)
  - Protected API routes with dependency injection patterns
  - Secure user model implementation
  - API key handling for AI providers
  - Environment variable-based secrets management

### Performance

  - Faster type checking with `ty` replacing mypy
  - Optimized component dependency resolution
  - Improved dashboard rendering performance
  - Enhanced health check caching strategies
  - Reduced template generation time

### Statistics

  - 62 pull requests merged since v0.1.0
  - 456 files changed (72,387 insertions, 4,590 deletions)
  - 8 new CLI commands
  - 2 new services (auth, AI)
  - 13+ new documentation files
  - 100+ new test files
  - 10 weeks of development (Aug 28 - Nov 5, 2025)

### Highlights for Users

  1. **Your stack can now evolve** - Add/remove components after project creation
  2. **Authentication ready** - Production JWT auth with one command (`--services auth`)
  3. **AI-ready** - Multi-provider AI integration built-in (`--services ai`)
  4. **No installation needed** - Run with `uvx aegis-stack init my-project`
  5. **Scheduler persistence** - SQLite-backed job storage for reliability
  6. **Enhanced DX** - Rich CLI tools, better dashboard, comprehensive health monitoring

### Notes

  - Copier is now the default template engine, enabling `aegis add/remove/update` commands
  - Both Copier and Cookiecutter templates are fully supported
  - Auth service automatically includes Alembic for database migrations
  - AI service supports OpenAI, Anthropic, Gemini, and Groq providers
  - Scheduler persistence requires database component
  - Template version compatibility tracked in `.copier-answers.yml` (Copier projects)
  - Worker component still requires explicit Redis component specification

  ## [0.1.0] - 2025-08-27

  ### Added
  - Initial release of Aegis Stack CLI tool
  - Database component with SQLite/SQLModel ORM integration
  - FastAPI backend with health monitoring system
  - Flet frontend for web and desktop applications
  - Worker component with arq/Redis for background tasks
  - Scheduler component with APScheduler
  - Docker containerization support
  - Comprehensive testing infrastructure with pytest
  - Type checking with mypy and pydantic plugin
  - Auto-formatting with ruff
  - Project generation via `aegis init` command
  - Component dependency resolution system
  - Database health checks with detailed metrics
  - Transaction rollback testing fixtures
  - Template validation system

  ### Fixed
  - Database test isolation issues
  - Type checking for Pydantic models with mypy plugin
  - Template linting issues in generated projects

  ### Components
  - Backend (FastAPI) - Always included
  - Frontend (Flet) - Always included
  - Database (SQLite/SQLModel) - Optional
  - Worker (arq/Redis) - Optional
  - Scheduler (APScheduler) - Optional

[0.4.0]: https://github.com/lbedner/aegis-stack/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/lbedner/aegis-stack/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/lbedner/aegis-stack/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/lbedner/aegis-stack/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/lbedner/aegis-stack/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/lbedner/aegis-stack/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/lbedner/aegis-stack/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/lbedner/aegis-stack/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/lbedner/aegis-stack/releases/tag/v0.1.0
