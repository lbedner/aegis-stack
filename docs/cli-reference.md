# CLI Reference

Complete reference for the Aegis Stack command-line interface.

## Global Options

These options work with all commands and must be specified **before** the command name.

**Usage:**
```bash
aegis [GLOBAL OPTIONS] COMMAND [COMMAND OPTIONS]
```

**Available Options:**

- `--verbose, -v` - Enable verbose output (show detailed file operations)
- `--help` - Show help message

**Examples:**
```bash
# Correct: Global flag before command
aegis --verbose init my-project
aegis --verbose add scheduler
aegis -v remove worker

# Incorrect: Global flag after command (will fail)
aegis init my-project --verbose
```

**What --verbose Shows:**
- Detailed file operation logs
- Template rendering details
- Component resolution steps
- Dependency installation progress

---

## Quick Start Commands

### aegis version

Show the Aegis Stack CLI version.

**Usage:**
```bash
aegis version
```

**Example Output:**
```
Aegis Stack CLI v0.2.1
```

### aegis components

List available components with their status and dependencies.

**Usage:**
```bash
aegis components
```

**Example Output:**
```
CORE COMPONENTS
========================================
  backend      - FastAPI backend server (always included)
  frontend     - Flet frontend interface (always included)

INFRASTRUCTURE COMPONENTS
========================================
  worker       - Background task processing (arq, Dramatiq, or TaskIQ)
               Requires: redis
  scheduler    - Scheduled task execution infrastructure
  database     - Database with SQLModel ORM (SQLite or PostgreSQL)
  redis        - Redis cache and message broker
  ingress      - Traefik reverse proxy and load balancer
               Recommends: backend
  observability - Logfire observability, tracing, and metrics

FRONTEND COMPONENTS
========================================
  htmx         - Server-rendered htmx web frontend
```

### aegis services

List available services with their required components.

**Usage:**
```bash
aegis services
```

**Example Output:**
```
AVAILABLE SERVICES
========================================

Authentication Services
----------------------------------------
  auth         - User authentication and authorization with JWT tokens
               Requires components: backend, database

AI & Machine Learning Services
----------------------------------------
  ai           - AI platform: multi-provider chat, agents, and an LLM catalog
               Requires components: backend
               Supports: OpenAI, Anthropic, Google, Groq, Mistral, Cohere
```

### aegis blueprints

List available blueprints: preset component and service selections you can start a project from.

**Usage:**
```bash
aegis blueprints
```

**Example Output:**
```
AVAILABLE BLUEPRINTS
========================================

  finance  Personal finance
      Track accounts, budgets, and goals, with a local AI analyst that narrates what changed.
      Includes: worker, scheduler, database, ai, finance

Start a project from one:
   aegis init my-app --blueprint <name>
```

A blueprint only pre-fills the answers `aegis init` would ask for, so the stack it produces is identical to selecting those options by hand. Add whatever it leaves out afterwards with `aegis add` and `aegis add-service`.

### aegis menu

The generator's menu as JSON, for tools and agents that compose a stack: every component and service, what its brackets take, and what it requires, recommends and conflicts with, the Python versions a stack can target, the blueprints, and the rules between parts. `aegis components` and `aegis services` list the same data for a person. Each release also publishes it as `menu.json` on its GitHub release.

**Usage:**
```bash
aegis menu
aegis menu --components "worker[taskiq]" --services "ai[sqlite,openai]" --name my-app
aegis menu --blueprint finance --python-version 3.13
```

**Options:**

- `--components, -c TEXT` - A component selection to check, as `aegis init` takes it
- `--services, -s TEXT` - A service selection to check, as `aegis init` takes it
- `--blueprint, -b TEXT` - A blueprint to check: the selection it stands for, spelled out. Components or services given beside it win, as at `aegis init`
- `--python-version TEXT` - A Python version for the command, one of the menu's `python.versions`
- `--name, -n TEXT` - The project name for the command (default: `my-app`)

With a selection it runs the same checks `aegis init` runs, and prints either the command that builds it, with every component it brings spelled out:

```json
{"command": "uvx aegis-stack init my-app --components \"redis,worker[taskiq],database[sqlite]\" --services \"ai[sqlite,openai]\" --no-interactive"}
```

or the rules `aegis init` refuses it for, with the components that would satisfy a service's needs, and exits 1:

```json
{"rules": ["Service 'auth' requires component 'database'"], "missing": ["database"]}
```

The menu's `rules` say ahead of time what a check would: each has a `name`, a `kind` (`refuses`: `aegis init` turns the selection down; `brings`: a choice adds a component), the options it `reads` (`ai.providers`, `inference.engine`), a sentence (`says`) and an `example` selection that shows it.

```json
{
  "name": "scheduler-database-engine",
  "kind": "refuses",
  "reads": ["scheduler.backend", "database.engine"],
  "says": "A persistent scheduler keeps its jobs in the stack's database, so the two engines match (neon is postgres).",
  "example": {"components": "scheduler[postgres],database[sqlite]"}
}
```

---

## Project Management Commands

### aegis init

Create a new Aegis Stack project with your chosen components and services.

**Usage:**
```bash
aegis init PROJECT_NAME [OPTIONS]
```

**Arguments:**

- `PROJECT_NAME` - Name of the new project to create (required)

**Options:**

