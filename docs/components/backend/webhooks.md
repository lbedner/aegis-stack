# Webhooks

Outside systems say when something happens there, so the app does not have to
keep asking. There is one door for all of them:

```
POST /api/v1/webhooks/<source>
```

GitHub is the source that ships. The [tracker](../../services/tracker/index.md)
listens to it: an issue or a milestone that changes has its repo read again.

An event says only *that* something happened, and where. Whoever listens reads
it again for itself, and never keeps what the event carried, so one that never
comes, comes twice or comes late leaves nothing wrong.

## GitHub

1. Make up a secret, and set it as `GITHUB_WEBHOOK_SECRET` in `.env` or
   [the secrets store](secrets.md):

    ```bash
    openssl rand -hex 32
    ```

2. In the repo on GitHub, **Settings > Webhooks > Add webhook**:

    | Field | Value |
    |---|---|
    | Payload URL | `https://<your app>/api/v1/webhooks/github` |
    | Content type | `application/json` (the form GitHub starts on is refused) |
    | Secret | the same one |
    | Events | *Let me select individual events*: **Issues**, **Milestones**, **Pull requests** |

GitHub sends a `ping` at once. **Recent Deliveries**, on the same page, shows
each event with the app's answer, and sends one again.

| Answer | Means |
|---|---|
| `202` | Taken. `handed` is how many pieces of work it came to: none for a repeat, or where nothing here follows that repo |
| `400` | The content type is not `application/json` |
| `401` | No secret is set here, or it is not the one on GitHub |
| `404` | Nothing in this app listens to that source |
| `413` | Over 1 MB |
| `500` | It could not be queued; send it again |

### On localhost

GitHub cannot reach your machine. Its CLI passes the events on while you
develop:

```bash
gh extension install cli/gh-webhook
gh webhook forward --repo=owner/repo --events=issues,milestone,pull_request \
  --url=http://localhost:8000/api/v1/webhooks/github --secret=<the same secret>
```

It is for development only, and one person at a time can forward a repo's events.

## What Is Checked

- **The signature**, over the body as it came, in constant time, before any of
  it is read. With no secret set, every event is refused.
- **The size**: an event over 1 MB is refused without being read to its end.
- **Repeats**: an event is known by the id its sender gave it for three days,
  and dropped if it comes again. One that could not be handed on is not a repeat.

Nothing is done in the request. The work is a [worker](../worker/index.md) task;
in a stack with no worker it runs in the server once the answer is sent.

## Listening

A service, component or plugin listens by declaring it in an `event_hooks.py`,
found on disk:

```python
# app/services/reviews/event_hooks.py
from app.core import github
from app.core.webhooks import Listener
from app.services.reviews.jobs import read_checks, reviews_at

LISTENERS = (
    Listener(github.EVENTS, frozenset({"check_suite"}), reviews_at, read_checks),
)
```

- `reviews_at(event)` gives what of yours it is about, as ids. It runs while the
  sender waits, so it only looks up. `event.name` is what happened
  (`check_suite`), `event.place` where (`owner/repo`, in lower case).
- `read_checks(id)` does one of them: a task named after the function.

### Another source

A source is declared too, and served as soon as something listens to it. No
route is added:

```python
from app.core.secrets import Secret
from app.core.webhooks import Event, Source, signed

SECRETS = (Secret("SHOP_WEBHOOK_SECRET", owner="Shop"),)
SHOP = Source(
    "shop",  # /api/v1/webhooks/shop
    "SHOP_WEBHOOK_SECRET",
    signed("x-shop-signature"),
    read_event,  # (headers, body) -> Event(id, name, place), or a ValueError
)
```

`signed` checks an HMAC-SHA256 of the body in hex, found in that header; a
source that signs another way brings its own check. `SECRETS` in an
`event_hooks.py` is found with it, so the secret can be kept in the
[secrets store](secrets.md). To set it in `.env`, give `Settings` the field
too: a service's `settings.py`, or a plugin's `settings_mixins`.

Stripe, Plaid, Resend and Twilio have routes of their own, in their services.
