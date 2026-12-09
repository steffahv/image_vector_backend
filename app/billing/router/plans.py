from fastapi import APIRouter

from app.billing import service
from app.billing.router.responses import NOT_SIGNED_IN, Db, SignedIn
from app.billing.schemas import CurrentPlanResponse, PlanResponse

router = APIRouter()


@router.get(
    "/plans",
    response_model=list[PlanResponse],
    summary="List the plans on sale",
    description="Each plan with the version of its limits in effect today.",
    responses=NOT_SIGNED_IN,
)
def read_plans(_current: SignedIn, db: Db) -> list[PlanResponse]:
    return service.list_plans(db)


@router.get(
    "/subscription",
    response_model=CurrentPlanResponse,
    summary="Get the account's current plan",
    description=(
        "The subscription that grants the limits now. A past-due one keeps working until "
        "`grace_until`. Without one, `plan_id` is null and `limits` are the free ones."
    ),
    responses=NOT_SIGNED_IN,
)
def read_subscription(current: SignedIn, db: Db) -> CurrentPlanResponse:
    return service.current_plan(db, current.account_id)
