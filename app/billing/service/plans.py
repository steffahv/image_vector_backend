"""Plans on sale and the plan an account has now (VEC-33)."""

import uuid

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.billing.models import Plan, PlanEntitlement, Subscription
from app.billing.schemas import CurrentPlanResponse, PlanResponse
from app.billing.service.effective import effective_subscription
from app.billing.service.version_limit import FREE_VERSION_LIMIT

# What an account without a paying subscription gets; only document retention reads limits yet.
FREE_LIMITS: dict[str, JsonValue] = {"max_versions": FREE_VERSION_LIMIT}


def list_plans(db: Session) -> list[PlanResponse]:
    """Active plans, each with the newest version of its limits already in effect."""
    newest = (
        select(PlanEntitlement.plan_id, func.max(PlanEntitlement.version).label("version"))
        .where(PlanEntitlement.effective_from <= func.now())
        .group_by(PlanEntitlement.plan_id)
        .subquery()
    )
    rows = db.execute(
        select(Plan, PlanEntitlement)
        .join(newest, newest.c.plan_id == Plan.id)
        .join(
            PlanEntitlement,
            (PlanEntitlement.plan_id == Plan.id) & (PlanEntitlement.version == newest.c.version),
        )
        .where(Plan.active)
        .order_by(Plan.id)
    ).all()
    return [
        PlanResponse(
            id=plan.id,
            name=plan.name,
            entitlement_version=entitlement.version,
            limits=entitlement.limits,
        )
        for plan, entitlement in rows
    ]


def current_plan(db: Session, account_id: uuid.UUID) -> CurrentPlanResponse:
    """The subscription that grants the account its limits now, or the free limits.

    With more than one in effect (say, during a plan change), the one with the most versions
    wins, the same choice document retention makes in `version_limit`.
    """
    row = db.execute(
        select(Subscription, PlanEntitlement, Plan.name)
        .select_from(PlanEntitlement)
        .join(Subscription, effective_subscription(account_id))
        .join(Plan, Plan.id == Subscription.plan_id)
        .order_by(
            PlanEntitlement.limits["max_versions"].as_integer().desc(),
            Subscription.period_end.desc(),
        )
        .limit(1)
    ).first()
    if row is None:
        return CurrentPlanResponse(
            plan_id=None,
            plan_name=None,
            status=None,
            period_end=None,
            cancel_at_period_end=False,
            grace_until=None,
            limits=FREE_LIMITS,
        )
    subscription, entitlement, plan_name = row
    return CurrentPlanResponse(
        plan_id=subscription.plan_id,
        plan_name=plan_name,
        status=subscription.status,
        period_end=subscription.period_end,
        cancel_at_period_end=subscription.cancel_at_period_end,
        grace_until=subscription.grace_until,
        limits=entitlement.limits,
    )
