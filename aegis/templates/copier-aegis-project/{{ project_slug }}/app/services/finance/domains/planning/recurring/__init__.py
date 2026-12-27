"""Recurring streams: the bills and income that repeat.

Six concerns, one per module - ``streams`` for the row's lifecycle,
``bill_categories`` for which category a bill is in,
``matching`` for reconciling a payment against a bill, ``schedule`` for
when a stream is next expected to move money, ``forecast`` for walking a
balance forward, ``queries`` for the reads only this domain issues. The
package boundary is the API: callers reach every verb as
``recurring.foo(db, ...)`` and never import a submodule.
"""

from app.services.finance.domains.planning.recurring import (
    forecast,
    matching,
    queries,
    schedule,
    streams,
)
from app.services.finance.domains.planning.recurring.forecast import (
    budget_drawdowns,
    goal_drawdowns,
    project_balances,
)
from app.services.finance.domains.planning.recurring.matching import (
    recurring_match_candidates,
)
from app.services.finance.domains.planning.recurring.amounts import (
    recompute_stream_amounts,
)
from app.services.finance.domains.planning.recurring.bill_categories import (
    categorize_recurring,
    stream_category_names,
)
from app.services.finance.domains.planning.recurring.schedule import (
    Occurrence,
    occurrences,
)
from app.services.finance.domains.planning.recurring.streams import (
    _STREAM_DIRECTIONS,
    _STREAM_FREQUENCIES,
    attach_transaction_to_stream,
    card_payment_stream_ids,
    confirm_recurring,
    create_recurring_stream,
    delete_recurring,
    get_recurring,
    in_account_scope,
    list_recurring,
    mute_recurring,
    pause_recurring,
    payment_stream_ids,
    resume_recurring,
    transfer_stream_ids,
    unmute_recurring,
    update_recurring,
)

__all__ = [
    "Occurrence",
    "_STREAM_DIRECTIONS",
    "_STREAM_FREQUENCIES",
    "attach_transaction_to_stream",
    "budget_drawdowns",
    "categorize_recurring",
    "confirm_recurring",
    "create_recurring_stream",
    "delete_recurring",
    "forecast",
    "get_recurring",
    "in_account_scope",
    "goal_drawdowns",
    "list_recurring",
    "matching",
    "mute_recurring",
    "occurrences",
    "pause_recurring",
    "recompute_stream_amounts",
    "card_payment_stream_ids",
    "payment_stream_ids",
    "project_balances",
    "queries",
    "recurring_match_candidates",
    "resume_recurring",
    "schedule",
    "stream_category_names",
    "streams",
    "transfer_stream_ids",
    "unmute_recurring",
    "update_recurring",
]
