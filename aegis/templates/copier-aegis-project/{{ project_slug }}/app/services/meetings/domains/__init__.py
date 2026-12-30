"""Domains of the meetings service.

- ``accounts`` - the bot's Google accounts: agents, and who uses them.
- ``agents`` - the model writers (notes, guides, themes) as agent rows.
- ``bot`` - the bot in a call: its run, Meet's page, the call's audio, its
  Google sign-in, and where a run goes.
- ``calendar`` - each agent's calendar, read from its secret iCal address.
- ``changes`` - what is announced as a meeting, a guide or a series changes.
- ``notes`` - a meeting's notes: written by the notes agent, kept as rows.
- ``people`` - how to work with each person who speaks.
- ``search`` - words across every transcript and every meeting's notes.
- ``series`` - the meetings on one link, and what they keep coming back to.
- ``tracked`` - what was said, proposed as epics and items where work is
  tracked (with the tracker service).
- ``threads`` - commitments, contradictions and positions, per person.
"""
