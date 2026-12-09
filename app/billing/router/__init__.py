"""HTTP routes for billing.

What goes here:
- plans.py: the plans on sale and the account's current plan.
- credits.py: the agent's credit balance, its movements and the packs on sale.
- Later: starting a checkout and the payment provider's webhooks (the gateway is not chosen yet).

Rules:
- Receive the request, validate it with schemas/ and call service/. Nothing else.
- No database queries and no business rules here.
- Declare response_model and a short summary on every route so Swagger documents it.

How to split: one file per group of routes, each with its own `APIRouter()`,
included below with `router.include_router(...)`. `app/health/router/` is an example.
"""

from fastapi import APIRouter

from app.billing.router import credits, plans

router = APIRouter(prefix="/billing", tags=["billing"])
router.include_router(plans.router)
router.include_router(credits.router)
