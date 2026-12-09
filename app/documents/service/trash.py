"""Emptying the trash (VEC-43): the daily job deletes documents trashed before `older_than`.

Each document goes in its own savepoint with everything that hangs from it: share links,
versions, revisions and their images, and its saves. Files no revision uses any more are handed
to storage, whose own job deletes them later.

A document still pointed to by rows of other modules (the agent's runs and conversations, which
billing's usage and credit records point to in turn) cannot be deleted without losing that
history: the database refuses, and the document is skipped and stays in the trash.
"""

import logging
import uuid
from datetime import datetime

from sqlalchemy import CompoundSelect, delete, select, union
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.documents.models import (
    Document,
    DocumentRevision,
    DocumentStatus,
    DocumentVersion,
    RevisionImage,
    ShareLink,
    Workspace,
)
from app.storage import service as storage

logger = logging.getLogger(__name__)

BATCH_SIZE = 100


def purge_trash(db: Session, older_than: datetime) -> None:
    """For the workspaces the worker acts for. At most BATCH_SIZE documents per workspace per
    run; the next run takes the rest."""
    for workspace_id in db.scalars(select(Workspace.id).order_by(Workspace.id)).all():
        # Quota first, as every save does, so this never deadlocks with a save. A workspace
        # without one never stored a file: its drafts wait until it gets one.
        try:
            storage.lock_quota(db, workspace_id)
        except storage.QuotaMissing:
            continue
        expired = db.scalars(
            select(Document.id)
            .where(
                Document.workspace_id == workspace_id,
                Document.status == DocumentStatus.TRASH,
                Document.deleted_at < older_than,
            )
            .order_by(Document.deleted_at, Document.id)
            .limit(BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).all()
        for document_id in expired:
            try:
                with db.begin_nested():
                    _delete_document(db, workspace_id, document_id)
            except IntegrityError:
                logger.info("Document %s kept in the trash: other records point to it", document_id)
    db.flush()


def _delete_document(db: Session, workspace_id: uuid.UUID, document_id: uuid.UUID) -> None:
    files = set(db.scalars(_file_ids(workspace_id, document_id)))
    for model in (ShareLink, DocumentVersion, RevisionImage):
        db.execute(
            delete(model).where(
                model.workspace_id == workspace_id, model.document_id == document_id
            )
        )
    storage.delete_document_saves(db, workspace_id, document_id)
    # The document points to its current revision with a deferred key, so revisions go first.
    db.execute(
        delete(DocumentRevision).where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.document_id == document_id,
        )
    )
    db.execute(
        delete(Document).where(Document.workspace_id == workspace_id, Document.id == document_id)
    )
    # A duplicate shares its original's files: only those no revision uses any more are freed.
    if files:
        storage.mark_unreferenced(db, workspace_id, files - _still_used(db, workspace_id, files))


def _file_ids(workspace_id: uuid.UUID, document_id: uuid.UUID) -> CompoundSelect[tuple[uuid.UUID]]:
    """The files the document's revisions use."""
    revisions = (
        DocumentRevision.workspace_id == workspace_id,
        DocumentRevision.document_id == document_id,
    )
    return union(
        select(DocumentRevision.json_object_id).where(*revisions),
        select(DocumentRevision.thumbnail_object_id).where(
            *revisions, DocumentRevision.thumbnail_object_id.is_not(None)
        ),
        select(RevisionImage.image_object_id).where(
            RevisionImage.workspace_id == workspace_id, RevisionImage.document_id == document_id
        ),
    )


def _still_used(db: Session, workspace_id: uuid.UUID, files: set[uuid.UUID]) -> set[uuid.UUID]:
    """Of `files`, those another revision still uses. Looks up only these files, by the
    (workspace_id, object) indexes, never the whole workspace."""
    return set(
        db.scalars(
            union(
                select(DocumentRevision.json_object_id).where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.json_object_id.in_(files),
                ),
                select(DocumentRevision.thumbnail_object_id).where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.thumbnail_object_id.in_(files),
                ),
                select(RevisionImage.image_object_id).where(
                    RevisionImage.workspace_id == workspace_id,
                    RevisionImage.image_object_id.in_(files),
                ),
            )
        )
    )
