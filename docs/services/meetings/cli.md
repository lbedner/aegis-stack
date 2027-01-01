# Meetings CLI Commands

**Part of the Generated Project CLI** - See [CLI Reference](../../cli-reference.md#service-clis) for complete overview.

## Command Overview

```bash
# Agents
my-app meetings login                    # Sign the bot's Google account in, once
my-app meetings login --agent work       # Sign in another agent (--name, --email)

# Meetings
my-app meetings join <link>              # Send the bot in and wait (--agent, --bot-name)
my-app meetings leave <id>               # Ask it to leave
my-app meetings list                     # Newest first (-n LIMIT)
my-app meetings show <id>                # Status, notes and transcript
my-app meetings search "<words>"         # Lines and notes with any of the words (-n LIMIT)
my-app meetings series [ID]              # The series, or one in full
my-app meetings tracked <id>             # What it proposed to the tracker (--again: sort it again)
my-app meetings look-over [ID...]        # Read calls over again for moments (--series, --all)

# Pages her card shows between answers
my-app meetings pages list               # The pages, and what each meeting and the default shows
my-app meetings pages add "Top bugs" -t "Login loops"   # Make a page (edit <id> --title, remove <id>)
my-app meetings pages add "Projects" -t "Top 5 projects?" --ask --every 600   # Her answer, asked again after 10 minutes
my-app meetings pages add "Bugs" --board bugs                                   # Open, new and closed bugs, from the tracker
my-app meetings pages add "Onboarding" --board steps                            # A bar per step, from figures sent to it
my-app meetings pages send 4 figures.json                                       # Send them (or pipe the JSON in)
my-app meetings pages preview 3                                                 # What her tile would draw for it now
my-app meetings pages show 1 2 -s 20     # The default shows these in turn (-m <id>: one meeting)
my-app meetings pages stop -m 7          # Meeting 7 shows none (no -m: no default)
my-app meetings pages reset -m 7         # Meeting 7 shows the default again

```

## The runner

The runner and its tokens are the [runner component](../../components/runner.md)'s: `my-app runner run` and `my-app runner token`.