- `--components, -c TEXT` - Comma-separated list of components
- `--services, -s TEXT` - Comma-separated list of services
- `--blueprint, -b TEXT` - Start from a named blueprint, a preset component and service selection (see `aegis blueprints`). Interactively this opens the guided review with the stack already resolved; with `--no-interactive` it expands directly. Explicit `--components`/`--services` win where given.
- `--from PATH` - Rebuild a new project from an existing `.copier-answers.yml` file (or a project directory containing one). Only `PROJECT_NAME` and its slug are replaced; private `_` keys and obsolete answers are ignored, newly added template questions take their defaults, and any listed plugins are printed as `aegis add <plugin>` commands. Cannot be combined with `--components`, `--services`, or `--blueprint`.
- `--interactive / --no-interactive, -i / -ni` - Use interactive selection (default: interactive)
- `--guided / --quick` - Interactive style: the full-screen guided setup (default) or the classic one-line prompts (`--quick`). Guided falls back to quick prompts where it cannot open (see the guided setup below).
- `--force, -f` - Overwrite existing directory if it exists
- `--output-dir, -o PATH` - Directory to create the project in (default: current directory)
- `--yes, -y` - Skip confirmation prompt

**Examples:**
```bash
# Simple API project (full-screen guided setup)
aegis init my-api

# Personal finance stack from the blueprint
aegis init money --blueprint finance

# Classic one-line prompts instead
aegis init my-api --quick

# Background processing with scheduler
aegis init task-processor --components scheduler

# User authentication system
aegis init user-app --services auth --components database

# AI chatbot application
aegis init chatbot --services ai

# Full stack with auth and AI
aegis init full-app --services auth,ai --components database,scheduler

# Non-interactive with custom location
aegis init my-app --services auth --components database --no-interactive --output-dir /projects --yes

# Rebuild a stack from an existing project's .copier-answers.yml
aegis init my-copy --from ../existing-app/.copier-answers.yml --yes
aegis init my-copy --from ../existing-app --yes
```

**The guided setup:**

![The guided setup: the Worker component screen with the selections sidebar](images/guided-setup.png)

Running `aegis init my-app` in a normal terminal opens a full-screen guided setup: one page per component and service, each with a short explanation, its hard requirements, what it pairs well with, and a link to its documentation page. A sidebar tracks your selections as you go.

The flow is welcome page, a starting-point screen (blank canvas, or pick from the blueprint gallery), the preselected foundation (backend + frontend), one question per building block, a review screen showing the resolved plan (with file and dependency detail panes), then the build itself with live progress and a closing summary that includes a copyable one-liner to recreate the same stack anywhere.

**Blueprints:**

A blueprint is a ready-made stack. Choosing one on the starting-point screen opens the gallery, where each entry shows what it contains; picking it answers every question for you (components, services, and the value decisions, journaled just like keypresses) and takes you straight to the review screen with the whole resolved plan. One `enter` builds it. The pages that orient someone assembling a stack by hand, the foundation summary and the selections sidebar, are skipped: there are no answers of your own to keep track of.

Blueprints are starting points, not locked paths. Anything a blueprint leaves out is added afterwards with `aegis add` and `aegis add-service`, which is the same way every project grows. `esc` on the review undoes the one decision you actually made and returns you to the starting point, so you can choose a different blueprint or take the blank canvas and answer the questions yourself.

Run `aegis blueprints` to see the roster, or name one directly with `aegis init my-app --blueprint finance`.

Keys:

- `←/→` move, `enter` select
- `esc` go back one question (your previous answer is re-asked; every downstream effect is recomputed)
- `s` skip the remaining component questions and jump to services
- `f` finish: keep what you have picked so far and go straight to review
- `q` quit
- On the review screen: `f` shows the files to be created, `d` the dependencies, `enter` builds
- On checklist screens (AI providers): `enter`/`space` toggle an entry, pick `Continue` to move on

Selections follow the same rules as every other mode: accepting worker pulls in redis (and skips the redis question), a persistent scheduler backend or AI conversation storage brings the database with it, RAG asks where it embeds (and brings the embeddings server where the chat provider has no embedding model), and one database engine serves the whole project.

The guided setup needs a real terminal of at least 60x20. Pipes, CI, small terminals and Windows fall back to the classic prompts automatically, and `--quick` forces them.

**Service Auto-Resolution:**

When you select services, required components are automatically added:

- `--services auth` → Auto-adds `database` component
- `--services blog` → Auto-adds `database` component
- `--services ai` → No additional components (backend always included)
- `--services comms` → No additional components (backend always included)
- Backend and frontend components are **always included** in every project

**Component Dependencies:**

Some components require others and will be auto-added:

- `worker` → Auto-adds `redis`
- `scheduler[sqlite]` → Auto-adds `database`

**Examples with Auto-Resolution:**
```bash
# Auth service auto-adds database
aegis init user-app --services auth
# Result: backend + frontend + database + auth service

# Worker auto-adds redis
aegis init task-app --components worker
# Result: backend + frontend + redis + worker

# Scheduler with SQLite auto-adds database
aegis init cron-app --components "scheduler[sqlite]"
# Result: backend + frontend + database + scheduler
```

