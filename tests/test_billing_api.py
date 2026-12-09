"""What the editor reads about billing (VEC-33): plans, the current plan, credits and packs.

Rows are written as the test user (the platform cannot write wallets directly), then every
request runs as the platform role with row-level security on, as in production: a test run as
a superuser would pass even if one account could read another's billing.
"""

import base64
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.billing.models import (
    CreditBalance,
    CreditMovement,
    CreditPack,
    Plan,
    PlanEntitlement,
    SubscriptionStatus,
)
from app.core.config import get_settings
from app.core.db import PLATFORM_ROLE, get_db, set_current_account
from app.documents.models import Account
from app.main import app
from tests.billing_factories import make_entitlement, make_subscription
from tests.conftest import as_role

BILLING = "/api/v1/billing"
ROUTES = ["/plans", "/subscription", "/credits", "/credits/movements", "/credit-packs"]
NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def _clear_overrides() -> Iterator[None]:
    yield
    app.dependency_overrides.clear()


def _client() -> TestClient:
    return TestClient(
        app, base_url="https://testserver", headers={"Origin": get_settings().frontend_url}
    )


def _signed_in(db: Session, account: Account) -> TestClient:
    """The account signed in, its requests running as the platform role."""
    as_role(db, PLATFORM_ROLE)

    def signed_in() -> CurrentUser:
        set_current_account(db, account.id)
        return CurrentUser(account.auth_user_id, account.id, account.name, None, None)

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = signed_in
    return _client()


def _get(client: TestClient, path: str) -> object:
    response = client.get(f"{BILLING}{path}")
    assert response.status_code == 200, response.text
    body: object = response.json()
    return body


def _plan(db: Session, plan_id: str = "pro", *, active: bool = True) -> Plan:
    plan = Plan(id=plan_id, name=plan_id.title(), active=active)
    db.add(plan)
    db.flush()
    return plan


def _movement(db: Session, account: Account, amount: int, minutes_ago: int) -> CreditMovement:
    movement = CreditMovement(
        account_id=account.id,
        amount=amount,
        reason="grant",
        reference=str(uuid.uuid4()),
        created_at=NOW - timedelta(minutes=minutes_ago),
    )
    db.add(movement)
    db.flush()
    return movement


@pytest.mark.parametrize("path", ROUTES)
def test_every_billing_route_needs_a_session(path: str) -> None:
    assert _client().get(f"{BILLING}{path}").status_code == 401


# The current plan


