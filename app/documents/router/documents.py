import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.documents import service
from app.documents.models import DocumentStatus
from app.documents.router.responses import MINE, Db, MaybeStore, SignedIn, not_found
from app.documents.schemas import (
    PAGE_MAX_SIZE,
    SEARCH_MAX_LENGTH,
    DocumentCreate,
    DocumentDuplicate,
    DocumentPage,
    DocumentResponse,
    DocumentUpdate,
)

router = APIRouter(prefix="/documents")


@router.get(
    "",
    response_model=DocumentPage,
    summary="List and search documents",
    description="Most recently changed first. Without status: drafts and active documents.",
    responses=MINE,
)
def list_documents(
    current: SignedIn,
    db: Db,
    store: MaybeStore,
    status_: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    folder_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=SEARCH_MAX_LENGTH)] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX_SIZE)] = 50,
) -> DocumentPage:
    try:
        return service.list_documents(
            db,
            store,
            current.account_id,
            status=status_,
            folder_id=folder_id,
            q=q,
            cursor=cursor,
            limit=limit,
        )
    except service.InvalidCursor:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid cursor."
        ) from None


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentResponse,
    summary="Create an empty document",
    responses=MINE,
)
def create_document(body: DocumentCreate, current: SignedIn, db: Db) -> DocumentResponse:
    try:
        return service.create_document(db, current.account_id, body)
    except service.FolderNotFound:
        raise not_found() from None


@router.get(
    "/{document_id}", response_model=DocumentResponse, summary="Get a document", responses=MINE
)
def read_document(document_id: uuid.UUID, current: SignedIn, db: Db) -> DocumentResponse:
    try:
        return service.read_document(db, current.account_id, document_id)
    except service.DocumentNotFound:
        raise not_found() from None


@router.patch(
    "/{document_id}",
    response_model=DocumentResponse,
    summary="Rename a document or move it to another folder",
    responses=MINE,
)
def update_document(
    document_id: uuid.UUID, body: DocumentUpdate, current: SignedIn, db: Db
) -> DocumentResponse:
    try:
        return service.update_document(db, current.account_id, document_id, body)
    except (service.DocumentNotFound, service.FolderNotFound):
        raise not_found() from None


@router.post(
    "/{document_id}/duplicate",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentResponse,
    summary="Duplicate a document at its current revision",
    responses=MINE | {status.HTTP_409_CONFLICT: {"description": "A file of the document is gone."}},
)
def duplicate_document(
    document_id: uuid.UUID, body: DocumentDuplicate, current: SignedIn, db: Db
) -> DocumentResponse:
    try:
        return service.duplicate_document(db, current.account_id, document_id, body)
    except service.DocumentNotFound:
        raise not_found() from None
    except service.DocumentUnavailable:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="A file of this document is no longer available."
        ) from None


@router.post(
    "/{document_id}/trash",
    response_model=DocumentResponse,
    summary="Move a document to the trash",
    description="It is deleted for good 30 days later. Safe to repeat.",
    responses=MINE,
)
def trash_document(document_id: uuid.UUID, current: SignedIn, db: Db) -> DocumentResponse:
    try:
        return service.trash_document(db, current.account_id, document_id)
    except service.DocumentNotFound:
        raise not_found() from None


@router.post(
    "/{document_id}/restore",
    response_model=DocumentResponse,
    summary="Take a document out of the trash",
    responses=MINE,
)
def restore_document(document_id: uuid.UUID, current: SignedIn, db: Db) -> DocumentResponse:
    try:
        return service.restore_document(db, current.account_id, document_id)
    except service.DocumentNotFound:
        raise not_found() from None
