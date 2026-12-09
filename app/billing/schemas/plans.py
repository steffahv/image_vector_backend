from datetime import datetime

from pydantic import BaseModel, Field, JsonValue

# The file, not the package: the models import these schemas, so the package is still loading.
from app.billing.models.subscription import SubscriptionStatus


class PlanResponse(BaseModel):
    """A plan on sale, with the limits a new subscription would get today."""

    id: str
    name: str
    entitlement_version: int = Field(description="The version of the limits now in effect.")
    limits: dict[str, JsonValue] = Field(description="At least `max_versions`.")


class CurrentPlanResponse(BaseModel):
    """What the account has now. Without a paying subscription, the free limits."""

    plan_id: str | None = Field(description="None on the free plan.")
    plan_name: str | None
    status: SubscriptionStatus | None
    period_end: datetime | None = Field(description="When the paid period ends or renews.")
    cancel_at_period_end: bool
    grace_until: datetime | None = Field(
        description="While a payment is past due, the plan keeps working until this moment."
    )
    limits: dict[str, JsonValue]
