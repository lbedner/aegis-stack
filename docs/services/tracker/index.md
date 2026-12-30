# Tracker Service

Work tracked elsewhere, kept in the app's own tables: each GitHub repo's milestones, issues and pull requests, in one shape. A page, an agent or an API call reads them at once, and never waits on GitHub.

!!! info "Quick Start"
    ```bash
    aegis init my-app --services tracker --components database,scheduler
    cd my-app
    # .env: TRACKER_GITHUB_TOKEN=github_pat_...
    my-app tracker add owner/repo
    my-app tracker sync
    my-app tracker items --state open --label bug
    ```

    The tracker requires the `database` component. With the `scheduler`, every source is read again every 15 minutes; without it, a source syncs when you ask. Add a [webhook](#as-it-happens) and it is read as soon as something changes, with either.

## What You Get

- **Sources** - each place work is tracked, a GitHub repo. Add one in Overseer, over the API or with `tracker add`, or name them in `TRACKER_GITHUB_REPOS`.
- **Milestones** - title, state, due date, and GitHub's own open and closed counts. One deleted on GitHub is removed here.
- **Items** - each issue with its body, state, labels, assignees, milestone and parent. Pull requests are kept too, marked in `extra`, and listed only when asked for.
- **Only what changed** - the first sync takes everything; after it, each asks only for what changed since, and an unchanged repo costs a call or two. A very large repo is taken in over several syncs, each carrying on from the last, and a read that fails partway keeps what it read.
- **Changes, once approved** - an item opened, moved, commented on or closed, or a milestone opened or edited, made on GitHub itself and only after someone approves it ([below](#changing-whats-tracked)).
- **The last good copy** - a sync that fails loses nothing already kept, and says why in the source's `error`, which Overseer, `tracker sources`, the API and the service's health show.

## Reading GitHub

Either way is enough, and each source uses the first it has:

1. **A connected GitHub account.** With `auth[oauth]` and the `secrets` component, a signed-in person opens `/api/v1/auth/oauth/github/connect`. It is separate from signing in with GitHub, which keeps no token. A source is read as whoever added it, until they disconnect or their account here is disabled.
2. **A pasted token**, `TRACKER_GITHUB_TOKEN`, in `.env` or the secrets store: a fine-grained token with read-only Issues and Metadata. To make changes too, give it read and write on Issues.

Disconnecting (`DELETE /api/v1/auth/oauth/github/connection`) goes back to the pasted token.

!!! warning "Private repos through a connected account"
    Connecting asks for no more than sign-in does, which reads public repos. For private ones add `?private=1`: GitHub's only scope that reads them, `repo`, can also write to them. The tracker writes only what someone approves. A fine-grained token is the narrower choice.

## As It Happens

A repo's webhook has it read again within seconds of an issue, milestone or pull request changing there. [Set one up](../../components/backend/webhooks.md#github), with those three events ticked. The event only says something changed: what is kept is read from GitHub, as in any other sync.

- A source is never read twice at once. Asked while it is being read, by an event, the schedule or a person, it is read once more after.
- An open Tracker page in Overseer shows a sync as it lands.
- The 15-minute sync stays, for an event that never came.

## Changing What's Tracked

The tracker hooks into the system you already use, so a change is made there: a new item in a GitHub repo is a GitHub issue, never a copy kept here. Six changes can be proposed:

| Change type | What it does | On GitHub |
|---|---|---|
| `tracker.create_item` | Opens an item, in a milestone or none | A new issue |
| `tracker.close_item` | Closes an item whose work is done | The issue closed as completed |
| `tracker.create_milestone` | Opens a milestone, an epic for items to go under | A new milestone |
| `tracker.move_item` | Puts an item in another milestone, or out of any | The issue's milestone |
| `tracker.update_milestone` | Changes a milestone's title, description or due date | The milestone |
| `tracker.comment` | Comments on an item | A comment on the issue |

Each is a card on the approval queue, whoever proposed it, and shows all of what will be sent. Nothing leaves the app until it is approved: by an admin where people sign in, and only on the local dev build where no one does. Then it is made with the token the source is read with, the card says where it is, and the tracker shows it without waiting for the next sync. One GitHub refuses stays on its card, with why. Where GitHub never said whether a change was made, the card says to look there first, so nothing is made twice.

- **In Overseer** - **New item** on the Items page (with several sources, pick one first), **New milestone** on the Milestones page, **Edit** on an opened milestone, **Comment**, **Move** and **Close** on an opened item. Each shows its card to approve there and then; left alone, it waits on the Overview.
- **In the terminal** - `tracker new`, `move`, `close`, `new-milestone`, `edit-milestone` and `comment` show the card and ask; `--yes` makes it without asking, and `--due ''` or `--description ''` takes one off a milestone. `changes list`, `show`, `approve` and `reject` are for cards someone else proposed.
- **Over the API** - `POST /api/v1/changes` with the change type and its payload, then `POST /api/v1/changes/{id}/approve`.
- **By an agent** - the default agent proposes with `tracker_change`, and cannot approve.
- **By a meeting** - with the [meetings service](../meetings/notes.md#tracked-work), what was said in a call is proposed as milestones and items, each card with the lines it came from.

An item can be proposed under a milestone that is itself waiting: it names it by title (`new_milestone`), and its card says to approve the milestone first. Where the milestone is turned down, the item goes under none. A title nobody proposed, and no milestone has, is refused.

## In Overseer

With the `htmx` component, **Services > Tracker** has three pages:

- **Overview** - what the tracker holds, and each source with its last sync and, where that failed, why. Add a repo here, and sync or remove one from its options menu. Changes waiting for your approval are listed under them. A repo named in `TRACKER_GITHUB_REPOS` is removed there instead.
- **Milestones** - how far along each is, by GitHub's own counts, and when it is due. Opening one lists its items.
- **Items** - searched by title and text, and narrowed by state and source. Pull requests are left out until ticked. An item opens beside the list, with its body as it was typed, and has its own link.

## Agents

With the AI service on a database, the default agent reads the tracker with one tool,
`tracker`, and is told when to by the **Tracker** context module, edited like
any other. Asked nothing it says where things stand (open milestones and
bugs); it takes a milestone by number or name, one issue by number, or a
label, assignee, words or state. It is an admin's, and is served over MCP
too. `aggregate("tracker.items")` counts items by source and milestone.

It proposes a change with `tracker_change`, which files a card and changes
nothing. To let an MCP client propose too, add it to `MCP_TOOLS`.

## API

The tracker is the app's, so reading it is an admin's and changing it an operator's.

| Method | Path | What it does |
|---|---|---|
| `GET` | `/api/v1/tracker/counts` | How many sources, milestones, and open and closed items it holds |
| `GET` | `/api/v1/tracker/sources` | Each source, its last sync and last error |
| `POST` | `/api/v1/tracker/sources` | Keep a repo in sync (`location`) |
| `POST` | `/api/v1/tracker/sources/{id}/sync` | Read it again now |
| `DELETE` | `/api/v1/tracker/sources/{id}` | Stop keeping it and drop what it held here |
| `GET` | `/api/v1/tracker/milestones` | Milestones (`source_id`, `state`), the soonest due first |
| `GET` | `/api/v1/tracker/items` | Items (`source_id`, `state`, `milestone`, `number`, `label`, `assignee`, `text`, `pull_requests`, `limit`, `offset`), the last changed first |

The CLI has the same: `tracker sources`, `counts`, `add`, `remove`, `sync`, `milestones`, `items` and `item`, which prints one with its body, and the changes above.
