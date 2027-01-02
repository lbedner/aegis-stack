"""Verify make, poe, and health CLI commands in generated project templates and docs."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_ROOT = (
    REPO_ROOT / "aegis" / "templates" / "copier-aegis-project" / "{{ project_slug }}"
)

FENCED_CODE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.S)
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
MAKE_CMD_RE = re.compile(r"(?:^|[;&|]\s*|#\s*Or manually:\s*)make\s+([a-zA-Z0-9_-]+)\b")
POE_CMD_RE = re.compile(r"\buv\s+run\s+poe\s+([a-zA-Z0-9][a-zA-Z0-9_-]*)\b")
BAD_HEALTH_CMD_RE = re.compile(
    r"(?:\{\{\s*project_slug\s*\}\}|my-app)\s+health\s+(?:check|quick|detailed)\b"
)


def _makefile_targets() -> set[str]:
    text = (TEMPLATE_ROOT / "Makefile.jinja").read_text(encoding="utf-8")
    # Strip Jinja control tags so targets like `{% endif %}check:` are recognized.
    stripped = re.sub(r"\{%.*?%\}", "", text)
    return set(re.findall(r"^([a-zA-Z0-9_-]+):", stripped, re.M))


def _poe_tasks() -> set[str]:
    text = (TEMPLATE_ROOT / "pyproject.toml.jinja").read_text(encoding="utf-8")
    return set(re.findall(r"^\[tool\.poe\.tasks\.([a-zA-Z0-9_-]+)\]", text, re.M))


def _template_doc_files() -> list[Path]:
    return [
        TEMPLATE_ROOT / "README.md.jinja",
        *sorted((TEMPLATE_ROOT / "docs").rglob("*.md.jinja")),
    ]


def _extract_command_snippets(markdown: str) -> list[str]:
    snippets: list[str] = []
    for block in FENCED_CODE_RE.findall(markdown):
        snippets.extend(block.splitlines())
    for inline in INLINE_CODE_RE.findall(markdown):
        snippets.append(inline)
    return snippets


def test_generated_docs_make_targets_exist_in_makefile() -> None:
    targets = _makefile_targets()
    missing: list[str] = []

    for doc_path in _template_doc_files():
        text = doc_path.read_text(encoding="utf-8")
        for snippet in _extract_command_snippets(text):
            for match in MAKE_CMD_RE.finditer(snippet):
                target = match.group(1)
                if target not in targets:
                    missing.append(
                        f"{doc_path.relative_to(TEMPLATE_ROOT)}: make {target}"
                    )

    assert not missing, f"Unknown make targets referenced in template docs: {missing}"


def test_generated_docs_poe_tasks_exist_in_pyproject() -> None:
    tasks = _poe_tasks()
    missing: list[str] = []

    for doc_path in _template_doc_files():
        text = doc_path.read_text(encoding="utf-8")
        for snippet in _extract_command_snippets(text):
            for match in POE_CMD_RE.finditer(snippet):
                task = match.group(1)
                if task not in tasks:
                    missing.append(
                        f"{doc_path.relative_to(TEMPLATE_ROOT)}: uv run poe {task}"
                    )

    assert not missing, f"Unknown poe tasks referenced in template docs: {missing}"


def test_docs_use_valid_health_subcommands() -> None:
    doc_paths = [
        *_template_doc_files(),
        REPO_ROOT / "docs" / "components" / "scheduler" / "cli.md",
        REPO_ROOT / "docs" / "components" / "scheduler" / "persistence.md",
    ]
    bad_refs: list[str] = []

    for doc_path in doc_paths:
        text = doc_path.read_text(encoding="utf-8")
        for match in BAD_HEALTH_CMD_RE.finditer(text):
            bad_refs.append(f"{doc_path.relative_to(REPO_ROOT)}: {match.group(0)}")

    assert not bad_refs, (
        f"Deprecated or nonexistent health CLI commands found: {bad_refs}"
    )
