"""What was said in a meeting, proposed as epics and items where work is
tracked. Meetings knows the tracker's change types and nothing of what is
behind them; the lines stay here, and only a card's own words are sent.

- ``service`` - a meeting's cards as every surface reads them, and sorting it
  again
- ``evidence`` - the lines a card came from, on the card
- ``queries`` - which cards a meeting proposed, and the lines each came from
- ``board`` - what is tracked, waiting or turned down already
- ``agents`` - the agent that sorts, and its prompt
- ``sorter`` - the model pass that proposes them (where the stack has a model)
"""
