"""What payment has to say when a user is deleted. The auth service finds this
module by its name and calls it, so neither imports the other."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.formatting import format_date
from app.services.payment.service import PaymentService


async def keeps_user(db: AsyncSession, user_id: int) -> str | None:
    """The plan they would go on paying for, with no way left to sign in and
    stop it; None when nothing of theirs renews."""
    plans = [
        f"{sub.plan_name} plan, which renews {format_date(sub.current_period_end)}"
        for sub in await PaymentService(db).get_subscriptions(user_id=user_id)
        if sub.renews
    ]
    if not plans:
        return None
    return f"On the {'; and the '.join(plans)}. Cancel it first."


async def forget_user(db: AsyncSession, user_id: int) -> None:
    await PaymentService(db).forget_user(user_id)
