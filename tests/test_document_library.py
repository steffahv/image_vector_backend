"""The library (VEC-43): documents and folders of the signed-in account.

Runs as the platform role, so row-level security applies as in the service. The risks: one
account reaching another's documents or folders through an id, a folder ending up inside
itself, the trash losing what a document was, and a duplicate that breaks the original.
"""

import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.core.db import PLATFORM_ROLE, set_current_account
from app.documents.models import Account, Document, DocumentStatus, Workspace
from app.main import app
from app.storage.models import WorkspaceQuota
from tests.conftest import as_role
from tests.document_api import Api, Draft
from tests.factories import make_account

DOCS = "/api/v1/documents"
FOLDERS = "/api/v1/folders"
NEW = {"name": "Afiche", "format": "a4", "width": 595, "height": 842}


def _ok(response: Any, code: int = 200) -> Any:
    assert response.status_code == code, response.text
    return response.json()


def _sign_in_as_luis(api: Api, db: Session) -> Account:
    """Luis, a second account with no workspace yet, becomes the signed-in user."""
    db.execute(text("RESET ROLE"))
    luis = make_account(db, "luis@example.com")
    as_role(db, PLATFORM_ROLE)

    def as_luis() -> CurrentUser:
        set_current_account(db, luis.id)
        return CurrentUser(luis.auth_user_id, luis.id, "luis@example.com", "Luis", None)

    app.dependency_overrides[get_current_user] = as_luis
    return luis


def _names(page: dict[str, Any]) -> list[str]:
    return [item["name"] for item in page["items"]]


# Documents


def test_a_new_document_is_an_empty_draft_in_the_folder_asked(api: Api) -> None:
    folder = _ok(api.client.post(FOLDERS, json={"name": "Clientes"}), 201)

    created = _ok(api.client.post(DOCS, json=NEW | {"folder_id": folder["id"]}), 201)

    assert created["status"] == "draft"
    assert created["current_revision"] is None
    assert created["folder_id"] == folder["id"]
    assert _ok(api.client.get(f"{DOCS}/{created['id']}")) == created


def test_the_first_document_of_a_new_account_creates_its_workspace_and_space(
    api: Api, db: Session
) -> None:
    luis = _sign_in_as_luis(api, db)

    created = _ok(api.client.post(DOCS, json=NEW), 201)

    workspace = db.scalars(select(Workspace).where(Workspace.owner_id == luis.id)).one()
    assert created["workspace_id"] == str(workspace.id)
    assert db.get_one(WorkspaceQuota, workspace.id).limit_bytes > 0
    _ok(api.client.post(DOCS, json=NEW), 201)
    assert len(db.scalars(select(Workspace).where(Workspace.owner_id == luis.id)).all()) == 1


def test_an_account_without_workspace_has_an_empty_library(api: Api, db: Session) -> None:
    _sign_in_as_luis(api, db)

    assert _ok(api.client.get(DOCS)) == {"items": [], "next_cursor": None}
    assert _ok(api.client.get(FOLDERS)) == []


def test_another_accounts_document_cannot_be_read_changed_duplicated_or_trashed(
    api: Api, db: Session
) -> None:
    api.save(Draft.of())
    _sign_in_as_luis(api, db)
    url = api.doc_url

    for method, path, body in [
        ("GET", url, None),
        ("PATCH", url, {"name": "Mío"}),
        ("POST", f"{url}/duplicate", {}),
        ("POST", f"{url}/trash", None),
        ("POST", f"{url}/restore", None),
    ]:
        assert api.client.request(method, path, json=body).status_code == 404, (method, path)
    assert _ok(api.client.get(DOCS))["items"] == []
    db.execute(text("RESET ROLE"))
    original = db.get_one(Document, api.document.id)
    assert (original.name, original.status) == ("Poster", DocumentStatus.ACTIVE)


def test_a_document_cannot_be_moved_into_another_accounts_folder(api: Api, db: Session) -> None:
    ana_document = api.doc_url
    ana = _ana_user(api)
    _sign_in_as_luis(api, db)
    luis_folder = _ok(api.client.post(FOLDERS, json={"name": "Luis"}), 201)
    app.dependency_overrides[get_current_user] = lambda: _signed_in(db, ana)

    response = api.client.patch(ana_document, json={"folder_id": luis_folder["id"]})

    assert response.status_code == 404
    assert db.get_one(Document, api.document.id).folder_id is None


def _ana_user(api: Api) -> CurrentUser:
    """Read before switching account: row-level security hides Ana's row from Luis."""
    return CurrentUser(api.account.auth_user_id, api.account.id, "ana@example.com", "Ana", None)


