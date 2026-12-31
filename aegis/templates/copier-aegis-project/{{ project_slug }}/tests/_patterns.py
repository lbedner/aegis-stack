"""A finding to check or write up, and the rules a patterns report breaks."""

from typing import Any

from app.services.system.pattern_findings import Finding
from app.services.system.patterns import Report


def finding(*evidence: str, **said: Any) -> Finding:
    """An error of the notes service at these ``path:line`` places, but for
    what is ``said`` of it."""
    return Finding(
        **{
            "check": "parts.reads-in-queries",
            "subject": "service:notes",
            "severity": "error",
            "title": "Reads live in queries",
            "why": "One place, batched.",
            "evidence": evidence,
            "action": "Move the read into queries.py.",
            "fingerprint": "f",
            **said,
        }
    )


def broken(report: Report) -> dict[str, list[str]]:
    """Each rule's key, and what breaks it."""
    return {rule.key: [i.label for i in rule.violations] for rule in report.rules}