**Rendering from a checkout:** with `AEGIS_TEMPLATE_PATH` set to a clone of
the repo, an installed `aegis init` renders that template and does not clone
it from GitHub. Like `--template-path` on `aegis update`, this pins the
project: `_src_path` in `.copier-answers.yml` becomes a path on your machine.
Set it back to `gh:lbedner/aegis-stack` before committing.

---

### aegis add

Add components to an existing Aegis Stack project. It also adds an installed
plugin: `aegis add crawl4ai` (see [Plugins](plugins/index.md)).

**Usage:**
```bash
aegis add COMPONENTS [OPTIONS]
```

**Arguments:**

- `COMPONENTS` - Comma-separated list of components to add

**Options:**

- `--backend, -b TEXT` - Scheduler backend: 'memory' (default) or 'sqlite' (enables persistence)
- `--interactive, -i` - Use interactive component selection
- `--project-path, -p PATH` - Path to the Aegis Stack project (default: current directory)
- `--yes, -y` - Skip confirmation prompt

**Examples:**
```bash
# Add scheduler with memory backend
aegis add scheduler

# Add scheduler with SQLite persistence
aegis add scheduler --backend sqlite
# or using bracket syntax
aegis add "scheduler[sqlite]"

# Add database with PostgreSQL
aegis add "database[postgres]"

# Add worker (auto-includes redis)
aegis add worker

# Add the htmx web frontend (server-rendered pages at /)
aegis add htmx

# Add multiple components
aegis add database,scheduler

# Add to specific project
aegis add scheduler --project-path ../my-project

# Interactive mode
aegis add --interactive
```

**How It Works:**

1. Validates project was generated with Copier
2. Checks component dependencies (auto-adds required components)
3. Renders component templates with Jinja2
4. Copies files to project (skips existing files)
5. Updates `.copier-answers.yml` with new configuration
6. Regenerates shared files (docker-compose.yml, pyproject.toml)
7. Runs `uv sync` to install new dependencies
8. Runs `make fix` to format code

**Notes:**

- Components added incrementally without breaking existing code
- Shared files automatically regenerated with backups
- Changes are non-destructive (commit before running for easy rollback)
- Use `--verbose` flag to see detailed operation logs

---

### aegis add-service

Add services to an existing Aegis Stack project.

**Usage:**
```bash
aegis add-service SERVICES [OPTIONS]
```

**Arguments:**

- `SERVICES` - Comma-separated list of services to add

**Options:**

- `--interactive, -i` - Use interactive service selection
- `--project-path, -p PATH` - Path to the Aegis Stack project (default: current directory)
- `--yes, -y` - Skip confirmation prompt

**Examples:**
```bash
# Add auth service (auto-adds database if not present)
aegis add-service auth

# Add AI service
aegis add-service ai

# Add multiple services
aegis add-service auth,ai

# Interactive service selection
aegis add-service --interactive

# Non-interactive with auto-yes
aegis add-service auth --yes --project-path ../my-project
```

**Service Auto-Resolution:**

Services automatically add their required components if missing:

- `auth` → Requires `database` component (auto-added if missing)
- `ai` → Requires `backend` component (always present)

**Post-Addition Setup:**

After adding services, follow these steps:

**For Auth Service:**
```bash
make migrate                       # Apply auth database migrations
my-project auth create-test-users  # Create test users for development
my-project auth list-users         # Verify users created
```

**For AI Service:**

Configure provider in `.env`:
```env
AI_PROVIDER=public  # Options: public, openai, anthropic, google, groq, mistral, cohere

# For paid providers, add API key:
# OPENAI_API_KEY=sk-...
# ANTHROPIC_API_KEY=sk-ant-...
```

Test the AI service:
```bash
my-project ai status               # Check configuration
my-project ai chat                 # Start interactive chat
my-project ai providers            # See all available providers
```

**Important Notes:**

- Only works with Copier-generated projects (default since v0.2.0)
- Requires a git repository with a clean working tree: commit or stash first
- A failed add is undone: the project is reset to where it started, so the
  command can simply be run again
- Services require their dependencies - they will be auto-added
- Files your other services own are re-rendered when they branch on the one
  you add (for example, routers gain their auth guards when auth arrives);
  your own edits are kept through a three-way merge
- Review changes with `git diff` before committing

See **Generated Project CLI** section below for full command reference.

---

### aegis remove