def _signed_in(db: Session, user: CurrentUser) -> CurrentUser:
    set_current_account(db, user.account_id)
    return user


def test_rename_move_to_a_folder_and_back_to_the_root(api: Api) -> None:
    folder = _ok(api.client.post(FOLDERS, json={"name": "Clientes"}), 201)

    moved = _ok(api.client.patch(api.doc_url, json={"name": "Final", "folder_id": folder["id"]}))
    assert (moved["name"], moved["folder_id"]) == ("Final", folder["id"])

    back = _ok(api.client.patch(api.doc_url, json={"move_to_root": True}))
    assert (back["name"], back["folder_id"]) == ("Final", None)


def test_the_list_skips_the_trash_unless_asked_and_searches_by_name(api: Api) -> None:
    for name in ["Logo 100% final", "Logo boceto", "Tarjeta"]:
        _ok(api.client.post(DOCS, json=NEW | {"name": name}), 201)
    _ok(api.client.post(f"{api.doc_url}/trash"))

    assert sorted(_names(_ok(api.client.get(DOCS)))) == [
        "Logo 100% final",
        "Logo boceto",
        "Tarjeta",
    ]
    assert _names(_ok(api.client.get(DOCS, params={"status": "trash"}))) == ["Poster"]
    assert sorted(_names(_ok(api.client.get(DOCS, params={"q": "logo"})))) == [
        "Logo 100% final",
        "Logo boceto",
    ]
    # % and _ are searched as text, not as wildcards.
    assert _names(_ok(api.client.get(DOCS, params={"q": "100%"}))) == ["Logo 100% final"]
    assert _names(_ok(api.client.get(DOCS, params={"q": "o_o"}))) == []


def test_pages_cover_every_document_once_even_with_equal_dates(api: Api) -> None:
    # Created in one transaction, so several share updated_at: the id breaks the tie.
    for index in range(4):
        _ok(api.client.post(DOCS, json=NEW | {"name": f"Doc {index}"}), 201)
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = _ok(api.client.get(DOCS, params=params))
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == len(set(seen)) == 5


def test_a_cursor_that_is_not_ours_is_rejected(api: Api) -> None:
    for cursor in ["nope", "2026-01-01T00:00:00|not-a-uuid", f"2026-01-01T00:00:00|{uuid.uuid4()}"]:
        assert api.client.get(DOCS, params={"cursor": cursor}).status_code == 422, cursor


# Trash


def test_trash_and_restore_bring_back_what_the_document_was(api: Api) -> None:
    api.save(Draft.of())
    draft = _ok(api.client.post(DOCS, json=NEW), 201)

    trashed = _ok(api.client.post(f"{api.doc_url}/trash"))
    again = _ok(api.client.post(f"{api.doc_url}/trash"))
    assert trashed["status"] == "trash" and trashed["deleted_at"] is not None
    assert again["deleted_at"] == trashed["deleted_at"]
    assert api.client.get(f"{api.doc_url}/content").status_code == 404

    restored = _ok(api.client.post(f"{api.doc_url}/restore"))
    assert (restored["status"], restored["deleted_at"]) == ("active", None)
    assert restored["current_revision"] == 1
    _ok(api.client.post(f"{DOCS}/{draft['id']}/trash"))
    assert _ok(api.client.post(f"{DOCS}/{draft['id']}/restore"))["status"] == "draft"


def test_a_document_in_the_trash_cannot_be_changed_or_duplicated(api: Api) -> None:
    _ok(api.client.post(f"{api.doc_url}/trash"))

    assert api.client.patch(api.doc_url, json={"name": "x"}).status_code == 404
    assert api.client.post(f"{api.doc_url}/duplicate", json={}).status_code == 404
    assert _ok(api.client.get(api.doc_url))["status"] == "trash"


# Duplicate


def test_a_duplicate_starts_at_the_originals_revision_without_using_more_space(api: Api) -> None:
    api.save(Draft.of({"pages": [{"id": "uno"}]}))
    used = api.quota().used_bytes

    copy = _ok(api.client.post(f"{api.doc_url}/duplicate", json={}), 201)

    assert (copy["name"], copy["status"], copy["current_revision"]) == (
        "Poster (copia)",
        "active",
        1,
    )
    assert api.quota().used_bytes == used
    content = _ok(api.client.get(f"{DOCS}/{copy['id']}/content"))
    original = _ok(api.client.get(f"{api.doc_url}/content"))
    assert content["document"]["sha256"] == original["document"]["sha256"]
    # Saving the original again leaves the copy where it was.
    api.save(Draft.of({"pages": [{"id": "dos"}]}), base_revision=1)
    assert _ok(api.client.get(f"{DOCS}/{copy['id']}"))["current_revision"] == 1


