"""Holds an outside pull request that touches what a person reads first, for
``.github/workflows/sensitive-files.yml``: the checks and the rest of
``GROUPS``, the parts of the code that decide who may do what (``PLACES``), and
new code that runs a command or reaches the network. A maintainer who has read
it adds the label ``LABEL``.

The verdict is a status on one commit, so a push after the label is judged
again, and a label clicked as one lands does not count. That workflow runs
main's copy of this file alone, so it imports nothing of the repository's.

    python scripts/sensitive_files.py

with ``GH_TOKEN``, ``STATUS_TOKEN`` (posts the verdict), ``REPO``,
``HEAD_REPO`` (owner/name), ``PR``, ``SHA`` (the head commit), ``ACTION``,
``ACTOR`` and ``RUN_URL`` set.
"""

import json
import os
import re
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

CONTEXT = "Sensitive files"
LABEL = "maintainer-read"
TEMPLATE = "aegis/templates/copier-aegis-project/{{ project_slug }}/"

# CONTRIBUTING.md's "Things I always read myself": files that are what they are
# wherever they lie, by path (a template's from the project's root), in any
# case: a Mac's disk does not tell them apart.
GROUPS = {
    "the checks": r"^\.github/|baseline|queryspy|(^|/)conftest\.py|part_rules"
    r"|(^|[/_])patterns?(_\w+)?\.py"
    r"|^tests/.*test_(ci_|\w*(budget|workflow|weak|pattern|sensitive))",
    # A file here can take over another: make reads ``GNUmakefile`` first.
    "the project's own files": r"^(?!(README|CHANGELOG|LICENSE|CONTRIBUTING)\b)[^/]+$"
    r"|(^|/)\.git\w+$|^\.(?!github/|claude/|agents/)[^/]+/",
    "what an agent reads": r"(^|/)\.(claude|agents)/|(^|/)(CLAUDE|AGENTS)\.md|\.mcp\.json",
    "scripts and images": r"^scripts/|\.sh(\.jinja)?$|Dockerfile|docker-compose",
    "dependencies": r"(^|/)(pyproject\.toml|uv\.lock|package(-lock)?\.json|copier\.yml)",
    "migrations": r"alembic|migrat",
}
# The rest of that list, by where a file lives and never by a word in its name:
# a folder or a module (a template's from the project's root), whatever is put
# in it or split from it, and why it is read. The most specific one says.
PLACES = {
    "app/services/auth": "who can sign in, and what they may do",
    "app/services/auth/domains/orgs": "who is in an organization, and their role",
    "app/services/auth/domains/sessions": "signs people in and keeps them signed in",
    "app/services/auth/domains/users": "creates, deletes and restores accounts, "
    "and checks passwords",
    "app/services/change_queue": "nothing an agent proposes happens without a yes",
    "app/services/comms": "sends mail, texts and calls in the app's name",
    "app/services/comms/domains/inbound": "trusts what Resend and Twilio send in",
    "app/services/comms/domains/telephony": "sends texts and makes calls, which cost",
    "app/services/finance/adapters/providers": "connects to people's banks, and "
    "keeps the keys to them",
    "app/services/insights/deps": "whose projects a person sees",
    "app/services/mail/pull": "signs in to someone's mailbox",
    "app/services/meetings/deps": "whose meetings a person sees",
    "app/services/meetings/domains/bot/login": "keeps the bot's Google sign-in",
    "app/services/ops": "changes a domain's DNS records and its mail setup",
    "app/services/payment": "charges people",
    "app/services/payment/domains/base": "what every payment step starts from",
    "app/services/payment/domains/charges": "gives money back, and disputes",
    "app/services/payment/domains/notifications": "the mail a customer gets about "
    "their money",
    "app/services/payment/domains/subscriptions": "changes and cancels what a "
    "customer pays for",
    "app/services/payment/domains/webhooks": "believes what Stripe says was paid",
    "app/services/ai/domains/chat/chat_kit/run_code_guard": "what a script a model "
    "wrote may do",
    "app/services/shared/deps": "who is an admin, and whose rows a request sees",
    "app/services/shared/queries": "keeps a read to its owner's rows",
    "app/services/system/backup": "copies the whole database",
    "app/services/system/db_query": "runs the SQL somebody typed",
    "app/services/system/db_rows": "which tables' rows can be seen",
    "app/services/system/env_config": "writes the app's .env",
    "app/services/system/offsite": "sends the whole database off the server",
    "app/services/tracker/adapters": "changes issues on GitHub, with your token",
    "app/models/org": "who is in an organization, and their role",
    "app/models/refresh_token": "what keeps a person signed in",
    "app/models/user": "what an account is, admins included",
    "app/core/audit": "the record of who did what",
    "app/core/boot": "puts saved settings to work as the app starts",
    "app/core/client_session": "holds a signed-in person's cookie",
    "app/core/config": "every setting, and what an outside agent is given",
    "app/core/credential": "what counts as a key, and is never shown",
    "app/core/encryption": "encrypts what is kept secret",
    "app/core/exposure": "whether the app's source and data can be seen",
    "app/core/github": "the app's GitHub connection, and its token",
    "app/core/route_auth": "tells which routes ask who is calling",
    "app/core/safe_fetch": "keeps a fetched address off the private network",
    "app/core/saved_settings": "which settings can be changed while it runs",
    "app/core/secrets": "hands out the app's keys",
    "app/core/security": "hashes passwords and signs tokens",
    "app/core/settings_base": "keeps the app's keys out of its logs",
    "app/core/tokens": "makes and checks the tokens machines sign in with",
    "app/core/tools": "what a model may call, and what each call may do",
    "app/core/untrusted": "keeps an uploaded file from running as the app",
    "app/core/visitor": "whose conversations a visitor sees",
    "app/core/webhooks": "what is done when an outside system says something",
    "app/components/backend/api/auth": "the routes people sign in through",
    "app/components/backend/api/changes": "where a person says yes to a change",
    "app/components/backend/api/comms": "takes what Resend and Twilio send in",
    "app/components/backend/api/database": "reads the audit log, ends connections",
    "app/components/backend/api/deploy": "restarts what is running",
    "app/components/backend/api/deps": "who is calling a route",
    "app/components/backend/api/finance/connections": "links people's banks",
    "app/components/backend/api/mcp_tokens": "makes the tokens outside agents use",
    "app/components/backend/api/orgs": "changes who is in an organization",
    "app/components/backend/api/payment": "takes payments, and Stripe's webhooks",
    "app/components/backend/api/routing": "which routes are open, and to whom",
    "app/components/backend/api/runner": "hands work to a machine that runs it",
    "app/components/backend/api/secrets": "saves the app's keys",
    "app/components/backend/api/utils": "writes down what an admin did",
    "app/components/backend/api/webhooks": "takes what outside systems send in",
    "app/components/backend/middleware": "runs on every request",
    "app/components/backend/security": "keeps outsiders out: rate limits, human "
    "checks, the operator's pages",
    "app/components/backend/startup/finance_webhook_tunnel": "opens the app to the "
    "internet, for Plaid",
    "app/components/backend/startup/payment_webhook_forwarder": "runs Stripe's own "
    "command, and reads its key",
    "app/components/database/audit": "keeps the record of who did what",
    "app/components/deploy": "deploys, restarts and rolls back the app",
    "app/components/frontend/auth": "the dashboard's sign-in",
    "app/components/frontend/controls/auth": "the dashboard's sign-in form",
    "app/components/frontend/state/session_state": "who the dashboard is open for",
    "app/components/mcp": "what an outside agent can reach",
    "app/components/runner": "runs a coding agent on a person's machine",
    "app/components/secrets": "keeps the app's keys",
    "app/components/web_frontend/overseer_access": "who may open Overseer",
    "app/components/web_frontend/overseer_deploy_actions": "asks for a deploy",
    "app/components/web_frontend/routes/guest": "signs a guest in",
    "app/components/web_frontend/routes/mcp_connect": "lets an outside agent in",
    "app/components/web_frontend/routes/pages": "the sign-in pages, and which pages "
    "ask who is there",
    "app/components/web_frontend/routes/partials/changes": "where a person says yes "
    "to a change",
    "app/components/web_frontend/routes/partials/overseer_auth": "adds accounts",
    "app/components/web_frontend/routes/partials/overseer_database": "runs the SQL "
    "somebody typed",
    "app/components/web_frontend/routes/partials/overseer_deployments": "deploys, "
    "rolls back and changes DNS",
    "app/components/web_frontend/routes/partials/overseer_mcp": "makes the tokens "
    "outside agents use",
    "app/components/web_frontend/routes/partials/overseer_payment": "refunds, and "
    "cancels subscriptions",
    "app/components/web_frontend/routes/partials/overseer_secrets": "saves the "
    "app's keys",
    "app/components/web_frontend/static/js/auth": "the sign-in form's script",
    "app/components/web_frontend/templates/components/auth_macros": "the sign-in form",
    "app/components/web_frontend/templates/pages/auth": "the sign-in pages",
    "app/components/web_frontend/templates/pages/overseer/login": "Overseer's sign-in",
    "app/cli/auth": "makes accounts and admins",
    "app/cli/deploy_cli": "checks a restored backup",
    "app/cli/dns": "changes a domain's DNS records",
    "app/cli/mcp_tokens_cli": "makes the tokens outside agents use",
    "app/cli/payment": "refunds, and cancels subscriptions",
    "app/cli/secrets_cli": "saves the app's keys",
    "traefik": "what the internet can reach",
    "aegis/commands/deploy": "runs commands on a person's server",
    "aegis/commands/ingress": "turns on HTTPS",
    "aegis/core/deploy_protocol": "what the deploy agent agrees to run",
    "aegis/core/provision": "makes and destroys servers in a person's cloud",
    "aegis/templates/plugin_scaffold/.github": "how every plugin is published",
}
# The services and domains that are not: each has to be here or in ``PLACES``.
ORDINARY = {
    f"app/services/{service}{domain and '/domains/'}{domain}"
    for service, domains in {
        "ai": "chat evals llm spend voice",
        "backend": "",
        "blog": "posts transfer",
        "documents": "extraction",
        "finance": "detection investments ledger planning writes",
        "insights": "events goal_catalog goals metrics projects views",
        "load_test": "",
        "mail": "",
        "meetings": "accounts actions agents bot calendar changes labels moments"
        " notes pages people search series threads tracked",
        "rag": "",
        "research": "sources watches",
        "scheduler": "",
        "shared": "",
        "system": "",
        "tracker": "about agents changes sync",
    }.items()
    for domain in ["", *domains.split()]
} | {
    "app/services/payment/domains/catalog",
    "app/services/payment/domains/reporting",
}
RUNS = "new code that runs a command or reaches the network"
HIDDEN = "characters you cannot see"
UNSHOWN = "files GitHub shows no diff for"