Remove components from an existing Aegis Stack project. It also removes a
plugin: `aegis remove crawl4ai` takes out every file the plugin added, and
exports its tables before dropping them, so adding it back restores the data
(see [Plugins](plugins/index.md#removing-a-plugin-keeps-its-data)).

**Usage:**
```bash
aegis remove COMPONENTS [OPTIONS]
```

**Arguments:**

- `COMPONENTS` - Comma-separated list of components to remove

**Options:**

- `--interactive, -i` - Use interactive component selection
- `--project-path, -p PATH` - Path to the Aegis Stack project (default: current directory)
- `--yes, -y` - Skip confirmation prompt
- `--force, -f` - Remove a component an installed service still requires (warns instead of refusing)

**Examples:**
```bash
# Remove scheduler component
aegis remove scheduler

# Remove multiple components
aegis remove scheduler,worker

# Interactive mode
aegis remove --interactive
```

**How It Works:**

1. Validates project was generated with Copier
2. Checks component is currently enabled
3. Deletes component files and directories
4. Cleans up empty parent directories
5. Updates `.copier-answers.yml` to disable component
6. Regenerates shared files (docker-compose.yml, pyproject.toml)
7. Runs `uv sync` to clean up unused dependencies
8. Runs `make fix` to format code

**Important Warnings:**

- **THIS OPERATION DELETES FILES** - Commit your changes to git first
- Core components (backend, frontend) cannot be removed
- Removing scheduler with SQLite persistence exports its job and history tables to `plugin-exports/` under the storage folder, then drops them
- Shared template files are regenerated (backups created automatically)
- Redis is auto-removed when worker is removed (no standalone functionality)
- A component an installed service requires (the database under auth, the runner under meetings) is refused, naming the service; `--force` removes it anyway
- A component the removed one brought that nothing left in the stack uses is named when it finishes, with the command that removes it

---

### aegis remove-service

Remove services from an existing Aegis Stack project. The components a
service brought stay. Those nothing left in the stack uses are named
when it finishes, with the `aegis remove` command that removes them.

**Usage:**
```bash
aegis remove-service SERVICES [OPTIONS]
```

**Arguments:**

- `SERVICES` - Comma-separated list of services to remove

**Options:**

- `--interactive, -i` - Use interactive service selection
- `--project-path, -p PATH` - Path to the Aegis Stack project (default: current directory)
- `--yes, -y` - Skip confirmation prompt
- `--force, -f` - Force through version mismatch warnings

**Examples:**
```bash
aegis remove-service auth
aegis remove-service auth,ai
aegis --verbose remove-service auth  # show each file operation
```

A service with tables keeps its revisions and gains one more: it exports
the service's tables, then drops them, so the remaining revisions still
build exactly the remaining models. `alembic` stays a dependency while the
`alembic/` folder does.

The settings the service took out of `.env.example` are commented out in
`.env`, values kept, since the app refuses a setting it no longer declares.
Keys you added yourself, and keys still in `.env.example`, stay as they are.

**Important:** this deletes files. Commit your changes to git first.

---

### aegis update

Update an existing Copier-based project to the latest template version.

**Usage:**
```bash
aegis update [OPTIONS]
```

**Options:**

- `--project-path PATH` - Path to project to update (default: current directory)
- `--to-version TEXT` - Update to specific template version (default: latest)
- `--force, -f` - Accept all template changes automatically
- `--yes, -y` - Skip confirmation prompt
- `--dry-run` - Preview changes without applying them

**Examples:**
```bash
# Update current project to latest template
aegis update

# Update specific project
aegis update --project-path ../my-project

# Update to specific template version
aegis update --to-version 0.2.0

# Preview changes without applying
aegis update --dry-run

# Auto-accept all updates
aegis update --force --yes
```

**How It Works:**

1. Validates project was generated with Copier
2. Checks current template version from `.copier-answers.yml`
3. Fetches latest template version (or specified version)
4. Compares current files with template updates
5. Shows diff of changes to be applied
6. Prompts for conflict resolution
7. Applies updates and creates backup files
8. Runs `uv sync` to update dependencies
9. Runs `make fix` to format updated code

**What Gets Updated:**

- Template infrastructure files
- Shared files (docker-compose.yml, pyproject.toml, Makefile)
- Component implementations (if unmodified)
- Test infrastructure
- Documentation templates

**What's Preserved:**

- Your custom business logic
- Your environment variables (.env)
- Your database migrations
- Your custom models and services
- Files you've modified (marked as conflicts)

**Important Notes:**

- **Always commit before updating**: `git add . && git commit -m "Pre-update checkpoint"`
- **Test after updating**: Run `make check` to verify everything works
- Use `--dry-run` first to preview changes
- **Answers the project never gave are read off the project.** A question
  added after the project was generated is filled from what is on disk (a
  meetings stack from before the runner split has the runner), the dry run
  included, so the preview describes the update that will run.
- **What an installed part requires is switched on.** A project with htmx and
  `include_deploy: false` updates with deploy on, and the update says so:
  `htmx requires deploy: turning deploy on`.
- **Conflicts need a real merge, not a side.** A `<<<<<<<` block only appears
  where you and the template changed the same region, so both changes usually
  have to survive. `<<<<<<< your project` is your code, `>>>>>>> new template`
  is the incoming template; keep both where they don't contradict, then delete
  the marker lines and run `aegis update --finish`.
- **`--template-path` pins the project to that checkout.** It rewrites
  `_src_path` in `.copier-answers.yml` to a path on your machine, which no
  teammate, container, or CI job has. Set it back to `gh:lbedner/aegis-stack`
  before committing.

---

## Deployment Commands

Commands for deploying your project to a remote server. See **[Deployment](deployment/index.md)** for the workflows and how each step works.

### aegis deploy-init

Initialize deployment configuration for a project.

**Usage:**
```bash
aegis deploy-init [OPTIONS]
```

**Options:**

- `--host, -h TEXT`, Server IP address or hostname
- `--user, -u TEXT`, SSH user for deployment (default: `root`)
- `--path, -p TEXT`, Deployment path on server (default: `/opt/{project-name}`)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-init --host 192.168.1.100
aegis deploy-init --host myserver.com --user deploy
```

---

### aegis deploy-setup

Provision a remote server for deployment. Installs Docker, configures firewall, and prepares the server. What it installs: [From the CLI](deployment/cli.md#first-deployment).

**Usage:**
```bash
aegis deploy-setup [OPTIONS]
```

**Options:**

- `--public-key PATH`, Public key to install in the deploy user's `authorized_keys` (idempotent), so you skip `ssh-copy-id`
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-setup
aegis deploy-setup --public-key ~/.ssh/id_ed25519.pub
```

---

### aegis deploy-provision

Create a server in your own Hetzner Cloud or DigitalOcean account and deploy to it. Shows the
monthly price and asks before creating anything. The server boots with the
project's `scripts/server-setup.sh` as cloud-init user-data, so it arrives with
Docker and the firewall ready. Provisioning then waits for SSH and cloud-init,
points a name at the server, waits for that name to resolve (so the first
Let's Encrypt request does not fail), turns HTTPS on for that name (the same
change `aegis ingress-enable` makes, so a project generated without TLS gets
it), writes `.aegis/deploy.yml` and runs `aegis deploy`.

Let's Encrypt needs an email address: `--email`, or the one TLS was turned
on with, or the project's `author_email` when it is not the generated
placeholder. Without one the command stops before creating anything. The
address is kept in `.aegis/deploy.yml` (git-ignored), never in a committed
file: each deploy stamps it into the server's `.env` as `ACME_EMAIL`, and the
production Traefik fills its config in from that when it starts.

Tokens are read from the environment at call time and never stored or printed
(at most the last four characters are shown):

- `HCLOUD_TOKEN` (`--provider hetzner`), a Hetzner Cloud API token with
  read/write access. It can create and delete every server in its project, so
  use a project dedicated to this app.
- `DIGITALOCEAN_TOKEN` (`--provider digitalocean`), a DigitalOcean API token
  with write scope.
- Only with `--domain`, the DNS provider's keys (`--dns` names one; by default
  the first whose keys are set):
    - `CLOUDFLARE_API_TOKEN`: a token with DNS edit rights on the zone that
      owns the name.
    - `PORKBUN_API_KEY` and `PORKBUN_SECRET_KEY`, with API ACCESS on for the
      domain (its details page on porkbun.com).

Without `--domain` the app gets an `sslip.io` name (`203-0-113-7.sslip.io`),
so a first deploy needs no domain at all.

On DigitalOcean the droplet also gets a cloud firewall allowing only SSH,
HTTP and HTTPS in: Docker-published ports bypass the server's own ufw, so the
firewall outside the droplet is the one that holds. It is deleted with the
droplet.

A project whose `docker-compose.prod.yml` takes its host from `${DOMAIN}` is
left as it is: each deploy stamps into the server's `.env`, beside
`BUILD_ID` and the address it deployed to (`SERVER_HOST`, which Overseer's
DNS section points a new A record at), what provisioning recorded in `.aegis/deploy.yml`: the server's
name as `DOMAIN`, the certificate's address as `ACME_EMAIL`, and `--allowlist`
as `ADMIN_IP_ALLOWLIST`. Any other project has HTTPS rendered into its
files for the name, as `aegis ingress-enable` does.

Every resource is recorded under `provision:` in `.aegis/deploy.yml` the moment
it exists. If a later step fails, the command lists what was created and offers
to delete it; run it again to resume instead.

**Usage:**
```bash
aegis deploy-provision [OPTIONS]
```

**Options:**

- `--provider TEXT`, Cloud provider: `hetzner` (default) or `digitalocean`
- `--size TEXT`, Server type (default: `cx23` on Hetzner, `s-1vcpu-2gb` on DigitalOcean)
- `--region TEXT`, Provider location (default: `nbg1` on Hetzner, `tor1` on DigitalOcean)
- `--domain TEXT`, Hostname to point at the server through its DNS provider
- `--dns TEXT`, DNS provider for `--domain`: `porkbun` or `cloudflare` (default: the first whose keys are set)
- `--email TEXT`, Address Let's Encrypt registers the certificate to (default: the project's `author_email`)
- `--allowlist TEXT`, Networks that may reach the Overseer and admin paths, comma-separated (e.g. `203.0.113.9/32`)
- `--ssh-key TEXT`, Public key installed for root (default: the first of `~/.ssh/id_ed25519.pub`, `id_ecdsa.pub`, `id_rsa.pub` that exists)
- `--project-path TEXT`, Path to the project (default: current directory)
- `--yes, -y`, Skip the price confirmation