def test_a_never_saved_draft_duplicates_as_a_draft_with_the_name_asked(api: Api) -> None:
    copy = _ok(api.client.post(f"{api.doc_url}/duplicate", json={"name": "Otra"}), 201)

    assert (copy["name"], copy["status"], copy["current_revision"]) == ("Otra", "draft", None)


def test_a_long_name_still_fits_with_the_copy_suffix(api: Api) -> None:
    long = "x" * 200
    _ok(api.client.patch(api.doc_url, json={"name": long}))

    copy = _ok(api.client.post(f"{api.doc_url}/duplicate", json={}), 201)

    assert len(copy["name"]) == 200
    assert copy["name"].endswith(" (copia)")


# Folders


def test_folders_nest_and_list_by_parent(api: Api) -> None:
    clients = _ok(api.client.post(FOLDERS, json={"name": "Clientes"}), 201)
    acme = _ok(api.client.post(FOLDERS, json={"name": "Acme", "parent_id": clients["id"]}), 201)

    assert [f["id"] for f in _ok(api.client.get(FOLDERS))] == [clients["id"]]
    inside = _ok(api.client.get(FOLDERS, params={"parent_id": clients["id"]}))
    assert [f["id"] for f in inside] == [acme["id"]]


def test_a_folder_cannot_go_inside_itself_or_its_subfolders(api: Api) -> None:
    a = _ok(api.client.post(FOLDERS, json={"name": "A"}), 201)
    b = _ok(api.client.post(FOLDERS, json={"name": "B", "parent_id": a["id"]}), 201)
    c = _ok(api.client.post(FOLDERS, json={"name": "C", "parent_id": b["id"]}), 201)

    for target in (a, c):
        response = api.client.patch(f"{FOLDERS}/{a['id']}", json={"parent_id": target["id"]})
        assert response.status_code == 409, target["name"]

    moved = _ok(api.client.patch(f"{FOLDERS}/{c['id']}", json={"move_to_root": True}))
    assert moved["parent_id"] is None
    assert _ok(api.client.patch(f"{FOLDERS}/{a['id']}", json={"parent_id": c["id"]}))


def test_only_an_empty_folder_is_deleted_and_the_trash_counts(api: Api) -> None:
    folder = _ok(api.client.post(FOLDERS, json={"name": "Clientes"}), 201)
    _ok(api.client.patch(api.doc_url, json={"folder_id": folder["id"]}))
    _ok(api.client.post(f"{api.doc_url}/trash"))

    assert api.client.delete(f"{FOLDERS}/{folder['id']}").status_code == 409

    _ok(api.client.post(f"{api.doc_url}/restore"))
    _ok(api.client.patch(api.doc_url, json={"move_to_root": True}))
    assert api.client.delete(f"{FOLDERS}/{folder['id']}").status_code == 204
    assert _ok(api.client.get(FOLDERS)) == []


def test_another_accounts_folder_cannot_be_used_renamed_or_deleted(api: Api, db: Session) -> None:
    folder = _ok(api.client.post(FOLDERS, json={"name": "Ana"}), 201)
    _sign_in_as_luis(api, db)
    url = f"{FOLDERS}/{folder['id']}"

    assert api.client.patch(url, json={"name": "Luis"}).status_code == 404
    assert api.client.delete(url).status_code == 404
    assert api.client.get(FOLDERS, params={"parent_id": folder["id"]}).status_code == 404
    assert api.client.post(DOCS, json=NEW | {"folder_id": folder["id"]}).status_code == 404
    assert (
        api.client.post(FOLDERS, json={"name": "x", "parent_id": folder["id"]}).status_code == 404
    )


def test_the_list_signs_each_saved_documents_thumbnail(api: Api) -> None:
    """The library shows each card's picture without opening every document."""
    draft = _ok(api.client.post(DOCS, json=NEW), 201)
    draft_saved = Draft.of()
    api.save(draft_saved)

    items = _ok(api.client.get(DOCS))["items"]
    thumbnails = {item["id"]: item["thumbnail"] for item in items}

    assert thumbnails[draft["id"]] is None
    saved = thumbnails[str(api.document.id)]
    assert api.store.files[api.store.key_of(saved["url"])] == draft_saved.thumbnail
    assert saved["mime_type"] == "image/png"


def test_a_save_without_thumbnail_lists_without_one(api: Api) -> None:
    draft = Draft.of()
    draft.thumbnail = None
    api.save(draft)

    (item,) = _ok(api.client.get(DOCS))["items"]
    assert item["thumbnail"] is None
