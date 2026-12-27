# Patterns

Overseer > Patterns is how this app is built, for a person or an agent to read
before building something new.

**Backend.** Each pattern (a route; a worker task, with the worker) is one
definition: the steps of its diagram, how to find its instances, and its rules,
each with the reason behind it and what is exempt. The page lists every
instance found in the running app and where one breaks a rule. Instances are
found, never listed by hand, so the page cannot drift from the code. A test
holds the enforced rules at zero violations, and the same report is what an
agent reads.

A route that creates something (a `POST` that answers `201`) must have a test
class that inherits [`Creates`](tests.md) for its path. `patterns check --strict`
refuses a new one without, and a pull request that adds one is blocked once
[Illiana may block](../services/ai/illiana.md#pull-request-review). The ones
already there are known debt.

**Query** holds a read of a table that keeps its deleted rows (one that
inherits `SoftDeletes`) to starting from `live(Table, owner_user_id)`, or
taking `live_filters(Table, owner_user_id)` for a column or a total: deleted
rows and other owners' are left out, and `with_deleted=True` asks for the
deleted. It is gated the same way.

**Session** (with a database) holds an async function that waits on something outside
it (a model, a payment provider, an email, a bucket) to having no transaction
open while it waits: `await release_lock(session)` after its last query, or a
commit. The query and the wait can be in different functions; calls are followed
from one to the next, and the function whose query is still open is the one
flagged, at the line it waits on. An object with no type hint is not followed, nor
work started as a task.
It is gated the same way.

![Overseer > Patterns: the Route pattern's steps, how many routes follow each, and its rules](../images/overseer/patterns.png)

**Frontend.** The shared macros every page is built from (layout, feedback,
forms, tables), each rendered live with how to call it. A new page reuses
these rather than drawing its own.

The service standard itself (a facade, reads in `queries.py`, a health check)
is checked from the shell and in CI with `patterns check`, and its findings
are marked on the [map](map.md#the-map).
