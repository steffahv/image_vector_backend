"""Versions: the revisions a document keeps in its history (VEC-42, VEC-43).

Restoring publishes a version's revision again as the next revision: restoring revision 3 while 7
is current makes revision 8, a copy of 3. The revision that was current is kept as a `restore`
version, so the restore can be undone by restoring that one.

The editor asks for an `automatic` version while someone edits; at most one is kept every 10
minutes. Past the plan's limit, the oldest unprotected versions of the document are dropped.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.billing import service as billing
from app.documents.models import Document, DocumentVersion, VersionSource, Workspace
from app.documents.schemas import VersionCreate, VersionResponse, VersionRestoreResponse
from app.documents.service.access import lock_document, lock_quota, own_document_workspace
from app.documents.service.revisions import publish_revision, revision_files
from app.storage import service as storage

AUTOMATIC_EVERY = timedelta(minutes=10)
# The editor only asks for these; the agent and restores keep their own versions.
EDITOR_SOURCES = {VersionSource.AUTOMATIC, VersionSource.MANUAL}


class VersionNotFound(Exception):
    pass


class NothingToKeep(Exception):
    """The document was never saved, so it has no revision to keep."""


class SourceNotAllowed(Exception):
    """Only the agent keeps `pre_agent` versions and only restoring keeps `restore` ones."""


@dataclass
class RestoreConflict(Exception):
    """Another revision was saved since the one on the editor's screen."""

    current_revision: int


class VersionUnavailable(Exception):
    """A file of the version is gone, so it cannot be restored."""


def restore_version(
    db: Session,
    account_id: uuid.UUID,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    base_revision: int,
) -> VersionRestoreResponse:
    workspace_id = own_document_workspace(db, account_id, document_id)
    lock_quota(db, workspace_id)
    document = lock_document(db, workspace_id, document_id)
    version = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.workspace_id == workspace_id,
            DocumentVersion.document_id == document_id,
        )
    )
    if version is None:
        raise VersionNotFound(str(version_id))
    current = document.current_revision
    if current is None or base_revision != current:
        raise RestoreConflict(current or 0)

    undo = DocumentVersion(
        workspace_id=workspace_id,
        document_id=document_id,
        revision=current,
        source=VersionSource.RESTORE,
        label=None,
    )
    db.add(undo)
    files = revision_files(db, workspace_id, document_id, version.revision)
    try:
        revision = publish_revision(db, document, files, account_id)
    except storage.ObjectUnavailable:
        raise VersionUnavailable(str(version_id)) from None
    _prune(db, workspace_id, billing.version_limit(db, account_id), document_id)
    response = VersionRestoreResponse(revision=revision, undo_version_id=undo.id)
    db.commit()
    return response


def list_versions(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID
) -> list[VersionResponse]:
    """Newest first."""
    workspace_id = own_document_workspace(db, account_id, document_id)
    versions = db.scalars(
        select(DocumentVersion)
        .where(
            DocumentVersion.workspace_id == workspace_id,
            DocumentVersion.document_id == document_id,
        )
        .order_by(DocumentVersion.created_at.desc(), DocumentVersion.id.desc())
    )
    return [_response(version) for version in versions]


def create_version(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID, body: VersionCreate
) -> VersionResponse:
    """Keep the current revision. An `automatic` one younger than 10 minutes, or one already
    kept for this revision, is answered instead of keeping another."""
    if body.source not in EDITOR_SOURCES:
        raise SourceNotAllowed(body.source)
    workspace_id = own_document_workspace(db, account_id, document_id)
    document = lock_document(db, workspace_id, document_id)
    if document.current_revision is None:
        raise NothingToKeep(str(document_id))
    if body.source == VersionSource.AUTOMATIC:
        recent = _recent_automatic(db, document)
        if recent is not None:
            return _response(recent)
    version = DocumentVersion(
        workspace_id=workspace_id,
        document_id=document_id,
        revision=document.current_revision,
        source=body.source,
        label=body.label,
    )
    db.add(version)
    db.flush()
    _prune(db, workspace_id, billing.version_limit(db, account_id), document_id)
    db.refresh(version)
    response = _response(version)
    db.commit()
    return response


def prune_versions(db: Session) -> None:
    """The daily job: drop versions past each document's plan limit, for the workspaces the
    worker acts for. Also catches documents that kept versions under a bigger plan."""
    for workspace in db.scalars(select(Workspace).order_by(Workspace.id)).all():
        _prune(db, workspace.id, billing.version_limit(db, workspace.owner_id))
    db.flush()


def _recent_automatic(db: Session, document: Document) -> DocumentVersion | None:
    return db.scalar(
        select(DocumentVersion)
        .where(
            DocumentVersion.workspace_id == document.workspace_id,
            DocumentVersion.document_id == document.id,
            or_(
                DocumentVersion.revision == document.current_revision,
                (DocumentVersion.source == VersionSource.AUTOMATIC)
                & (DocumentVersion.created_at > func.now() - AUTOMATIC_EVERY),
            ),
        )
        .order_by(DocumentVersion.created_at.desc(), DocumentVersion.id.desc())
        .limit(1)
    )


def _prune(
    db: Session, workspace_id: uuid.UUID, limit: int, document_id: uuid.UUID | None = None
) -> None:
    """Keep each document's newest `limit` versions; older ones go unless still protected."""
    rank = (
        func.row_number()
        .over(
            partition_by=DocumentVersion.document_id,
            order_by=(DocumentVersion.created_at.desc(), DocumentVersion.id.desc()),
        )
        .label("rank")
    )
    ranked = select(DocumentVersion.id, rank).where(DocumentVersion.workspace_id == workspace_id)
    if document_id is not None:
        ranked = ranked.where(DocumentVersion.document_id == document_id)
    past_limit = ranked.subquery()
    db.execute(
        delete(DocumentVersion).where(
            DocumentVersion.id.in_(select(past_limit.c.id).where(past_limit.c.rank > limit)),
            or_(
                DocumentVersion.protected_until.is_(None),
                DocumentVersion.protected_until <= func.now(),
            ),
        )
    )


def _response(version: DocumentVersion) -> VersionResponse:
    return VersionResponse.model_validate(version, from_attributes=True)
