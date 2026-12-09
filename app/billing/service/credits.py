"""The agent's credits as the account sees them: balance, history and packs on sale (VEC-33).

Only reads. Balances change through the database functions of VEC-47, so every change posts
a movement: the agent reserves and settles, the platform applies purchases and grants.
"""

import base64
import binascii
import json
import uuid
from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.billing.models import CreditBalance, CreditMovement, CreditPack
from app.billing.schemas import (
    CreditBalanceResponse,
    CreditMovementPage,
    CreditMovementResponse,
    CreditPackResponse,
)


class InvalidCursor(Exception):
    """The cursor was not one this service handed out."""


def credit_balance(db: Session, account_id: uuid.UUID) -> CreditBalanceResponse:
    """An account that never had credits has a balance of zero, not an error."""
    wallet = db.scalar(select(CreditBalance).where(CreditBalance.account_id == account_id))
    balance = wallet.balance if wallet else 0
    reserved = wallet.reserved if wallet else 0
    return CreditBalanceResponse(balance=balance, reserved=reserved, available=balance - reserved)


def credit_movements(
    db: Session, account_id: uuid.UUID, limit: int, cursor: str | None = None
) -> CreditMovementPage:
    """Newest first, a page at a time. The cursor points past the last movement already shown,
    so movements added meanwhile never shift or repeat a page."""
    query = select(CreditMovement).where(CreditMovement.account_id == account_id)
    if cursor is not None:
        created_at, movement_id = _read_cursor(cursor)
        query = query.where(
            tuple_(CreditMovement.created_at, CreditMovement.id) < (created_at, movement_id)
        )
    rows = db.scalars(
        query.order_by(CreditMovement.created_at.desc(), CreditMovement.id.desc()).limit(limit + 1)
    ).all()
    page = rows[:limit]
    return CreditMovementPage(
        items=[
            CreditMovementResponse(
                id=movement.id,
                amount=movement.amount,
                reason=movement.reason,
                created_at=movement.created_at,
            )
            for movement in page
        ],
        next_cursor=_write_cursor(page[-1]) if len(rows) > limit else None,
    )


def credit_packs(db: Session) -> list[CreditPackResponse]:
    """Packs on sale, smallest first. The gateway's product ids stay in the platform."""
    packs = db.scalars(
        select(CreditPack).where(CreditPack.active).order_by(CreditPack.credits, CreditPack.id)
    ).all()
    return [
        CreditPackResponse(
            id=pack.id, credits=pack.credits, price_cents=pack.price_cents, currency=pack.currency
        )
        for pack in packs
    ]


def _write_cursor(movement: CreditMovement) -> str:
    position = json.dumps([movement.created_at.isoformat(), str(movement.id)])
    return base64.urlsafe_b64encode(position.encode()).decode()


def _read_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """The position in a cursor, checked for shape first: the client can send any text."""
    try:
        position = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (binascii.Error, ValueError):
        raise InvalidCursor from None
    if not (isinstance(position, list) and len(position) == 2):
        raise InvalidCursor
    created_at, movement_id = position
    if not (isinstance(created_at, str) and isinstance(movement_id, str)):
        raise InvalidCursor
    try:
        moment, identifier = datetime.fromisoformat(created_at), uuid.UUID(movement_id)
    except ValueError:
        raise InvalidCursor from None
    # Without a time zone the database would read it in its own and skip or repeat movements.
    if moment.tzinfo is None:
        raise InvalidCursor
    return moment, identifier
