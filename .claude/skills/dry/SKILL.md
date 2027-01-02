---
name: dry
description: Use when a code change is built and before its pull request is opened ("do a dry run", "dry code run"). Reads the branch's diff from four angles (reuse, simplification, efficiency, altitude) for anything written a second time or in the wrong place, and fixes it.
---

# Dry

Each thing has one home, so that changing it cannot miss a second copy. An
agent writes a second copy easily: it builds what the ticket asks without
knowing the helper three folders away. This skill looks for that before a
person has to.

## When to use

Use once a code change works and its tests pass, before offering to commit it or
open its pull request, and again on what a later fix changed.

Do NOT use for a change to prose alone, or to go looking for duplicates the
branch did not add: file those with the `file-issue` skill.

## Files that change

Only what the branch already touches, plus the one home a second copy is
folded into.

## Procedure

1. Save the branch's diff against the main repository, files not yet
   committed included, and list the functions it copies outright:

   ```bash
   git add -N .
   git fetch -q https://github.com/lbedner/aegis-stack main
   base=$(git merge-base HEAD FETCH_HEAD)
   diff=$(mktemp)
   git diff "$base" > "$diff"
   echo "base: $base  diff: $diff"
   uv run python scripts/copied_functions.py --since "$base"
   ```

   Keep the two it prints: a later command may not know `$base`.

2. Read the diff once per angle. If your agent can start others, give each
   angle its own, all at once: read only, with the path of the diff, two lines
   on what the change does, and what is already settled. If it cannot, take the
   angles one at a time.

   - **Reuse**: new code that does what the repository already does. Search the
     shared modules, macros, test helpers and fixtures, and name the one home.
     A second copy inside the diff counts.
   - **Simplification**: state nobody reads, near-identical branches, a wrapper
     that adds nothing, a comment that repeats the code. Name the simpler form.
   - **Efficiency**: a query in a loop, the same file or read done twice. Name
     the cheaper way.
   - **Altitude**: a fix at the wrong depth, such as a special case in one
     caller for what every caller goes through. Name the place they all pass.

3. Check each finding against the code, since a reviewer can be wrong, and fix
   the real ones. A bug found on the way gets a failing test first. Leave one
   alone only when fixing it would change what was asked for or reach well
   outside the diff, and say so in the pull request.

## Gates

- `make lint typecheck`, and the tests of every file touched, pass again.
- `uv run python scripts/copied_functions.py --since <base>` lists nothing, or the pull
  request says why each one stays.

## Pitfalls

- Two things that look alike today but change for different reasons are not
  duplicates; folding them together makes the next change to one break the
  other.
- A helper made for one caller is not reuse, it is one more thing to read;
  prefer the code that exists, then no new code, and only then a shared one.
- A generated app's code and this repository's (`aegis/`) ship apart: an app
  cannot import from `aegis`, so a pair across that line can be right.
- The script sees only code that is the same but for its names, so an empty
  list does not stand in for step 2.
