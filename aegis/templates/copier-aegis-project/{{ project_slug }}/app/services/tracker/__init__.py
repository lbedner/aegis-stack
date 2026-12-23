"""Tracker: work tracked anywhere, kept in one shape.

The milestones and items (issues, tickets, epics) of each place work is
tracked, a source, kept in this app's tables, so a read never waits on
GitHub and looks the same whatever it came from. A provider
(``adapters``) says how one kind of place is read; keeping what it returns
(``domains.sync``) and reading it back are this service's.
"""
