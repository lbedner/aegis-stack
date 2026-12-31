---
name: refine-tickets
description: Use when refining the open tickets on this repository ("refine the backlog", "go through the tickets", "what can be worked on in parallel"). Covers closing what is done or unwanted, fixing stale tickets, cutting big ones into one-PR pieces, putting every ticket in a milestone, labelling each with the lanes (parts of the stack) its fix would change, and marking the ones an outside contributor or their agent can pick up.
---

# Refine tickets

Three passes over the open tickets: clean them up, say which lane each is in,
so tickets in different lanes can be built side by side in their own worktrees,
then mark the ones a stranger can take. `CONTRIBUTING.md` sends people to those
labels, so an empty one is a dead end.

## When to use

Use to tidy open tickets, or to find work that can run in parallel.

Do NOT use to write a new ticket (`file-issue`) or to build one
(`execute-issue`).

## Files that change

None. Only tickets, their labels and milestones on GitHub change, and only once
the proposal is approved.

## Procedure

1. Read every open ticket with the pull requests tied to it:
   `gh issue list --state open --limit 500 --json number,title,body,labels,milestone,closedByPullRequestsReferences`.
2. Decide for each, from the code and the merged pull requests rather than the
   title: done, no longer wanted, stale, misplaced, or still right. Propose a
   change only where there is evidence for it:
   - close as completed when merged work finished it, as not planned when it
     is no longer wanted;
   - a new title or body when the text no longer says what is left;
   - a milestone when it has none, or another when it belongs elsewhere: the
     open one whose description covers it, or a proposed new one, with its
     one-line description, when none does;
   - pieces, when it is too big for one pull request: each a ticket of its own
     (`file-issue`), linked from the parent under `## Split out`, in the
     parent's milestone, with the parent kept for what is left;
   - the question with its options, when only a decision holds it up; the
     answer goes in the body;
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
4. Mark who can take each ticket that stays open. The labels add up, and most
   tickets get none:
   - `agent-ready`: the ticket alone is enough to build from. It says what is
     wrong or wanted, has a list each line of which is checkable, names files
     that exist on `main`, and leaves no decision open.
   - `good first issue`: `agent-ready`, one small pull request, no knowledge of
     the rest of the codebase needed, and nothing `CONTRIBUTING.md` lists under
     "Things I always read myself".
   - None of them on a tracker, a ticket that waits on another, one somebody
     has claimed in a comment, or one that needs a private repo or stack.
   - Take a label off when it no longer holds. A ticket one edit short of
     `agent-ready` gets that edit proposed in step 2's terms.
   - `agent` is not one of these: it is for tickets about agents.
5. Show one table: ticket, proposed change and its evidence, milestone, lanes,
   who can take it. Say how many open tickets each of the two labels would have.
   Wait for approval.
6. Apply what was approved with `gh issue close|edit|comment`, and file the
   pieces as `file-issue` says. First create a missing label
   (`gh label create <label> --force`) or an approved new milestone
   (`gh api repos/{owner}/{repo}/milestones -f title=... -f description=...`).
7. Report what can run side by side: one ticket per lane, none of them sharing
   a lane, and `lane:shared` tickets on their own.

## Gates

- Every open ticket is either proposed for a change or has at least one
  `lane:` label.
- Every open ticket has a milestone:
  `gh issue list --search "no:milestone"` is empty.
- `good first issue` and `agent-ready` each have open tickets, or the report
  says why one is empty.

## Pitfalls

- A lane guessed from a title is wrong when the fix is in shared code, so name
  the files first.
- A generated app knows only the parts it was built with, so for any other
  part use the manifest in `aegis/core/components.py` or
  `aegis/core/services.py` that lists the file.
- A ticket labelled from its title sends a stranger to build something already
  done or already decided against, so check it against `main` first.
- Changing a ticket is visible to others, so nothing is applied before step 5
  is approved.
