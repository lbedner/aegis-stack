"""This repository's rules for an agent are one file, whichever agent reads it."""

from pathlib import Path

ROOT = Path(__file__).parents[2]
SKILLS = ROOT / ".claude/skills"


def test_claude_code_reads_the_same_rules() -> None:
    assert (ROOT / "CLAUDE.md").read_text().splitlines()[0] == "@AGENTS.md"


def test_every_skill_is_in_the_index() -> None:
    """Only Claude Code finds a skill by itself; another agent reads the list."""
    index = (ROOT / "AGENTS.md").read_text().partition("## Skills index")[2]
    there = {path.parent.name for path in SKILLS.glob("*/SKILL.md")}
    assert {name for name in there if f"`{name}`" not in index} == set()


def test_the_other_agents_folder_is_the_same_skills() -> None:
    """A link; where git cannot make one (Windows), a file holding its target."""
    link = ROOT / ".agents/skills"
    target = link.readlink().as_posix() if link.is_symlink() else link.read_text()
    assert (link.parent / target).resolve() == SKILLS
