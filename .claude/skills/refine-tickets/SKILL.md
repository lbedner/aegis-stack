---
name: refine-tickets
description: Use when refining the open tickets on this repository ("refine the backlog", "go through the tickets", "what can be worked on in parallel"). Covers closing what is done or unwanted, fixing stale tickets, and labelling each with the lanes (parts of the stack) its fix would change.
---

# Refine tickets

Two passes over the open tickets: clean them up, then say which lane each is
in, so tickets in different lanes can be built side by side in their own
worktrees.

## When to use

Use to tidy open tickets, or to find work that can run in parallel.

Do NOT use to write a new ticket (`file-issue`) or to build one
(`execute-issue`).

## Files that change

None. Only tickets and their labels on GitHub change, and only once the
proposal is approved.

## Procedure

1. Read every open ticket with the pull requests tied to it:
   `gh issue list --state open --limit 500 --json number,title,body,labels,milestone,closedByPullRequestsReferences`.
2. Decide for each, from the code and the merged pull requests rather than the
   title: done, no longer wanted, stale, misplaced, or still right. Propose a
   change only where there is evidence for it:
   - close as completed when merged work finished it, as not planned when it
     is no longer wanted;
   - a new title or body when the text no longer says what is left;
   - another milestone when it belongs elsewhere;
   - a comment for what changed, or a blocker its text names but does not list.
3. Give each ticket that stays open its lanes. Name the files its fix would
   change, then ask the twin from a generated app:
   `uv run python -m app.cli.main patterns touches <app paths>`.
   - The lane is the base part: `component:scheduler` is `lane:scheduler`,
     `service:meetings.bot` is `lane:meetings`. Ignore "Depended on by".
   - Several parts, several labels.
   - A file in no part (`app/core`, the `aegis` CLI, Copier, shared Overseer
     pieces) adds `lane:shared`.
   - Go one level deeper (`lane:meetings.bot`) only for a lane too crowded to
     work in parallel.
4. Show one table: ticket, proposed change and its evidence, lanes. Wait for
   approval.
5. Apply what was approved with `gh issue close|edit|comment`. Create a missing
   label first: `gh label create lane:<part> --force`.
6. Report what can run side by side: one ticket per lane, none of them sharing
   a lane, and `lane:shared` tickets on their own.

## Gates

- Every open ticket is either proposed for a change or has at least one
  `lane:` label.

## Pitfalls

- A lane guessed from a title is wrong when the fix is in shared code, so name
  the files first.
- A generated app knows only the parts it was built with, so for any other
  part use the manifest in `aegis/core/components.py` or
  `aegis/core/services.py` that lists the file.
- Changing a ticket is visible to others, so nothing is applied before step 4.