# ponytail: a list of the usual ways, which a determined author can write
# around; reading the change is what finds those.
CALLS = re.compile(
    r"subprocess|os\.system|\bpopen|shell=True|(?<![.\w])(eval|exec|__import__)\("
    r"|importlib|builtins|pickle|marshal|b64decode"
    r"|httpx|aiohttp|urlopen|\brequests\.|socket\.|\bfetch\(|WebSocket\(|sendBeacon"
    r"|(src|href|action)=[\"']//"
    r"|https?://(?!(localhost|127\.0\.0\.1|example\.(com|org|test)|www\.w3\.org)"
    r"([:/\"'\s)]|$))",
    re.IGNORECASE,
)
INVISIBLE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"
)
PROSE = re.compile(r"^docs/.*\.md$|^CHANGELOG\.md$")
TESTS = re.compile(r"^tests/")
EMPTY = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # git's name for no content
# A label sooner than this after a push was clicked on the page before it.
READ_AFTER = timedelta(minutes=2)


def _name(at: str) -> str:
    """A place as a person says it: ``auth > users``."""
    parts = at.removeprefix("app/").split("/")
    if parts[0] in ("services", "components"):
        del parts[0]
    return " > ".join(part for part in parts if part != "domains")


REASONS = {_name(at): why for at, why in PLACES.items()}