**Examples:**
```bash
aegis deploy-provision
aegis deploy-provision --size cx33 --region fsn1
aegis deploy-provision --provider digitalocean --region fra1
aegis deploy-provision --domain app.example.com
aegis deploy-provision --domain app.example.com --dns porkbun
```

---

### aegis deploy-destroy

Delete the provisioned server, its DNS record, its cloud firewall and the SSH
key provisioning uploaded, then mark the record in `.aegis/deploy.yml` destroyed. Asks you to
type the server name to confirm, or takes it as `--confirm`.

**Usage:**
```bash
aegis deploy-destroy [OPTIONS]
```

**Options:**

- `--confirm TEXT`, The server name, typed in advance: skips the prompt, and must still match
- `--project-path TEXT`, Path to the project (default: current directory)

---

### aegis deploy-cd-setup

Wire up GitHub Actions continuous deployment. Generates a dedicated ed25519
deploy key, installs its public half on the server, pushes the private key,
host and user to GitHub Actions secrets, and scaffolds
`.github/workflows/deploy.yml`. Needs the GitHub CLI (`gh auth login`) and an
`.aegis/deploy.yml` from `aegis deploy-init`.

**Usage:**
```bash
aegis deploy-cd-setup [OPTIONS]
```

**Options:**

- `--repo TEXT`, GitHub repo as `owner/name` (default: detected from the `origin` remote)
- `--on-tag`, Also deploy on pushes of `v*` tags
- `--on-merge`, Also deploy each merge to main, once CI passes
- `--force`, Overwrite existing GitHub secrets and the workflow (rotates the key)
- `--dry-run`, Print the planned actions without changing anything
- `--keep-key TEXT`, Copy the generated private key here before cleanup (default: it only lives in GitHub secrets)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-cd-setup
aegis deploy-cd-setup --on-tag
aegis deploy-cd-setup --on-merge
aegis deploy-cd-setup --force  # rotate the deploy key
```

---

### aegis deploy-cd-env

Push the production env to GitHub for deploys from Actions: `.env.deploy` (or
`--env-file`), whole, as the `DEPLOY_ENV` secret of the repo
`aegis deploy-cd-setup` wired. The workflow writes it back before it deploys.
Never falls back to `.env`, and refuses an env a deploy would refuse. Run it
again after changing the file.

**Usage:**
```bash
aegis deploy-cd-env [OPTIONS]
```

**Options:**

- `--env-file PATH`, The env file to push (default: `.env.deploy`)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-cd-env
aegis deploy-cd-env --env-file prod.env
```

