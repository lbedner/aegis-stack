"""A finding said to GitHub Actions: a workflow command, which GitHub shows
on the pull request's line. Standard library only (``scripts/weak_tests.py``
in Aegis's repository writes them too)."""


def workflow_command(level: str, path: str, line: int, title: str, said: str) -> str:
    """``level`` is ``error`` or ``warning``. The message starts with where:
    the log shows only the message for each past GitHub's first ten."""
    where = f"file={_escape(path, True)},line={line},title={_escape(title, True)}"
    return f"::{level} {where}::" + _escape(f"{path}:{line} {said}")


def _escape(value: str, prop: bool = False) -> str:
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return value.replace(":", "%3A").replace(",", "%2C") if prop else value
