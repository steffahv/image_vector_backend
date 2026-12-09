import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Response, status

from app.documents import service
from app.documents.router.responses import (
    MINE,
    NOT_FOUND,
    STORAGE_UNAVAILABLE,
    Db,
    SignedIn,
    Store,
    not_found,
)
from app.documents.schemas import (
    SharedDocumentResponse,
    ShareLinkCreate,
    ShareLinkCreatedResponse,
    ShareLinkResponse,
)
from app.storage.service import ObjectUnavailable

router = APIRouter()

# Share tokens are random and short; anything longer is not one of ours.
TOKEN_MAX_LENGTH = 100


@router.post(
    "/documents/{document_id}/share-links",
    status_code=status.HTTP_201_CREATED,
    response_model=ShareLinkCreatedResponse,
    summary="Create a read-only share link",
    description="The token is shown only in this answer.",
    responses=MINE
    | {
        status.HTTP_409_CONFLICT: {"description": "The document was never saved."},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "expires_at is in the past."},
    },
)
def create_share_link(
    document_id: uuid.UUID, body: ShareLinkCreate, current: SignedIn, db: Db
) -> ShareLinkCreatedResponse:
    try:
        return service.create_share_link(db, current.account_id, document_id, body)
    except service.DocumentNotFound:
        raise not_found() from None
    except service.NothingToShare:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="The document was never saved."
        ) from None
    except service.ExpiryInThePast:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="expires_at is in the past."
        ) from None


@router.get(
    "/documents/{document_id}/share-links",
    response_model=list[ShareLinkResponse],
    summary="List the share links of a document",
    description="Newest first, also the disabled ones. Tokens are never shown again.",
    responses=MINE,
)
def list_share_links(document_id: uuid.UUID, current: SignedIn, db: Db) -> list[ShareLinkResponse]:
    try:
        return service.list_share_links(db, current.account_id, document_id)
    except service.DocumentNotFound:
        raise not_found() from None


@router.delete(
    "/documents/{document_id}/share-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Disable a share link",
    description="Safe to repeat.",
    responses=MINE,
)
def disable_share_link(
    document_id: uuid.UUID, link_id: uuid.UUID, current: SignedIn, db: Db
) -> Response:
    try:
        service.disable_share_link(db, current.account_id, document_id, link_id)
    except (service.DocumentNotFound, service.ShareLinkNotFound):
        raise not_found() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/shared/{token}",
    response_model=SharedDocumentResponse,
    summary="Read a shared document, without an account",
    description="Public and read-only. Disabled, expired and unknown links all answer 404.",
    responses=NOT_FOUND | STORAGE_UNAVAILABLE,
)
def read_shared_document(
    token: Annotated[str, Path(min_length=1, max_length=TOKEN_MAX_LENGTH)],
    db: Db,
    store: Store,
) -> SharedDocumentResponse:
    try:
        return service.read_shared_document(db, store, token)
    except service.ShareLinkNotFound:
        raise not_found() from None
    except ObjectUnavailable:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="A file of this document is not available."
        ) from None