---

### aegis deploy-agent

Run what Overseer > Deployments asks for on this machine: a provider's sizes
and regions, what the account already runs, the stack's footprint, a new server, a deploy, a backup, the backup list, a rollback, a destroy. The
Overseer puts each request on the project's Redis; this takes them one at a
time and runs the matching `aegis deploy-*` command, streaming its output back
to the page. `make serve` runs it as the dev stack's `deploy-agent` service;
run it by hand in the project directory with the stack up, where your SSH key
is. A cloud token comes with the request that needs it (set on
Overseer > Secrets, or in the app's `.env`), or from this machine's
environment; a sent one wins. It reaches the command only through the
environment, is masked in the output, and is kept nowhere (the heartbeat
names the providers this machine holds a token for, never the token). A new
server on a domain, and its destroy, carry the DNS provider's keys the same
way; only a DNS provider's own variables are accepted (anything else, such as
`PATH`, is refused).

It finds Redis with `REDIS_URL_LOCAL`, else by asking Docker, on every
(re)connect, for the port of the `redis` container compose started from this
checkout; never `.env.ports`, whose port may since be another project's. It
refuses to listen while another live agent does for the project, and stops
once whoever started it (a shell) is gone; stopped (SIGTERM, as compose stops
the service), it finishes what it took and takes its heartbeat down, so the
next one listens at once. When its own code changes (an editable install, as
the service's `AEGIS_STACK_SOURCE`), it restarts on it once nothing it took is
running. Requests older than five
minutes are failed, not run. A new server is created only at the price you
typed back in the Overseer, which it asks the provider for again first.
The heartbeat also names the actions this agent runs and the protocol
revision it speaks: one started before the CLI learned what the page asks
for is shown as older than the app and is not asked.

**Usage:**
```bash
aegis deploy-agent [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

---

### aegis deploy

Deploy the project to the configured server. Creates a backup, syncs files, builds Docker images, starts services, and runs a health check (through HTTPS for the app's name when TLS is on). Auto-rollback on failure. With the deploy component and a database, it then records the deploy in the app's [deploy history](components/deploy.md#deploy-history): who deployed, from where, the health result, the backup and any rollback.

**Usage:**
```bash
aegis deploy [OPTIONS]
```

**Options:**

- `--build / --no-build`, Build images before deploying (default: `--build`)
- `--backup / --no-backup`, Create backup before deploying (default: `--backup`)
- `--health-check / --no-health-check`, Run health check after deploying (default: `--health-check`)
- `--rolling`, Deploy without downtime: back up, bring the database up to the new code, pause the worker queue so in-flight jobs finish, then swap the webserver for a healthy new replica. Additive migrations only
- `--drain-timeout INTEGER`, Seconds to wait for workers to drain during a rolling deploy (default: `90`)
- `--rollout-timeout INTEGER`, Hard cap in seconds for the new webserver to become healthy during a rolling deploy (default: `900`)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy
aegis deploy --no-build
aegis deploy --rolling
aegis deploy --no-backup --no-health-check  # skip both, for a quick redeploy you're sure of
```

What each step does: [How it works and security](deployment/security.md#what-a-deploy-does).

---

### aegis deploy-backup

Create a backup of the currently deployed application on the remote server.

**Usage:**
```bash
aegis deploy-backup [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-backup
```

---

### aegis deploy-backups

List available deployment backups with timestamps, sizes, and database dump status.

**Usage:**
```bash
aegis deploy-backups [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-backups
```

---

### aegis deploy-rollback

Rollback to a previous deployment backup. Uses the latest backup if none specified.

**Usage:**
```bash
aegis deploy-rollback [OPTIONS]
```

**Options:**

- `--backup, -b TEXT`, Backup timestamp to rollback to (default: latest)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-rollback
aegis deploy-rollback --backup 2026-03-11_183045
```

---

### aegis deploy-upload-db

Copy this machine's database to the server, replacing the server's. SQLite only. Snapshots the database of the running local stack, backs the server up, then puts the copy in place and restarts the server; a refused copy leaves the server's in place.

**Usage:**
```bash
aegis deploy-upload-db [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)
- `--yes, -y`, Skip the confirmation

---

### aegis deploy-upload-storage

Copy the stored files the server's database names and its store lacks, from this machine's running stack. Adds only, so nothing on the server is replaced; fails naming any file neither machine has. Overseer > Deployments offers it as **Bring missing files**.

**Usage:**
```bash
aegis deploy-upload-storage [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

---

### aegis deploy-restore-drill

Restore the newest off-site copy on this machine and check it: the database is whole, the app starts on it, every stored secret decrypts, every stored file is there. Nothing on the server changes; the drill is recorded there. SQLite only. See [Backups and restore](deployment/backups.md#rehearse-a-restore).

**Usage:**
```bash
aegis deploy-restore-drill [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

---

### aegis deploy-logs

View logs from the deployed application.

**Usage:**
```bash
aegis deploy-logs [OPTIONS]
```

**Options:**

- `--follow / --no-follow, -f`, Follow log output (default: `--follow`)
- `--service, -s TEXT`, Show logs for a specific service
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-logs
aegis deploy-logs --no-follow
aegis deploy-logs --service webserver
```

---

### aegis deploy-status

Check the status of deployed services.

**Usage:**
```bash
aegis deploy-status [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-status
```

---

### aegis deploy-stop

Stop all deployed services.

**Usage:**
```bash
aegis deploy-stop [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-stop
```

---

### aegis deploy-restart

Restart all deployed services.

**Usage:**
```bash
aegis deploy-restart [OPTIONS]
```

**Options:**

- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-restart
```

---

### aegis deploy-shell

Open a shell in a deployed container.

**Usage:**
```bash
aegis deploy-shell [OPTIONS]
```

**Options:**

- `--service, -s TEXT`, Service to connect to (default: `webserver`)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-shell
aegis deploy-shell --service redis
```

---

### aegis deploy-exec

Run a one-off command in a deployed container, non-interactively. The
scriptable sibling of `deploy-shell`: it streams output and exits with the
command's own status, so it works under `set -e` and in CI. Put `--` before
the command so its flags are not read as this CLI's.

**Usage:**
```bash
aegis deploy-exec [OPTIONS] -- COMMAND...
```

**Options:**

- `--service, -s TEXT`, Service to run in (default: `webserver`)
- `--project-path TEXT`, Path to the project (default: current directory)

**Examples:**
```bash
aegis deploy-exec -- alembic current
aegis deploy-exec --service worker-system -- my-app tasks list
```

---

### aegis ingress-enable

Enable TLS (HTTPS) on a project with the ingress component. Configures Let's Encrypt certificates via Traefik.

**Usage:**
```bash
aegis ingress-enable [OPTIONS]
```

**Options:**

- `--domain, -d TEXT`, Domain name for TLS certificate (e.g., `example.com`)
- `--email, -e TEXT`, Email for Let's Encrypt certificate notifications
- `--project-path, -p TEXT`, Path to the project (default: current directory)
- `--yes, -y`, Skip confirmation prompts

**Examples:**
```bash
aegis ingress-enable --domain example.com --email admin@example.com
aegis ingress-enable -d example.com -e admin@example.com -y
aegis ingress-enable  # interactive prompts
```

---

## Plugin Commands

Plugins are Python packages that add a capability to a project; see
[Plugins](plugins/index.md). Install the package with `pip` or `uv`, then add
it with `aegis add <name>`.

### aegis plugins list

Installed plugins, and whether each can be added to the project.

**Options:**

- `--project-path, -p PATH` - Project to check against (default: the current directory, if it is one)
- `--verbose, -v` - Show a description column

### aegis plugins info

One plugin in detail: its options, dependencies, files, migrations, the CLI
it adds, and what adding it would change in this project.

```bash
aegis plugins info crawl4ai
aegis plugins info crawl4ai -p ../my-app
```

### aegis plugins search

Search the plugin directory at [aegis-stack.io/plugins](https://aegis-stack.io/plugins).
Marks what is already installed and prints the install steps for the rest.

```bash
aegis plugins search
aegis plugins search crawl
```

### aegis plugins update

Re-render a plugin's files after upgrading its package.

**Options:**

- `--all` - Update every plugin in the project
- `--project-path, -p PATH` - Path to the project (default: current directory)
- `--yes, -y` - Skip confirmation prompts
- `--force, -f` - Apply the update even when the new plugin version does not declare support for this aegis-stack version

```bash
aegis plugins update crawl4ai
aegis plugins update --all
```

### aegis plugins create

Scaffold a new `aegis-stack-<name>` package. See
[Creating a Plugin](plugins/creating.md).

**Options:**

- `--target-dir, -d PATH` - Where to create it (default: current directory)
- `--author TEXT` - Author for `pyproject.toml` and the README
- `--description TEXT` - One-line description
- `--repository URL` - The plugin's own repo, written to `pyproject.toml` so anything resolving the package to GitHub finds it. Left as a commented line to fill in when omitted.
- `--yes, -y` - Skip the confirmation prompt

```bash
aegis plugins create scraper --author "Your Name" --description "Web scraping"
```

---

## Generated Project CLI

When you add services to a project, they install their own CLI commands as entry point scripts. These commands are available after running `uv sync` in your generated project.

**Script Installation:**

All generated projects get a CLI script matching the project name:
```bash
# If project is named "my-app"
my-app --help

# If project is named "chatbot"
chatbot --help
```

### Component CLIs

Components that add CLI capabilities to your generated projects:

**Scheduler** - `my-app tasks`

Manage scheduled tasks with persistent job tracking:

```bash
my-app tasks list       # List all scheduled jobs
my-app tasks stats      # View scheduler statistics
my-app tasks history    # View execution history
```

**→ [Complete Scheduler CLI Reference](components/scheduler/cli.md)**

**Worker** - Backend-specific CLI

Background task processing with Redis-backed queues. Commands depend on your selected backend:

**arq (default):**
```bash
uv run python -m app.entrypoints.worker system  # Start worker
uv run python -m app.entrypoints.reloading app python -m app.entrypoints.worker system  # Auto-reload
```

**Dramatiq:**
```bash
dramatiq app.components.worker.broker \
  app.components.worker.queues.system \
  app.components.worker.queues.load_test \
  --queues system load_test
```

**TaskIQ:**
```bash
taskiq worker app.components.worker.queues.system:broker
```

**→ [Complete Worker CLI Reference](components/worker/index.md#cli-commands)**

### Service CLIs

Services that add CLI capabilities to your generated projects:

**Auth Service** - `my-app auth`

User management and testing utilities:

```bash
my-app auth create-test-user   # Create single test user
my-app auth create-test-users  # Create multiple test users
my-app auth list-users         # List all users
```

**→ [Complete Auth CLI Reference](services/auth/cli.md)**

**AI Service** - `my-app ai`

Multi-provider AI chat interface with conversation management:

```bash
my-app ai status               # Show configuration and validation
my-app ai providers            # List all 7 AI providers
my-app ai chat "Hello"         # Send single message
my-app ai chat                 # Interactive chat session
my-app ai conversations        # List user conversations
my-app ai history <id>         # View conversation history
```

**→ [Complete AI CLI Reference](services/ai/cli.md)**

**Blog Service** - `my-app blog`

Inspect posts and tags, transition post state, and manage taxonomy:

```bash
my-app blog status                       # Counts and latest activity
my-app blog posts --status draft         # List posts (filter by status/tag)
my-app blog post <slug>                  # Show one post's metadata
my-app blog publish <slug>               # Draft/archived to published
my-app blog archive <slug>               # Hide from the public site
my-app blog delete <slug> --yes          # Permanent delete
my-app blog tags                         # List tags
my-app blog tag-create "Release Notes"   # Create a tag
```

**→ [Complete Blog CLI Reference](services/blog/cli.md)**

---

## Project Structure

Projects created with `aegis init` follow this structure:

```
my-project/
├── app/
│   ├── components/
│   │   ├── backend/        # FastAPI backend
│   │   ├── frontend/       # Flet frontend
│   │   ├── web_frontend/   # htmx web frontend (if included)
│   │   ├── scheduler.py    # APScheduler (if included)
│   │   ├── worker/         # Worker queues (if included)
│   │   └── database.py     # Database setup (if included)
│   ├── core/              # Framework utilities
│   ├── services/          # Business logic
│   ├── cli/               # CLI commands (if services added)
│   └── integrations/      # App composition
├── traefik/               # Traefik config (if ingress included)
│   └── traefik.yml        # Traefik static configuration
├── scripts/               # Deployment scripts (if ingress included)
│   └── server-setup.sh    # Server provisioning
├── tests/                 # Test suite
├── docs/                  # Documentation
├── data/                  # SQLite databases (if database included)
├── pyproject.toml         # Project configuration
├── Dockerfile             # Container definition
├── docker-compose.yml     # Multi-service orchestration
├── Makefile              # Development commands
└── .env.example          # Environment template
```

---

## Development Workflow

After creating a project:

```bash
cd my-project
uv sync                    # Install dependencies and create virtual environment
source .venv/bin/activate  # Activate virtual environment (important!)
cp .env.example .env       # Configure environment (edit API keys, etc.)
make serve                 # Start development server
make test                  # Run test suite
make check                 # Run all quality checks (lint + typecheck + test)
make check-queries         # Detect N+1 queries in the suite (database stacks)
```

### Evolving Your Project

```bash
# Add components as you need them
aegis add scheduler
aegis add worker

# Add services for new features
aegis add-service auth
aegis add-service ai

# Remove components you don't need
aegis remove scheduler

# Update to latest template version
aegis update

# Always commit before making changes
git add . && git commit -m "Add scheduler component"
```

### Best Practices

1. **Commit before evolving**: Always commit your work before adding/removing components
2. **Use verbose mode**: Add `--verbose` flag to see detailed operations
3. **Test after changes**: Run `make check` after adding/removing components
4. **Review diffs**: Use `git diff` to see what changed after operations
5. **Update regularly**: Keep your project in sync with latest template via `aegis update`

---

## Environment

The CLI respects these environment variables:

- Standard Python environment variables
- UV environment variables (for dependency management)
- Project-specific variables (when running generated CLI commands)