def place(path: str) -> str | None:
    """The one of ``PLACES`` that ``path`` is in, the most specific."""
    path = path.lower().removeprefix(TEMPLATE)
    longest_first = sorted((-len(at), at) for at in PLACES.keys() | ORDINARY)
    for _, at in longest_first:
        if path.startswith(at) and path[len(at) : len(at) + 1] in ("", "/", ".", "_"):
            return at if at in PLACES else None
    return None


def found(files: list[dict[str, Any]]) -> dict[str, list[str]]:
    """What a person reads first among ``files``, by why."""
    held: dict[str, list[str]] = defaultdict(list)
    for file in files:
        for why in _reasons(file):
            held[why].append(file["filename"])
    return dict(held)


def _reasons(file: dict[str, Any]) -> list[str]:
    names = [file["filename"], file.get("previous_filename") or ""]
    paths = [name.removeprefix(TEMPLATE) for name in names if name]
    patch = file.get("patch")
    added = [line for line in (patch or "").split("\n") if line.startswith("+")]
    why = [
        group
        for group, pattern in GROUPS.items()
        if any(re.search(pattern, p, re.I) and not PROSE.search(p) for p in paths)
    ]
    why += dict.fromkeys(_name(at) for name in names if (at := place(name)))
    if any(INVISIBLE.search(line) for line in added):
        why.append(HIDDEN)
    if patch is None and file["status"] != "removed" and file.get("sha") != EMPTY:
        why.append(UNSHOWN)
    prose_or_test = PROSE.search(paths[0]) or TESTS.search(paths[0])
    if not prose_or_test and any(CALLS.search(line) for line in added):
        why.append(RUNS)
    return why


