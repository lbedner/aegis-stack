# Tests

Overseer > Tests lists the project's own tests by the part of the app each one
covers, and shows which are worth another look. The tests are read from their
source, never run.

A test belongs to the one service (else the one component) whose code it
imports, the same rule [Code](code.md#narrowing-the-tree) narrows its tree by.
One that imports several, or only shared code, is listed under **No one part**.
The part with the most weak tests comes first.

Open a part to see its weak tests by what is wrong, with what to do about it and
a link to each one's line in Code:

| A weak test | For example |
|---|---|
| Passes on success or failure | `status_code in [200, 503]` |
| Makes the same call as another test | One test per field of the same answer |
| Differs from other tests only in its values | Three tests that are one `parametrize` table |
| Reads back what it was given | `Plan(name="big").name == "big"` |
| Accepts any of several words | `"error" in out or "failed" in out` |
| Repeats a constant's value | `LIMIT == 50` |
| Mocks Redis | Where the shared fake would keep the data |

A part also opens to its test classes that take their tests from a base class,
such as a route whose facts alone are written down (`Creates`): each base with
the tests it hands on, and a link to each class. Every one of those tests is in
the counts, under the class that runs it.

The weak tests are advice: nothing fails on them. The same findings are in the shell with
`<project> patterns check`, which lists only the ones not in
`.patterns-baseline.json`.

## Asked by an agent

Illiana, and any assistant connected over [MCP](../components/mcp.md), reads the
same findings with the tools they already have:

| Question | Call |
|---|---|
| Which parts have the weakest tests? | `aggregate(name="system.tests")`: files, tests and weak tests by part |
| Which tests of this part, and what to do? | `ontology(node="service:ai")`: under `tests`, each fault with why, what to do and its lines by file |

From a shell, `<project> ontology node service:ai` prints the second. A part's
tests are an admin's to read, as its findings are.
