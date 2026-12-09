import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.billing.models import PlanEntitlement, Subscription
from app.billing.service.effective import effective_subscription

FREE_VERSION_LIMIT = 10


def version_limit(db: Session, account_id: uuid.UUID) -> int:
    """Read the best effective entitlement of the account already set in this transaction."""
    limits = (
        select(func.max(PlanEntitlement.limits["max_versions"].as_integer()))
        .select_from(PlanEntitlement)
        .join(Subscription, effective_subscription(account_id))
    )
    limit: int | None = db.scalar(limits)
    return limit if limit is not None else FREE_VERSION_LIMIT
