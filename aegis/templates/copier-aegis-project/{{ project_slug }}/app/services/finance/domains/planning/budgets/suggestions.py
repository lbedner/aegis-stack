"""Budget lines your own spending already implies, and declining them.

The gates below are the whole of it: a proposal has to be steady, big
enough to bother with, not already billed, and not already declined.
Everything a user does with a proposal other than accepting it (accepting
writes a line, which is ``lines``) lands here as a dismissal marker.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import date

from app.core.time import shift_month
from app.services.finance.constants import UNCATEGORIZED_CATEGORY_NAMES
from app.services.finance.domains.detection.insights.commitments import (
    is_commitment,
    is_quiet,
)
from app.services.finance.domains.detection.insights.formatting import month_key
from app.services.finance.domains.ledger import categories
from app.services.finance.domains.ledger import queries as ledger_queries
from app.services.finance.domains.planning import recurring
from app.services.finance.domains.planning.budgets import queries
from app.services.finance.domains.planning.budgets.lines import get_or_create_budget
from app.services.finance.models import FinanceBudgetCategory
from app.services.finance.schemas import BudgetSuggestion, DismissedBudgetSuggestion
from app.services.finance.utils import current_date, current_period_month
from sqlmodel.ext.asyncio.session import AsyncSession
from app.services.shared.queries import stored_owner

# Auto-budget gates. Deliberately mirror the recurring-detection ones:
# a mean with no dispersion check invents a pattern, which is how a
# convenience store became a yearly subscription.
_BUDGET_LOOKBACK_MONTHS = 6


# Must actually show up most months - a one-off is not a budget.
_BUDGET_MIN_MONTHS = 4


# Steady means AT MOST ONE MONTH OUT OF LINE. A month counts as
# unusual when it lands outside +/-50% of the median.
#
# Two measures were wrong before this. Biggest-over-smallest asks how
# far apart the two most EXTREME months are, which one outlier
# destroys: on a real ledger a $300 portfolio contribution identical
# in five of six months scored 4.3x and was thrown out along with
# every other steady line, leaving zero suggestions. Median absolute
# deviation fixes that but overcorrects - it survives one outlier by
# ignoring outliers, so auto repairs at $36, $40, $2301, $50, $45,
# $1800 scored a placid 0.20 and would have been budgeted at $47.
#
# Counting them asks the question directly, and says out loud what a
# user can check: how many months did not look like the others.
_BUDGET_UNUSUAL_BAND = 0.5


_BUDGET_MAX_UNUSUAL_MONTHS = 1


# Below this, a line is noise nobody wants to manage.
_BUDGET_MIN_AMOUNT = 2_000


async def suggest_budget_lines(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    today: date | None = None,
) -> list[BudgetSuggestion]:
    """Budget lines your own spending already implies.

    Category level only. A payee sits INSIDE a category (Starbucks
    inside Eating Out), so suggesting both would count the same coffee
    twice - here and again in the forecast.

    Excluded on purpose: transfers (money moving between your own
    accounts, and the three biggest rows by value), categories a
    recurring bill already covers (budgeting the mortgage as well as
    billing it charges the forecast twice), and anything you have
    already set a line for.
    """
    today = today or current_date()
    # Complete months only - the current one is still filling up and would
    # drag every suggestion down.
    rows = await queries.categorized_outflow_history(
        db,
        owner_user_id=owner_user_id,
        start=shift_month(today, -_BUDGET_LOOKBACK_MONTHS),
        end=today.replace(day=1),
    )
    per_month: dict[int, Counter[str]] = {}
    for category_id, day, amount in rows:
        per_month.setdefault(category_id, Counter())[month_key(day)] -= amount

    # What the forecast already charges: the bills the user stated or
    # confirmed. A detected rhythm projects nothing, so it covers nothing
    # - counting those let 19 shopping streams block the groceries budget.
    bills = [
        stream
        for stream in await recurring.queries.all_live_streams(
            db, owner_user_id=owner_user_id
        )
        if is_commitment(stream) and not is_quiet(stream, today)
    ]
    all_categories = await ledger_queries.all_categories(
        db, owner_user_id=owner_user_id
    )
    by_name = {c.name: c.id for c in all_categories}
    # A budget line is about money SPENT. Categories carry their own
    # classification, and it is the reliable signal: the
    # transaction-level ``is_transfer`` guard above only catches rows
    # PAIRING flagged, and it misses plenty - with the steadiness gate
    # fixed, the single largest suggestion on a real ledger became
    # "Transfer" at $1,599/month, money moving between the user's own
    # accounts.
    spendable = {c.id for c in all_categories if c.classification == "expense"}
    # Most bills carry no category of their own (the column is a provider
    # field the detector never fills): it is inferred from what their
    # payments are filed under, and for one with no payments either, from
    # its name through the alias table. Presence, not magnitude: the user
    # already said this money is a bill.
    inferred = await recurring.stream_category_names(db, [b.id for b in bills])
    billed = {
        bill.id: bill.category_id or by_name.get(inferred.get(bill.id, ""))
        for bill in bills
    }
    unfiled = {bill.name for bill in bills if billed[bill.id] is None}
    by_alias = await ledger_queries.category_alias_ids(
        db, unfiled, owner_user_id=owner_user_id
    )
    billed_categories = {billed[b.id] or by_alias.get(b.name) for b in bills}
    budget = await get_or_create_budget(
        db, owner_user_id=owner_user_id, period_month=current_period_month(today)
    )
    already = {
        line.category_id
        for line in await queries.budget_lines_with_category(db, budget.id)
    }
    names = {c.id: c.name for c in all_categories}

    picks: list[BudgetSuggestion] = []
    for category_id, months in per_month.items():
        # ``already`` also carries the DISMISSAL markers (period-less
        # budget-line rows, see dismiss_budget_suggestions) - a
        # declined suggestion is excluded by the same set as a set one.
        if category_id in already:
            continue
        if category_id in billed_categories:
            continue
        if category_id not in spendable:
            continue
        # Steady, and passes every numeric gate on real data - but
        # "budget your uncategorized spending" is not something anyone
        # can act on. The fix for that money is to categorize it.
        if (names.get(category_id) or "").strip().lower() in (
            UNCATEGORIZED_CATEGORY_NAMES
        ):
            continue
        spends = [v for v in months.values() if v > 0]
        if len(spends) < _BUDGET_MIN_MONTHS:
            continue
        # Median, not mean: one repair bill should not set the year.
        amount = int(statistics.median(spends))
        if amount < _BUDGET_MIN_AMOUNT:
            continue
        low = amount * (1 - _BUDGET_UNUSUAL_BAND)
        high = amount * (1 + _BUDGET_UNUSUAL_BAND)
        unusual = sum(1 for v in spends if v < low or v > high)
        if unusual > _BUDGET_MAX_UNUSUAL_MONTHS:
            continue
        picks.append(
            BudgetSuggestion(
                category_id=category_id,
                category_name=names.get(category_id),
                suggested_amount=amount,
                months_seen=len(spends),
                unusual_months=unusual,
            )
        )
    picks.sort(key=lambda p: -p.suggested_amount)
    return picks


async def dismissal_markers(
    db: AsyncSession, *, owner_user_id: int | None
) -> list[FinanceBudgetCategory]:
    budget = await get_or_create_budget(
        db, owner_user_id=owner_user_id, period_month=current_period_month()
    )
    return await queries.dismissal_marker_lines(db, budget.id)


async def list_dismissed_suggestions(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[DismissedBudgetSuggestion]:
    """Declined suggestions, with display names, name-sorted."""
    markers = await dismissal_markers(db, owner_user_id=owner_user_id)
    if not markers:
        return []
    names = await categories.category_names(db, [m.category_id for m in markers])
    return sorted(
        (
            DismissedBudgetSuggestion(
                category_id=m.category_id,
                category_name=names.get(m.category_id),
            )
            for m in markers
        ),
        key=lambda d: d.category_name or "",
    )


async def dismiss_budget_suggestions(
    db: AsyncSession, *, owner_user_id: int | None = None, category_ids: list[int]
) -> int:
    """Decline suggestions for these categories. Idempotent; returns
    how many new dismissals were recorded."""
    category_ids = [c for c in dict.fromkeys(category_ids) if c is not None]
    await categories.check_categories(db, category_ids, owner_user_id=owner_user_id)
    budget = await get_or_create_budget(
        db, owner_user_id=owner_user_id, period_month=current_period_month()
    )
    existing = {
        m.category_id for m in await dismissal_markers(db, owner_user_id=owner_user_id)
    }
    added = 0
    for category_id in category_ids:
        if category_id in existing:
            continue
        db.add(
            FinanceBudgetCategory(
                owner_user_id=stored_owner(owner_user_id),
                budget_id=budget.id,
                category_id=category_id,
                period_month=None,
                allocated_amount=0,
            )
        )
        added += 1
    if added:
        await db.flush()
    return added


async def restore_budget_suggestions(
    db: AsyncSession, *, owner_user_id: int | None = None, category_ids: list[int]
) -> int:
    """Un-decline suggestions: delete the markers. Returns how many."""
    wanted = {c for c in category_ids if c is not None}
    removed = 0
    for marker in await dismissal_markers(db, owner_user_id=owner_user_id):
        if marker.category_id in wanted:
            await db.delete(marker)
            removed += 1
    if removed:
        await db.flush()
    return removed
