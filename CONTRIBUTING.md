# Contributing to Aegis Stack

Yes, you can use a coding agent. Yes, it's fine if that's how you do all of it. The checks decide what gets in, not how you wrote it.

## Pick something

Start with an open issue. These labels are the best places to look:

- [`good first issue`](https://github.com/lbedner/aegis-stack/labels/good%20first%20issue): small, and you don't need to know the codebase
- [`agent-ready`](https://github.com/lbedner/aegis-stack/labels/agent-ready): everything your agent needs is in the issue

Leave a comment saying you're on it, so two people don't build the same thing. One issue at a time, please.

Found something that isn't an issue yet? Open one first. If it's a security hole, [tell me privately](SECURITY.md) instead.

## Set up

You need [uv](https://docs.astral.sh/uv/) and `make`. Fork the repository, then:

```bash
git clone https://github.com/<you>/aegis-stack.git
cd aegis-stack
make install
```

## Make the change

1. Write a test that fails.
2. Fix it.
3. Run the quick checks, which take seconds, and the tests for what you touched:

```bash
make fix
make lint typecheck
uv run pytest tests/path/to/your_test.py
```

`make check` runs everything. It's thousands of tests and can take a long time on a laptop, so it's fine to let CI do that part.

### If it's in the templates

It probably is. `aegis/` is the command line tool, and everything a generated app contains lives in `aegis/templates/copier-aegis-project/{{ project_slug }}/`. Those tests run inside a generated app, so make one with the parts your issue is about:

```bash
uv run aegis init try-it --dev --output-dir .. --no-interactive --yes \
  --services finance --components database,scheduler
cd ../try-it
uv run pytest tests/services/test_finance_transfers.py
```

`--dev` builds it from your working copy, so you don't have to commit first. Add `--force` to build it again.

You can work in the generated app too, just copy what you changed back to the template. The template is the part that ships.

## If you use an agent

The skills I use are in `.claude/skills/`. Claude Code picks them up on its own. With the [GitHub CLI](https://cli.github.com) signed in, try:

```
/execute-issue https://github.com/lbedner/aegis-stack/issues/1234
```

Using Codex or another agent? The rules are in `AGENTS.md`, and the same skills are in `.agents/skills/`. If yours doesn't pick them up, tell it to read `AGENTS.md` first.

Before you open the pull request, have it do a dry run:

```
/dry
```

Agents love writing a helper that's already three folders away. This one reads your change, finds what's there twice, and fixes it. `/execute-issue` does it for you. Not using Claude Code? Say "follow `.claude/skills/dry/SKILL.md`".

Read what it wrote before you open the pull request. You don't have to be an expert, but if I ask a question, a person should answer.

## Open the pull request

- One issue per pull request, with `Fixes #1234` in the description
- A few lines on what changed and how you tested it
- Under "Changelog", one line on what someone using Aegis will notice, or "none". It goes into `CHANGELOG.md` at the next release, so leave that file alone and it can't conflict with anyone else's.
- If something didn't work or you're not sure, say so. That's helpful, not a problem.

If it's your first one, GitHub waits for me to approve the checks, so nothing will happen right away. That's normal.

CI also lists any function you added that's a copy of one we have. It's a heads-up and never blocks you.

One of the checks is called Illiana. She reads your change against the rules every generated app follows. She can't comment on a pull request from a fork, so if she's red, open the check to see what she found.

I may push a small fix onto your branch instead of asking for another round. You keep the credit.

## Things I always read myself

Passing checks aren't enough for these:

- The checks themselves: CI workflows, baselines, and the tests that guard the rest
- Scripts, and what an agent reads: `.claude/`, `AGENTS.md` and `CLAUDE.md`
- Code that decides who gets in and what they can see: sign-in, admins, and what an outside agent can reach
- Code that holds keys, moves money, sends messages, or deploys
- New dependencies
- Database migrations

If you touch one of them, a check called **Sensitive files** goes red and stays red until I've read it. Open it to see which part of the code it is and why I read it. You didn't break anything. It looks again each time you push. New code in a template that runs a command or calls the network gets the same treatment.

Please don't edit a baseline or loosen a check just to get to green. If a check looks wrong, tell me.

## Please don't

- Send a big refactor or a new feature without an issue
- Put several issues in one pull request

Want to take Aegis somewhere of your own? Write a plugin. `aegis plugins create` starts one, and you don't need my permission.

## Thank you

You'll be named in the release notes. And if you tell me how you found the project, you'll make my day.
