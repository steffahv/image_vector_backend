import uuid

from sqlalchemy import ColumnElement, and_, func, or_

from app.billing.models import PlanEntitlement, Subscription, SubscriptionStatus


def effective_subscription(account_id: uuid.UUID) -> ColumnElement[bool]:
    """The account's subscriptions that grant their limits right now, joined to their version.

    Active or trialing within the paid period, or past due while the grace period lasts. A
    version that takes effect later does not count yet.
    """
    now = func.now()
    current_period = and_(
        Subscription.status.in_((SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING)),
        now < Subscription.period_end,
    )
    grace_period = and_(
        Subscription.status == SubscriptionStatus.PAST_DUE,
        now < Subscription.grace_until,
    )
    return and_(
        Subscription.plan_id == PlanEntitlement.plan_id,
        Subscription.entitlement_version == PlanEntitlement.version,
        Subscription.account_id == account_id,
        Subscription.period_start <= now,
        PlanEntitlement.effective_from <= now,
        or_(current_period, grace_period),
    )
