---
name: file-issue
description: Use when filing a GitHub issue for a bug or gap found in this repo (while testing, reviewing a PR, or working another ticket). Covers the title, the sections, the evidence, and the "Expected" list that lets someone who was not in the session, or their agent, fix it in one PR.
---

# File issue

Write a ticket a stranger can fix. The reader was not in the session that
found the problem: they have the repo, the ticket, and often a coding agent.
Tickets written this way have been picked up by outside contributors and fixed
correctly on the first PR (#2269 by #2270, #2273 by #2281, #2284 by #2296,
#2283 by #2298); read one of those tickets before writing your first.

`execute-issue` is the other end: it runs a ticket. This skill writes one.

## When to use

Use when a bug or gap turns up that is not part of the work in hand: while
testing, while reviewing someone's PR, or as a follow-up to a merged fix.

Do NOT use for a task planned for an agent to execute end to end (a new
service, a release); that is the agent-task template,
`.github/ISSUE_TEMPLATE/agent-task.yml`. Do NOT file a ticket for something
the current PR needs: fix it in that PR.

## Files that change

None. The ticket is created with `gh issue create --repo lbedner/aegis-stack`.
`.github/ISSUE_TEMPLATE/bug-report.yml` offers the same sections to someone
filing by hand; a change to the sections here is made there too.

## Procedure

1. **Confirm it in the code first.** Find the line that causes it and read the
   path end to end. A ticket states a mechanism, not a guess. Search the open
   issues for a ticket that already covers it and add to that one instead.

2. **Title: the wrong behaviour as a fact, with its cause where known.** Not a
   task and not a fix.

   - `make footprint understates the webserver: its entrypoint does not import the app`
   - `CLI model commands run on .env's model, not the selection in force`

3. **`## What happens`**: what the user does and what comes back, then why.
   Name the real command, file, function and setting in backticks
   (`app/cli/ai/chat.py` builds `AIService(settings)`), so the reader opens the
   file instead of searching for it. Say how it was found and link the ticket
   or PR it came out of.

4. **Evidence**: whichever proves it in the least space.

   - `## Reproduce`: numbered steps a reader can run, with placeholder values
     (`AI_MODEL=A`, `llm use B`), never a machine's real ones.
   - Measured numbers in a small table, with the row that should have been
     the answer beside the row that was.

5. **`## Expected`**: one line per outcome, each checkable. This list is what
   the PR gets built against, so it carries everything the fix must include:

   - The behaviour, stated as the user sees it.
   - Where the fix belongs, when the codebase has a home for it: "five sites
     build `AIService(settings)`; the fix belongs where they all pass through,
     not in each", "one helper should cover both, not a second copy". This is
     how a contributor learns the standard without reading it.
   - The test that proves it ("a test that the default targets follow it").
   - The changelog line, in these words: "A line under "Changelog" in the
     pull request's description." (`CHANGELOG.md` itself is written at the
     release), or "No changelog line is needed." Any docs line, by name.

6. **Say what was verified and what was not.** "Confirmed by calling
   `resolve_service_dependencies` directly, not through the CLI end to end."
   A second suspicion goes under its own line as "possibly related,
   unverified", so nobody builds on it as fact.

7. **A follow-up opens with its history**: "Follow-up to #2273 (fixed for most
   commands by #2281)", then `## What is left` in place of `## What happens`.

8. **Label it** (`bug`, plus the area: `cli`, `ai`, `worker`, ...) and keep it
   to one PR's worth. Two unrelated problems are two tickets.

## Gates

Read the ticket as someone who has only the repo, and check:

- Every file, function and command named exists under that name on `main`.
- Each "Expected" line can be answered yes or no from a diff.
- Nothing in it needs the session, a private stack, or a person to explain it.

## Pitfalls

- An aside is not a requirement: #2273 noted `--no-stream` under "Also seen"
  and the fix skipped it; restated as its own line in #2284 it was fixed. What
  must be done goes in "Expected".
- A ticket that names a file that has moved sends the fix to a false premise,
  because the reader trusts the path; check the names against `main`, not a
  feature branch.
- A suggested fix written as certain gets implemented as written, right or
  not; give the constraint (where it belongs, what it must cover) and mark a
  concrete approach as "Suggested".
- Left-out changelog and docs lines stay left out, because a contributor
  cannot know the house rule: #2281 merged with no changelog entry until
  #2284 asked for one.
- Real model names, hostnames, paths or figures from a private stack do not
  belong in a public ticket; use placeholders unless the value is the bug.
- Plain ASCII, no em-dashes, no emojis: the same copy rules as the docs.
