"""Emptying the trash after 30 days (VEC-43).

Runs as the platform role with Ana's account set, as the worker does for her workspace. The
risks: deleting a document still in its 30 days, or an active one; freeing files a duplicate
still uses; losing agent and billing history; and one bad document stopping the whole run.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.core.db import PLATFORM_ROLE
from app.documents import service
from app.documents.models import (
    Document,
    DocumentRevision,
    DocumentStatus,
    DocumentVersion,
    ShareLink,
)
from app.storage.models import DocumentSave, StoredObject, WorkspaceQuota
from tests.agent_factories import make_conversation
from tests.conftest import as_role
from tests.document_api import Api, Draft

DOCS = "/api/v1/documents"
NEW = {"name": "Otro", "format": "a4", "width": 595, "height": 842}
NOW = datetime.now(UTC)
THIRTY_DAYS_AGO = NOW - timedelta(days=30)


def _trash(api: Api, document_id: object, days_ago: int) -> None:
    assert api.client.post(f"{DOCS}/{document_id}/trash").status_code == 200
    api.db.execute(
        update(Document)
        .where(Document.id == document_id)
        .values(deleted_at=NOW - timedelta(days=days_ago))
    )


def _exists(db: Session, document_id: object) -> bool:
    return db.get(Document, document_id, populate_existing=True) is not None


def _files_in_use_of(api: Api) -> set[object]:
    return set(api.db.scalars(select(DocumentRevision.json_object_id)))


def _unreferenced(api: Api) -> set[object]:
    api.db.expire_all()
    return set(
        api.db.scalars(select(StoredObject.id).where(StoredObject.unreferenced_since.is_not(None)))
    )


def test_a_document_past_thirty_days_goes_with_everything_it_had(api: Api) -> None:
    document_id = api.document.id  # read now: the row is gone after the purge
    api.save(Draft.of())
    api.client.post(f"{api.doc_url}/versions", json={"source": "manual"})
    api.client.post(f"{api.doc_url}/share-links", json={})
    files = {
        row
        for revision in api.db.scalars(select(DocumentRevision))
        for row in (revision.json_object_id, revision.thumbnail_object_id)
    }
    _trash(api, document_id, days_ago=31)

    service.purge_trash(api.db, older_than=THIRTY_DAYS_AGO)

    assert not _exists(api.db, document_id)
    for model in (DocumentRevision, DocumentVersion, ShareLink, DocumentSave):
        assert api.count(model) == 0, model.__name__
    # Its files are left to storage's cleanup, which deletes them after its own wait.
    assert files <= _unreferenced(api)


def test_documents_still_within_thirty_days_and_active_ones_stay(api: Api) -> None:
    document_id = api.document.id  # read now: the row is gone after the purge
    api.save(Draft.of())
    recent = api.client.post(DOCS, json=NEW).json()
    _trash(api, recent["id"], days_ago=29)

    service.purge_trash(api.db, older_than=THIRTY_DAYS_AGO)

    assert _exists(api.db, document_id)
    assert _exists(api.db, recent["id"])
    assert _unreferenced(api) == set()


def test_a_never_saved_draft_in_the_trash_is_purged_too(api: Api) -> None:
    document_id = api.document.id  # read now: the row is gone after the purge
    _trash(api, document_id, days_ago=40)

    service.purge_trash(api.db, older_than=THIRTY_DAYS_AGO)

    assert not _exists(api.db, document_id)


def test_files_a_duplicate_still_uses_are_not_freed(api: Api) -> None:
    document_id = api.document.id  # read now: the row is gone after the purge
    api.save(Draft.of())
    copy = api.client.post(f"{api.doc_url}/duplicate", json={}).json()
    shared = _files_in_use_of(api)
    _trash(api, document_id, days_ago=31)

    service.purge_trash(api.db, older_than=THIRTY_DAYS_AGO)

    assert not _exists(api.db, document_id)
    assert _exists(api.db, copy["id"])
    assert shared & _unreferenced(api) == set()
    assert api.client.get(f"{DOCS}/{copy['id']}/content").status_code == 200


def test_a_document_with_agent_history_stays_and_the_rest_are_purged(api: Api, db: Session) -> None:
    document_id = api.document.id  # read now: the row is gone after the purge
    api.save(Draft.of())
    other = api.client.post(DOCS, json=NEW).json()
    # Written as the agent would; the platform role cannot write agent tables.
    db.execute(text("RESET ROLE"))
    make_conversation(db, api.document)
    as_role(db, PLATFORM_ROLE)
    _trash(api, document_id, days_ago=31)
    _trash(api, other["id"], days_ago=31)

    service.purge_trash(api.db, older_than=THIRTY_DAYS_AGO)

    kept = db.get(Document, document_id, populate_existing=True)
    assert kept is not None and kept.status == DocumentStatus.TRASH
    assert api.count(DocumentRevision) == 1
    assert not _exists(db, other["id"])


def test_a_workspace_without_quota_does_not_break_the_job(api: Api, db: Session) -> None:
    _trash(api, api.document.id, days_ago=40)
    db.execute(text("RESET ROLE"))
    db.execute(delete(WorkspaceQuota).where(WorkspaceQuota.workspace_id == api.workspace.id))
    as_role(db, PLATFORM_ROLE)

    service.purge_trash(db, older_than=THIRTY_DAYS_AGO)

    assert db.scalar(select(func.count()).select_from(Document)) == 1
