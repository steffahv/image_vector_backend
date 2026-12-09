"""The account's storage space (VEC-52): GET /storage/quota.

Runs as the platform role, so row-level security applies. The risks: one account reading
another's numbers, and an account without a workspace yet getting an error instead of its space.
"""

from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.core.db import PLATFORM_ROLE, set_current_account
from app.documents.service import DEFAULT_STORAGE_BYTES
from app.main import app
from app.storage.models import WorkspaceQuota
from tests.conftest import as_role
from tests.document_api import LIMIT, Api, Draft
from tests.factories import make_account, make_quota, make_workspace

QUOTA = "/api/v1/storage/quota"


def _quota(api: Api) -> dict[str, int]:
    response = api.client.get(QUOTA)
    assert response.status_code == 200, response.text
    body: dict[str, int] = response.json()
    return body


def _sign_in_as_luis(api: Api, db: Session, *, with_space: bool) -> None:
    db.execute(text("RESET ROLE"))
    luis = make_account(db, "luis@example.com")
    if with_space:
        make_quota(db, make_workspace(db, luis), limit_bytes=5000, used_bytes=1200)
    as_role(db, PLATFORM_ROLE)

    def as_luis() -> CurrentUser:
        set_current_account(db, luis.id)
        return CurrentUser(luis.auth_user_id, luis.id, "luis@example.com", "Luis", None)

    app.dependency_overrides[get_current_user] = as_luis


def test_the_quota_shows_the_real_limit_use_and_reservations(api: Api) -> None:
    assert _quota(api) == {"limit_bytes": LIMIT, "used_bytes": 0, "reserved_bytes": 0}

    api.save(Draft.of())
    after_save = _quota(api)
    assert after_save["used_bytes"] == api.quota().used_bytes > 0

    api.db.execute(update(WorkspaceQuota).values(reserved_bytes=300))
    assert _quota(api)["reserved_bytes"] == 300


def test_use_past_the_limit_after_a_downgrade_is_shown_as_it_is(api: Api) -> None:
    set_current_account(api.db, api.account.id)  # row-level security: write as Ana
    api.db.execute(update(WorkspaceQuota).values(limit_bytes=100, used_bytes=250))

    assert _quota(api) == {"limit_bytes": 100, "used_bytes": 250, "reserved_bytes": 0}


def test_an_account_without_workspace_gets_the_space_it_will_have(api: Api, db: Session) -> None:
    _sign_in_as_luis(api, db, with_space=False)

    assert _quota(api) == {
        "limit_bytes": DEFAULT_STORAGE_BYTES,
        "used_bytes": 0,
        "reserved_bytes": 0,
    }


def test_each_account_sees_only_its_own_space(api: Api, db: Session) -> None:
    api.save(Draft.of())
    _sign_in_as_luis(api, db, with_space=True)

    assert _quota(api) == {"limit_bytes": 5000, "used_bytes": 1200, "reserved_bytes": 0}


def test_without_a_session_the_quota_is_not_shown(api: Api) -> None:
    app.dependency_overrides.pop(get_current_user)

    assert api.client.get(QUOTA).status_code == 401
