# Notes, People and Series

Once the bot leaves, agents write up the call. Every item cites the transcript lines it came from. Needs the AI service on pydantic-ai with a database; without it a meeting keeps its transcript only.

| What | Written by | What it holds |
|------|------------|---------------|
| **Notes** | `meeting-notes` | Summary, decisions, action items (who, what, by when) and open questions |
| **Threads** | `meeting-notes` | Commitments, earlier commitments that came up again, things said both ways, where each person stands |
| **People** | `meeting-guide` | How to work with each person: what they care about, how they like information, how they decide |
| **Tracked work** | `meeting-tracked` | With the [tracker service](../tracker/index.md): what was said, proposed as epics and items where work is tracked |
| **Series** | `meeting-themes` | For meetings on one link: what keeps coming up, and what was settled, shifted or still open |

- **Write them again** on the page rewrites any of them, after switching models, say. A failed rewrite keeps the old ones.
- Threads gather per person across meetings: what they said they would do, and whether they did.
- Guides are only about how someone works, never health, family, politics or religion.
- The writers are agent rows under "meetings" in Overseer's Agents: edit their prompt and model there. Each call is metered in AI spend (`meetings:notes`, `meetings:guide`, `meetings:themes`, `meetings:tracked`).

## Tracked work

With the [tracker service](../tracker/index.md) and at least one source, each meeting is sorted into the place your work is already tracked. An epic is a topic: a milestone, on GitHub. An item is one thing under it: an issue. One meeting can feed several epics, and an epic can gather lines from any series.

| What was said | What is proposed |
|---|---|
| A topic with no epic yet, open or closed | A new epic |
| Something new under a topic | A new item, under its epic or the one proposed with it |
| More about an item that is there | A comment on it |
| An item is finished | The item closed |
| An item a meeting opened has not come up in the last three meetings of its series | A comment asking if it is still wanted, once |

- **Nothing is sent until it is approved.** Each is a card on the approval queue, in the meeting's **Tracked** tab in Overseer and on the tracker's Overview.
- **Every card cites its lines**, each opening the meeting there. The lines stay in the app: only the card's own words are sent.
- **Nothing twice.** What is there, waiting or turned down is not proposed again.
- **Sort it again** replaces the meeting's undecided cards and keeps the decided ones, and an epic another meeting's item waits on.
- **Deleting a meeting** withdraws the same cards and takes its lines off every card that quoted them.
- With auth, only an admin's meetings are sorted, since changing tracked work is an admin's, and their cards are theirs to decide.
