# In the Call

## How the bot runs a meeting

```
requested -> joining -> waiting -> in_call -> left
                           |          |
                           v          v
                         missed    cut_off
```

A meeting ends one of four ways, all but the first with the reason:

| Status | How it ended |
|---|---|
| `left` | The bot was in the call until it was over, or was asked to leave |
| `missed` | It never got in: nobody admitted it, the host refused it, or the call was over first |
| `cut_off` | It was in the call when the app stopped or the computer slept |
| `failed` | Something broke, at any step: no join button, the page crashed. The only one shown in red |

1. It opens the meeting in the browser container and asks to join. It waits up to five minutes to be let in.
2. Once in, it turns on Meet's captions (its own view only) and posts in the chat that it is taking notes.
3. It keeps the captions as the transcript: one line per turn, under the speaker's name.
4. It leaves when the call ends, when it is removed, after two minutes alone, or when asked: `meetings leave`, Leave on the page, or someone in the call telling it to ("Illiana, you can leave now"). Asked aloud, it says goodbye first (it waits up to 20 seconds to have said it).

Then the notes are written ([Notes, People and Series](notes.md)).

## Where it runs

`meetings join` runs it in the terminal. The pages and the API hand it to the worker's `meetings` queue, so a webserver restart leaves the call alone; the queue's concurrency is how many calls run at once. Without a worker it runs in the webserver.

A process that dies is caught by its heartbeat: within a minute the meeting is `cut_off`, or `missed` if the bot was not in the call yet.

The computer has to stay awake for the call. Asleep for a minute or more, the bot notices on waking: the reason says for how long it was held up, a call it was in ends when it was last there, and it does not ask to join (or stops waiting) once its calendar says the meeting is over.

## When Meet changes

Everything the bot knows about Meet's page lives in `app/services/meetings/domains/bot/meet.py`. Each control is found by its label, with Meet's keyboard shortcuts as a fallback. What the bot did with each control is kept on the meeting and shown as an "On Meet" row under its status (*Join · Captions · Chat (by shortcut) · Mic (not found)*), only what went wrong marked, so a renamed button is easy to spot.

## Its card and its voice

The bot's camera tile is a card: its agent's picture (or initials), its name, and what it is doing:

![The bot's card in a Meet call: its agent's picture, its name, and Listening](../../images/meetings_card_listening.png){ width="480" }

| Status | When |
|---|---|
| Listening | the default |
| Can't see captions | Meet offered no captions |
| Question heard | a question was heard and an action on it is waiting |
| Answering | a runner has taken that action |
| Leaving | on its way out |

While Illiana is answering, the card shows the question, what she is looking up, and her answer in brief, with what is next and her last few answers along the foot. Each agent's picture and its **Camera** switch are set on Overseer's Agents tab.

Between answers, the card can show pages instead of the status: each a title over its text, defined once and tied to no meeting ("Top bugs", "This sprint"). A meeting shows the pages it chose, else its owner's default, else the default made from the terminal or Overseer. One page is held still; several take turns, each for its seconds (15 unless chosen, at least 5). A page can also be a question ("Top 5 projects?"): she answers it with her own tools and the card she draws is the page. She is asked up to a minute before its turn, so the swap waits for nothing, and again each time round, or after the seconds the page sets; never more than once a minute, as each ask is a turn of her model. A question that fails, or takes over three minutes, keeps its last answer, or says "Couldn't answer that", and the pages move on. Nothing is asked while she is alone in the call or her camera is off. A question put to her still takes the card while she answers it, and the page comes back after. A change made anywhere is on the card by the bot's next beat, within ten seconds. Pages are made and chosen with `meetings pages` (see [CLI](cli.md)), the API (see [API](api.md#pages)), Overseer's Pages tab, or by asking her in the call (see [Talking to Illiana](illiana.md#quick-actions)).

The bot joins with its camera on (unless its Camera switch is off), so its card shows from the first moment; it joins muted, unmutes only to answer, and never speaks to announce itself.

While Illiana works on a question and has said nothing yet, the call hears her working instead of her saying what she is looking up: the same sound as Overseer's voice chat (key taps, papers, or both), set by its working sound (`VOICE_WORKING_SOUND`, or the active voice profile).

The bot hears a line put to Illiana as Meet captions it: the page tells the bot within a fraction of a second whenever a caption naming her, a reply to her, or anything said over her moves, so the card follows the words as they are said and a stop takes effect at once. Other talk is picked up on the bot's regular look, every couple of seconds.

## What the bot hears

The bot reads the call's audio, a second at a time, and gives each second to whoever the captions say was talking. When the call ends, how long each speaker was heard is kept ("Heard: Ada 4m 10s · Leonard 2m 30s"). The audio itself is not kept unless `MEETINGS_KEEP_AUDIO_DIR` is set, which keeps a WAV per speaker.
