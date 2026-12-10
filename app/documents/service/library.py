"""The account's documents (VEC-43): list and search, create, rename, move, duplicate, trash and
take out of the trash.

The trash only marks a document: it stays whole (revisions, versions, files) for 30 days, and
`purge_trash` deletes it after that.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Select, and_, func, or_, select, tuple_
from sqlalchemy.orm import Session

from app.documents.models import Document, DocumentRevision, DocumentStatus
from app.documents.schemas import (
    DocumentCreate,
    DocumentDuplicate,
    DocumentPage,
    DocumentResponse,
    DocumentUpdate,
    SignedFile,
)
from app.documents.schemas.document import NAME_MAX_LENGTH
from app.documents.service.access import lock_document, lock_quota, own_document_workspace
from app.documents.service.folders import own_folder
from app.documents.service.revisions import publish_revision, revision_files
from app.documents.service.workspaces import find_personal_workspace, personal_workspace
from app.storage import service as storage
from app.storage.models import ObjectStatus, StoredObject

COPY_SUFFIX = " (copia)"
CURSOR_SEPARATOR = "|"


class InvalidCursor(Exception):
    """A cursor this API did not hand out."""


class DocumentUnavailable(Exception):
    """A file of the document is gone, so it cannot be duplicated."""


def list_documents(
    db: Session,
    store: storage.ObjectStore | None,
    account_id: uuid.UUID,
    *,
    status: DocumentStatus | None,
    folder_id: uuid.UUID | None,
    q: str | None,
    cursor: str | None,
    limit: int,
) -> DocumentPage:
    """Most recently changed first. Without a status: drafts and active ones, not the trash."""
    after = _parse_cursor(cursor) if cursor else None
    workspace_id = find_personal_workspace(db, account_id)
    if workspace_id is None:
        return DocumentPage(items=[], next_cursor=None)
    query = select(Document).where(Document.workspace_id == workspace_id)
    query = query.where(
        Document.status == status if status else Document.status != DocumentStatus.TRASH
    )
    if folder_id is not None:
        query = query.where(Document.folder_id == folder_id)
    if q:
        query = query.where(Document.name.icontains(q, autoescape=True))
    documents = db.scalars(_page(query, after, limit)).all()
    shown = documents[:limit]
    thumbnails = _thumbnails(db, store, workspace_id, shown) if store else {}
    items = [
        _response(document).model_copy(update={"thumbnail": thumbnails.get(document.id)})
        for document in shown
    ]
    last = documents[limit - 1] if len(documents) > limit else None
    return DocumentPage(items=items, next_cursor=_cursor(last) if last else None)


def _thumbnails(
    db: Session,
    store: storage.ObjectStore,
    workspace_id: uuid.UUID,
    documents: Sequence[Document],
) -> dict[uuid.UUID, SignedFile]:
    """Each document's current thumbnail, signed in one query for the whole page.

    Only ready files are asked for, so one missing thumbnail leaves its card without a picture
    instead of failing the list.
    """
    heads = [(d.id, d.current_revision) for d in documents if d.current_revision is not None]
    if not heads:
        return {}
    rows = db.execute(
        select(DocumentRevision.document_id, DocumentRevision.thumbnail_object_id)
        .join(
            StoredObject,
            and_(
                StoredObject.workspace_id == DocumentRevision.workspace_id,
                StoredObject.id == DocumentRevision.thumbnail_object_id,
            ),
        )
        .where(
            DocumentRevision.workspace_id == workspace_id,
            tuple_(DocumentRevision.document_id, DocumentRevision.revision).in_(heads),
            StoredObject.status == ObjectStatus.READY,
        )
    ).all()
    if not rows:
        return {}
    signed = storage.sign_downloads(db, store, workspace_id, {object_id for _, object_id in rows})
    return {
        document_id: SignedFile(
            url=signed[object_id].url,
            expires_at=signed[object_id].expires_at,
            sha256=signed[object_id].sha256,
            size_bytes=signed[object_id].size_bytes,
            mime_type=signed[object_id].mime_type,
        )
        for document_id, object_id in rows
    }


def create_document(db: Session, account_id: uuid.UUID, body: DocumentCreate) -> DocumentResponse:
    """An empty draft: it has no revision until its first save."""
    workspace_id = personal_workspace(db, account_id)
    if body.folder_id is not None:
        own_folder(db, workspace_id, body.folder_id)
    document = Document(
        workspace_id=workspace_id,
        folder_id=body.folder_id,
        name=body.name,
        format=body.format,
        width=body.width,
        height=body.height,
        source=body.source,
        status=DocumentStatus.DRAFT,
    )
    return _commit(db, document)


def read_document(db: Session, account_id: uuid.UUID, document_id: uuid.UUID) -> DocumentResponse:
    own_document_workspace(db, account_id, document_id, include_trash=True)
    return _response(db.get_one(Document, document_id))


def update_document(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID, body: DocumentUpdate
) -> DocumentResponse:
    workspace_id = own_document_workspace(db, account_id, document_id)
    document = lock_document(db, workspace_id, document_id)
    if body.name is not None:
        document.name = body.name
    if body.move_to_root:
        document.folder_id = None
    elif body.folder_id is not None:
        document.folder_id = own_folder(db, workspace_id, body.folder_id).id
    return _commit(db, document)


def duplicate_document(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID, body: DocumentDuplicate
) -> DocumentResponse:
    """A new document at the original's current revision. It shares the stored files, so it
    takes no extra space until one of the two is saved again."""
    workspace_id = own_document_workspace(db, account_id, document_id)
    lock_quota(db, workspace_id)
    original = lock_document(db, workspace_id, document_id)
    copy = Document(
        workspace_id=workspace_id,
        folder_id=original.folder_id,
        name=body.name or _copy_name(original.name),
        format=original.format,
        width=original.width,
        height=original.height,
        source=original.source,
        status=DocumentStatus.DRAFT,
    )
    db.add(copy)
    db.flush()
    if original.current_revision is not None:
        files = revision_files(db, workspace_id, document_id, original.current_revision)
        try:
            publish_revision(db, copy, files, account_id)
        except storage.ObjectUnavailable:
            raise DocumentUnavailable(str(document_id)) from None
    return _commit(db, copy)


def trash_document(db: Session, account_id: uuid.UUID, document_id: uuid.UUID) -> DocumentResponse:
    """Safe to repeat: a document already in the trash keeps its first date."""
    document = _lock_any(db, account_id, document_id)
    if document.status != DocumentStatus.TRASH:
        document.status = DocumentStatus.TRASH
        document.deleted_at = func.now()
    return _commit(db, document)


def restore_document(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID
) -> DocumentResponse:
    """Back to what it was: a draft if it was never saved, active otherwise. Safe to repeat."""
    document = _lock_any(db, account_id, document_id)
    if document.status == DocumentStatus.TRASH:
        document.status = (
            DocumentStatus.DRAFT if document.current_revision is None else DocumentStatus.ACTIVE
        )
        document.deleted_at = None
    return _commit(db, document)


def _lock_any(db: Session, account_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    """The document locked, also when it is in the trash."""
    workspace_id = own_document_workspace(db, account_id, document_id, include_trash=True)
    return db.scalars(
        select(Document)
        .where(Document.id == document_id, Document.workspace_id == workspace_id)
        .with_for_update()
    ).one()


def _copy_name(name: str) -> str:
    return name[: NAME_MAX_LENGTH - len(COPY_SUFFIX)] + COPY_SUFFIX


def _page(
    query: Select[tuple[Document]], after: tuple[datetime, uuid.UUID] | None, limit: int
) -> Select[tuple[Document]]:
    if after is not None:
        updated_at, last_id = after
        query = query.where(
            or_(
                Document.updated_at < updated_at,
                and_(Document.updated_at == updated_at, Document.id < last_id),
            )
        )
    # One more than asked, to know whether there is a next page.
    return query.order_by(Document.updated_at.desc(), Document.id.desc()).limit(limit + 1)


def _cursor(document: Document) -> str:
    return f"{document.updated_at.isoformat()}{CURSOR_SEPARATOR}{document.id}"


def _parse_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        updated_at, last_id = cursor.split(CURSOR_SEPARATOR)
        moment = datetime.fromisoformat(updated_at)
        parsed = uuid.UUID(last_id)
    except ValueError:
        raise InvalidCursor(cursor) from None
    if moment.tzinfo is None:
        raise InvalidCursor(cursor)
    return moment, parsed


def _commit(db: Session, document: Document) -> DocumentResponse:
    db.add(document)
    db.flush()
    db.refresh(document)
    response = _response(document)
    db.commit()
    return response


def _response(document: Document) -> DocumentResponse:
    return DocumentResponse.model_validate(document, from_attributes=True)
