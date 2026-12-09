"""What storage drops when the documents module deletes a document for good (VEC-43).

Storage knows saves and files, not documents: the documents module says which document is gone
and which files no revision uses any more.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.storage.models import ByteReservation, DocumentSave, StoredObject, Upload
from app.storage.service.saves import now


def delete_document_saves(db: Session, workspace_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """The document's save requests, their uploads and the space those held.

    Called once the document is weeks in the trash, so its saves ended long ago; a reservation
    still held is also dropped, and the daily quota reconciliation recounts it.
    """
    saves = select(DocumentSave.id).where(
        DocumentSave.workspace_id == workspace_id, DocumentSave.document_id == document_id
    )
    uploads = select(Upload.id).where(
        Upload.workspace_id == workspace_id, Upload.save_id.in_(saves)
    )
    db.execute(
        delete(ByteReservation).where(
            ByteReservation.workspace_id == workspace_id, ByteReservation.upload_id.in_(uploads)
        )
    )
    db.execute(delete(Upload).where(Upload.workspace_id == workspace_id, Upload.id.in_(uploads)))
    db.execute(
        delete(DocumentSave).where(
            DocumentSave.workspace_id == workspace_id, DocumentSave.document_id == document_id
        )
    )


def mark_unreferenced(
    db: Session, workspace_id: uuid.UUID, object_ids: Collection[uuid.UUID]
) -> None:
    """No revision uses these files any more: the cleanup job deletes them after its wait."""
    db.execute(
        update(StoredObject)
        .where(
            StoredObject.workspace_id == workspace_id,
            StoredObject.id.in_(object_ids),
            StoredObject.unreferenced_since.is_(None),
        )
        .values(unreferenced_since=now())
    )