def test_an_account_without_a_paid_plan_gets_the_free_limits(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts

    assert _get(_signed_in(db, ana), "/subscription") == {
        "plan_id": None,
        "plan_name": None,
        "status": None,
        "period_end": None,
        "cancel_at_period_end": False,
        "grace_until": None,
        "limits": {"max_versions": 10},
    }


def test_the_current_plan_keeps_the_version_it_was_sold_with(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    pro = _plan(db)
    sold_with = make_entitlement(db, pro, version=1, max_versions=50)
    make_entitlement(db, pro, version=2, max_versions=80)
    make_subscription(db, ana, sold_with, cancel_at_period_end=True)

    current = _get(_signed_in(db, ana), "/subscription")

    assert isinstance(current, dict)
    assert (current["plan_id"], current["plan_name"], current["status"]) == ("pro", "Pro", "active")
    assert current["cancel_at_period_end"] is True
    assert current["limits"] == {"max_versions": 50}


@pytest.mark.parametrize(
    ("status", "grace", "expected_plan"),
    [
        (SubscriptionStatus.PAST_DUE, timedelta(days=3), "pro"),
        (SubscriptionStatus.PAST_DUE, -timedelta(minutes=1), None),
        (SubscriptionStatus.CANCELLED, timedelta(days=3), None),
    ],
)
def test_a_late_payment_keeps_the_plan_only_during_its_grace_period(
    db: Session,
    two_accounts: tuple[Account, Account],
    status: SubscriptionStatus,
    grace: timedelta,
    expected_plan: str | None,
) -> None:
    ana, _ = two_accounts
    entitlement = make_entitlement(db, _plan(db))
    make_subscription(
        db,
        ana,
        entitlement,
        status=status,
        period_start=NOW - timedelta(days=40),
        period_end=NOW - timedelta(days=10),
        grace_until=NOW + grace,
    )

    current = _get(_signed_in(db, ana), "/subscription")

    assert isinstance(current, dict)
    assert current["plan_id"] == expected_plan


def test_with_two_plans_in_effect_the_larger_one_is_current(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    make_subscription(db, ana, make_entitlement(db, _plan(db, "basic"), max_versions=20))
    make_subscription(db, ana, make_entitlement(db, _plan(db, "studio"), max_versions=200))

    current = _get(_signed_in(db, ana), "/subscription")

    assert isinstance(current, dict)
    assert (current["plan_id"], current["limits"]) == ("studio", {"max_versions": 200})


# Plans and packs on sale


def test_plans_on_sale_show_the_limits_in_effect_today(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    pro = _plan(db)
    make_entitlement(db, pro, version=1, max_versions=50)
    db.add(
        PlanEntitlement(
            plan_id=pro.id,
            version=2,
            effective_from=NOW + timedelta(days=7),
            limits={"max_versions": 80},
        )
    )
    make_entitlement(db, _plan(db, "legacy", active=False))
    _plan(db, "unpriced")  # active but without limits in effect yet: not sold
    db.flush()

    assert _get(_signed_in(db, ana), "/plans") == [
        {"id": "pro", "name": "Pro", "entitlement_version": 1, "limits": {"max_versions": 50}}
    ]


def test_credit_packs_on_sale_hide_the_gateways_product_ids(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    for credits, active in ((500, True), (100, True), (50, False)):
        db.add(
            CreditPack(
                credits=credits,
                price_cents=credits * 2,
                currency="USD",
                gateway="gateway-a",
                gateway_product_id=f"secret-{credits}",
                active=active,
            )
        )
    db.flush()

    packs = _get(_signed_in(db, ana), "/credit-packs")

    assert isinstance(packs, list)
    assert [pack["credits"] for pack in packs] == [100, 500]
    assert {key for pack in packs for key in pack} == {"id", "credits", "price_cents", "currency"}


# Credits


def test_an_account_that_never_had_credits_has_a_zero_balance(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    client = _signed_in(db, ana)

    assert _get(client, "/credits") == {"balance": 0, "reserved": 0, "available": 0}
    assert _get(client, "/credits/movements") == {"items": [], "next_cursor": None}


def test_available_credits_leave_out_what_running_designs_hold(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    db.add(CreditBalance(account_id=ana.id, balance=120, reserved=45))
    db.flush()

    assert _get(_signed_in(db, ana), "/credits") == {
        "balance": 120,
        "reserved": 45,
        "available": 75,
    }


def test_an_account_never_sees_another_accounts_billing(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, luis = two_accounts
    make_subscription(db, luis, make_entitlement(db, _plan(db), max_versions=500))
    db.add(CreditBalance(account_id=luis.id, balance=900))
    _movement(db, luis, 900, minutes_ago=1)
    client = _signed_in(db, ana)

    current = _get(client, "/subscription")
    assert isinstance(current, dict)
    assert current["plan_id"] is None
    assert _get(client, "/credits") == {"balance": 0, "reserved": 0, "available": 0}
    assert _get(client, "/credits/movements") == {"items": [], "next_cursor": None}


def test_movements_page_newest_first_without_repeating_after_new_ones(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    oldest, middle, newest = (
        _movement(db, ana, amount, ago) for amount, ago in ((10, 30), (-4, 20), (7, 10))
    )
    client = _signed_in(db, ana)

    first = _get(client, "/credits/movements?limit=2")
    assert isinstance(first, dict)
    assert [item["id"] for item in first["items"]] == [str(newest.id), str(middle.id)]
    assert [item["amount"] for item in first["items"]] == [7, -4]

    # A purchase posted while the person reads, the way the platform posts one, shifts nothing.
    set_current_account(db, ana.id)
    db.execute(select(func.billing.apply_credit_movement(3, "purchase", "order-1")))
    second = _get(client, f"/credits/movements?limit=2&cursor={first['next_cursor']}")

    assert second == {
        "items": [
            {
                "id": str(oldest.id),
                "amount": 10,
                "reason": "grant",
                "created_at": oldest.created_at.isoformat().replace("+00:00", "Z"),
            }
        ],
        "next_cursor": None,
    }


def _cursor(position: object) -> str:
    """A cursor shaped like the real ones, with whatever inside: what a client could forge."""
    return base64.urlsafe_b64encode(json.dumps(position).encode()).decode()


def test_movements_written_in_the_same_instant_are_each_shown_once(
    db: Session, two_accounts: tuple[Account, Account]
) -> None:
    ana, _ = two_accounts
    same_instant = {_movement(db, ana, amount, minutes_ago=5).id for amount in (1, 2, 3)}
    client = _signed_in(db, ana)

    seen: list[str] = []
    cursor = ""
    while True:
        page = _get(client, f"/credits/movements?limit=1{cursor}")
        assert isinstance(page, dict)
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"

    assert sorted(seen) == sorted(str(movement_id) for movement_id in same_instant)


@pytest.mark.parametrize(
    "query",
    [
        "cursor=not-a-cursor",
        "cursor=" + "a" * 201,
        f"cursor={_cursor(['2026-01-01T00:00:00+00:00', 5])}",
        f"cursor={_cursor(['2026-01-01T00:00:00+00:00', []])}",
        # Without a time zone the database would read it in its own and skip or repeat rows.
        f"cursor={_cursor(['2026-01-01T00:00:00', str(uuid.uuid4())])}",
        "limit=0",
        "limit=101",
    ],
)
def test_a_bad_cursor_or_limit_is_refused(
    db: Session, two_accounts: tuple[Account, Account], query: str
) -> None:
    ana, _ = two_accounts

    response = _signed_in(db, ana).get(f"{BILLING}/credits/movements?{query}")

    assert response.status_code == 422
