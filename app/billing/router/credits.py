from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.billing import service
from app.billing.router.responses import NOT_SIGNED_IN, Db, SignedIn
from app.billing.schemas import (
    MOVEMENTS_CURSOR_MAX_LENGTH,
    MOVEMENTS_PAGE_MAX_SIZE,
    CreditBalanceResponse,
    CreditMovementPage,
    CreditPackResponse,
)

router = APIRouter()


@router.get(
    "/credits",
    response_model=CreditBalanceResponse,
    summary="Get the agent's credit balance",
    responses=NOT_SIGNED_IN,
)
def read_credits(current: SignedIn, db: Db) -> CreditBalanceResponse:
    return service.credit_balance(db, current.account_id)


@router.get(
    "/credits/movements",
    response_model=CreditMovementPage,
    summary="List the changes of the credit balance",
    responses=NOT_SIGNED_IN
    | {status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "Invalid cursor or limit."}},
)
def read_credit_movements(
    current: SignedIn,
    db: Db,
    cursor: Annotated[str | None, Query(max_length=MOVEMENTS_CURSOR_MAX_LENGTH)] = None,
    limit: Annotated[int, Query(ge=1, le=MOVEMENTS_PAGE_MAX_SIZE)] = 50,
) -> CreditMovementPage:
    try:
        return service.credit_movements(db, current.account_id, limit, cursor)
    except service.InvalidCursor:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid cursor."
        ) from None


@router.get(
    "/credit-packs",
    response_model=list[CreditPackResponse],
    summary="List the credit packs on sale",
    responses=NOT_SIGNED_IN,
)
def read_credit_packs(_current: SignedIn, db: Db) -> list[CreditPackResponse]:
    return service.credit_packs(db)
