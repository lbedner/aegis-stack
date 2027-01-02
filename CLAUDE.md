@AGENTS.md

# The maintainer's own machine

These are for the maintainer's checkout. In anyone else's, skip the rest of this
file.

## Dual-write: templates AND the live my-app
There is always a live `my-app` instance running that the user drives (docker,
hot-reloading a bind-mounted source tree). Every code change must land in BOTH
the template AND that live my-app in the same session, so the user sees it on
reload. The live tree is whatever is bind-mounted into the running
`my-app-webserver-1` container, NOT necessarily the top-level `my-app/`:
confirm the path with `docker inspect my-app-webserver-1 --format '{{ "{{" }}range
.Mounts{{ "}}" }}{{ "{{" }}.Source{{ "}}" }} -> {{ "{{" }}.Destination{{ "}}" }}{{ "{{" }}end{{ "}}" }}'` before
editing (accidental `aegis init` nesting has produced `my-app/my-app/my-app`).
`.py` files render identically across finance stacks so copy them; `.jinja`
files are stack-specific so edit surgically. See memory
`project-my-app-disposable`.

## Don't narrate self-caught-and-fixed issues
If a mistake (lint slip, wrong approach, even a real bug) is found and fully
fixed within the same turn, before the user ever saw or acted on the bad
outcome, fix it silently and say nothing about it - not in the summary, not
as a closing "worth being straight about" aside. Severity does not matter;
exposure does. Only report: issues that already reached a prior turn's
output (the user saw/relied on the wrong thing), and anything still
unverified that the user needs to check themselves. This is deliberate -
the user wants minimal context, not a transparency log.