def _gh(path: str, *args: str, token: str | None = None) -> Any:
    run = subprocess.run(
        ["gh", "api", path, *args],
        env=os.environ | ({"GH_TOKEN": token} if token else {}),
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode:
        raise SystemExit(f"gh api {path}: {run.stderr.strip()}")
    return json.loads(run.stdout) if run.stdout.strip() else None


def _say(state: str, said: str) -> None:
    env = os.environ
    _gh(
        f"repos/{env['REPO']}/statuses/{env['SHA']}",
        *("-f", f"state={state}", "-f", f"context={CONTEXT}"),
        *("-f", f"description={said[:140]}", "-f", f"target_url={env['RUN_URL']}"),
        token=env["STATUS_TOKEN"],
    )
    print(f"**{state}**: {said}")


def _was_held() -> bool:
    """Whether this commit was already held long enough to have been read."""
    env = os.environ
    path = f"repos/{env['REPO']}/commits/{env['SHA']}/statuses?per_page=100"
    return any(
        datetime.now(UTC) - datetime.fromisoformat(said["created_at"]) > READ_AFTER
        for page in _gh(path, "--paginate", "--slurp")
        for said in page
        if said["context"] == CONTEXT and said["state"] == "failure"
    )


def main() -> None:
    env = os.environ
    pull = f"repos/{env['REPO']}/pulls/{env['PR']}"
    if env["HEAD_REPO"] == env["REPO"]:
        return _say("success", "A branch of this repository")
    if env["ACTION"] == "labeled" and _was_held():
        return _say("success", f"Read by {env['ACTOR']} at {env['SHA'][:7]}")

    # A run that dies on the way leaves this, and never no status at all: the
    # pull request's own job could then pass under this name.
    _say("pending", "Reading the list of files")
    pages = _gh(f"{pull}/files?per_page=100", "--paginate", "--slurp")
    files = [file for page in pages for file in page]
    now = _gh(pull)
    if now["head"]["sha"] != env["SHA"]:
        print("A newer commit is the head; its own run judges it.")
        return None

    held = found(files)
    if len(files) < now["changed_files"]:
        held[UNSHOWN] = [f"{now['changed_files'] - len(files)} more"]
    if not held:
        return _say("success", "Nothing a person has to read first")
    if LABEL in [label["name"] for label in now["labels"]]:
        _gh(f"repos/{env['REPO']}/issues/{env['PR']}/labels/{LABEL}", "-X", "DELETE")
    _say("failure", f"A maintainer reads these first: {', '.join(held)}")
    for why, names in held.items():
        print(f"\n{why}: {REASONS[why]}\n" if why in REASONS else f"\n{why}:\n")
        # A file's name is the stranger's text: shown as code, on one line.
        print(
            *(f"- `{ascii(name)[1:-1].replace('`', '')}`" for name in names), sep="\n"
        )
    return None


if __name__ == "__main__":
    main()
