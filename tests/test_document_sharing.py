"""Share links and reading a shared document without an account (VEC-43).

Runs as the platform role, so row-level security applies. Reading a shared document runs with no
account set: the `shared_link_read` policies (migration 0020) are all that shows anything. The
risks: a token kept in clear, a link that still opens after being disabled, expiring or trashing
the document, and a link that shows (or lets change) more than its one document.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.core.db import PLATFORM_ROLE, set_current_account
from app.documents.models import Document, ShareLink
from app.documents.service.share_links import SHARE_TOKEN_SETTING
from app.main import app
from app.storage.models import StoredObject
from tests.conftest import as_role
from tests.document_api import Api, Draft
from tests.factories import make_account, make_document

SHARED = "/api/v1/shared"


def _share(api: Api, **body: Any) -> Any:
    response = api.client.post(f"{api.doc_url}/share-links", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _no_account(db: Session) -> None:
    """Clear the account in the open transaction too. The test runs inside one outer
    transaction, so a service's commit does not end the SET LOCAL as it does in production."""
    db.connection()
    set_current_account(db, None)
    assert db.scalar(text("SELECT platform.current_account_id()")) is None


def _open_as_nobody(api: Api, token: str) -> Any:
    """What a visitor without an account gets: no session and no account in the database."""
    app.dependency_overrides.pop(get_current_user, None)
    _no_account(api.db)
    return api.client.get(f"{SHARED}/{token}")


def test_a_link_opens_the_current_revision_read_only_without_an_account(api: Api) -> None:
    api.save(Draft.of())
    link = _share(api, allows_download=True)

    response = _open_as_nobody(api, link["token"])

    assert response.status_code == 200, response.text
    shared = response.json()
    assert (shared["name"], shared["revision"], shared["allows_download"]) == ("Poster", 1, True)
    document = api.store.files[api.store.key_of(shared["document"]["url"])]
    assert hashlib.sha256(document).hexdigest() == shared["document"]["sha256"]
    assert [image["editor_hash"] for image in shared["images"]] == ["img-1"]


def test_only_the_tokens_hash_is_kept_and_it_is_never_listed_again(api: Api) -> None:
    api.save(Draft.of())
    link = _share(api)

    stored = api.db.scalars(select(ShareLink)).one()
    assert stored.token_hash == hashlib.sha256(link["token"].encode()).digest()
    listed = api.client.get(f"{api.doc_url}/share-links").json()
    assert [item["id"] for item in listed] == [link["id"]]
    assert "token" not in listed[0]
    assert link["token"] not in api.client.get(f"{api.doc_url}/share-links").text


def test_a_never_saved_draft_cannot_be_shared(api: Api) -> None:
    assert api.client.post(f"{api.doc_url}/share-links", json={}).status_code == 409


def test_an_expiry_in_the_past_is_refused(api: Api) -> None:
    api.save(Draft.of())
    yesterday = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    response = api.client.post(f"{api.doc_url}/share-links", json={"expires_at": yesterday})

    assert response.status_code == 422


def test_a_disabled_link_stops_opening_and_disabling_again_is_harmless(api: Api) -> None:
    api.save(Draft.of())
    link = _share(api)
    url = f"{api.doc_url}/share-links/{link['id']}"

    assert api.client.delete(url).status_code == 204
    assert api.client.delete(url).status_code == 204
    assert api.client.get(f"{api.doc_url}/share-links").json()[0]["active"] is False
    assert _open_as_nobody(api, link["token"]).status_code == 404


@pytest.mark.parametrize("how", ["expired", "trashed", "unknown"])
def test_expired_trashed_and_unknown_links_all_answer_404(api: Api, how: str) -> None:
    api.save(Draft.of())
    token = _share(api)["token"]
    if how == "expired":
        api.db.execute(
            update(ShareLink).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    elif how == "trashed":
        assert api.client.post(f"{api.doc_url}/trash").status_code == 200
    else:
        token = "not-a-token"

    assert _open_as_nobody(api, token).status_code == 404


def test_the_owner_signed_in_does_not_read_a_trashed_document_through_its_link(api: Api) -> None:
    api.save(Draft.of())
    token = _share(api)["token"]
    api.client.post(f"{api.doc_url}/trash")

    assert api.client.get(f"{SHARED}/{token}").status_code == 404


def test_a_token_shows_only_its_document_and_files_and_allows_no_writes(
    api: Api, db: Session
) -> None:
    api.save(Draft.of())
    token = _share(api)["token"]
    other = make_document(db, api.workspace, name="Privado")
    _no_account(db)
    db.execute(
        select(
            func.set_config(SHARE_TOKEN_SETTING, hashlib.sha256(token.encode()).hexdigest(), True)
        )
    )

    assert db.scalars(select(Document.id)).all() == [api.document.id]
    assert other.id not in db.scalars(select(Document.id)).all()
    visible_objects = db.scalar(select(func.count()).select_from(StoredObject))
    assert visible_objects == 3  # the JSON, the thumbnail and one image
    changed = db.execute(update(Document).values(name="hacked"))
    assert changed.rowcount == 0
    assert db.execute(update(ShareLink).values(active=False)).rowcount == 0


def test_without_a_token_nothing_is_visible(api: Api, db: Session) -> None:
    api.save(Draft.of())
    _share(api)
    _no_account(db)

    assert db.scalars(select(ShareLink.id)).all() == []
    assert db.scalars(select(Document.id)).all() == []


def test_another_account_cannot_list_create_or_disable_the_links(api: Api, db: Session) -> None:
    api.save(Draft.of())
    link = _share(api)
    db.execute(text("RESET ROLE"))
    luis = make_account(db, "luis@example.com")
    as_role(db, PLATFORM_ROLE)

    def as_luis() -> CurrentUser:
        set_current_account(db, luis.id)
        return CurrentUser(luis.auth_user_id, luis.id, "luis@example.com", "Luis", None)

    app.dependency_overrides[get_current_user] = as_luis
    links = f"{api.doc_url}/share-links"

    assert api.client.get(links).status_code == 404
    assert api.client.post(links, json={}).status_code == 404
    assert api.client.delete(f"{links}/{link['id']}").status_code == 404
    db.execute(text("RESET ROLE"))
    assert db.get_one(ShareLink, link["id"]).active is True


@pytest.mark.parametrize("table", ["platform.documents", "platform.document_revisions"])
def test_the_share_policies_cost_one_lookup_per_query_not_per_row(db: Session, table: str) -> None:
    # They are checked on every platform query of these tables, also when nothing is shared.
    as_role(db, PLATFORM_ROLE)
    plan = "\n".join(db.scalars(text(f"EXPLAIN SELECT 1 FROM {table}")))

    assert "InitPlan" in plan
    assert "shared_document_id()" not in plan.split("InitPlan")[0]
