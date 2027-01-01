# Meetings Page and Overseer

## The Meetings page

With the htmx frontend, `/meetings` sends the bot and reads what came of it:

- **Meetings** - every meeting, newest first. Paste a link and send the bot.
- **One meeting** - its status live, then the notes, each item linked to its line in the transcript.
- **What's this about?** - on any transcript line, Illiana says what the speaker means, and draws the part of the system it names.
- **Part chips** - a line that names a part of the stack ("the scheduler", "Redis") gets a chip; ask it and Illiana explains that part.
- **Questions** - the call's questions and their actions. See [Questions and Actions](moments.md).
- **Which speaker is you** - picks your action items.
- **Calendar** - a month of the agents' calendars.

With auth, each user sees only their own meetings.

## In Overseer

Overseer > Services > Meetings does the same across every owner:

- **Overview** - how many meetings and how many in a call now, search, send the bot, and every meeting; a row opens it in the drawer: notes, transcript, threads, what it proposed to the [tracker](notes.md#tracked-work), Leave, Delete.
- **Calendar** - every agent's month.
- **Series** and **People** - what keeps coming up, and each person's guide.
- **Agents** - each agent's sign-in, picture, switches and default owner.
- **Pages** - the pages her card shows between answers, as a list: New page and each row's Edit open the form in a dialog, Remove is on the row. Ticked "Ask her this", a page is her answer to its text. Show pages picks which every meeting shows by default, or one meeting of its own.
- **Container** and **Logs** - the service's container and its logs.
- **Settings** - the join announcement, joining from the calendar, auto actions, and where audio is kept.

![Overseer's Meetings overview: the counts, search, the send form and every meeting with its agent, status and length](../../images/meetings_overseer_list.png){ width="480" }

![A meeting in Overseer's drawer: its transcript, each line timed and colored by speaker](../../images/meetings_overseer_transcript.png){ width="480" }

![A series in Overseer's drawer: its run over time, the headline and a card each for settled, still open and the mood](../../images/meetings_overseer_series.png){ width="480" }

The Flet dashboard (`/dashboard`) has the same in its Meetings modal.

## Search

Every word said, and every part of the notes, is searchable from the page, Overseer and the API. It matches words in their other forms ("pricing" finds "priced"), not meaning: a line with any of the words is found, the ones with more of them first. Overseer's chat searches too, with the `meetings` tool.

## The bugs board

With the [tracker service](../tracker/index.md), a page can show how the bugs are going: `--board bugs`, `"board": "bugs"`, or **Shows** in Overseer. It draws three large numbers, open, new in the last seven days and closed in them, each over the figure for the week before; open is red when it has risen. Under them are new and closed bars for the last eight weeks.

A bug is an issue labelled `bug` in any tracked repo. The figures come from the tracker's own tables, so no model is asked, and a sync during a call changes the tile.

## A steps board

A page can show how people are moving through a set of steps, from figures sent to it: `--board steps`, `"board": "steps"`, or **Shows** in Overseer. Each step is a bar split into parts, with the count in each, and the parts are named above them.

The app does not fetch the figures. Whatever can read them (a script, a scheduled job, another agent) sends them, and each send replaces the last:

```json
{
  "note": "Jan 4 to Jan 10",
  "steps": [
    {
      "label": "Welcome call",
      "parts": [
        {"label": "done", "count": 39, "standing": "done"},
        {"label": "booked", "count": 12, "standing": "under_way"},
        {"label": "not yet", "count": 16, "standing": "waiting"}
      ]
    }
  ]
}
```

- **`label`** is your own word for a part. **`standing`** picks its color: `done`, `under_way`, `check`, `missed` or `waiting`. Labels that share one are drawn in paler shades of it.
- A part with a count of 0 takes no room in its bar.
- At most 12 steps, and 6 different part labels across them.
- **`note`** is what the figures cover, drawn under the title, up to 60 characters. Give its dates: the last figures sent stay up, and "this week" would be wrong a week later. `figures_at` on the page says when they were sent.

Send them to `PUT /api/v1/meetings/pages/{id}/figures`, or with `my-app meetings pages send <id> figures.json`. In the app, an agent with the `meeting_pages` tool sends them by the page's title, and the page is made if there is none. With auth, a page made in Overseer, from the terminal or by an admin's agent has no owner: send to it from the terminal, or as an admin's agent. Figures sent during a call change the tile without starting the page's turn over.

**Preview** on a page's row draws it as her tile would, without a call. A question page is not asked for its preview.
