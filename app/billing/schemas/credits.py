import uuid
from datetime import datetime

from pydantic import BaseModel, Field

MOVEMENTS_PAGE_MAX_SIZE = 100
MOVEMENTS_CURSOR_MAX_LENGTH = 200


class CreditBalanceResponse(BaseModel):
    """The agent's credits of the account."""

    balance: int
    reserved: int = Field(description="Held by agent designs still running.")
    available: int = Field(description="What a new design can use: balance minus reserved.")


class CreditMovementResponse(BaseModel):
    """One change of the balance: a purchase, a grant or what a design used."""

    id: uuid.UUID
    amount: int = Field(description="Positive adds credits, negative takes them.")
    reason: str = Field(examples=["agent_usage"])
    created_at: datetime


class CreditMovementPage(BaseModel):
    items: list[CreditMovementResponse] = Field(description="Newest first.")
    next_cursor: str | None = Field(description="Pass it as `cursor` to get the next page.")


class CreditPackResponse(BaseModel):
    """A pack of credits on sale."""

    id: uuid.UUID
    credits: int
    price_cents: int
    currency: str = Field(examples=["USD"])
