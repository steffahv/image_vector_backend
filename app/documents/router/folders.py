import uuid

from fastapi import APIRouter, HTTPException, Response, status

from app.documents import service
from app.documents.router.responses import MINE, Db, SignedIn, not_found
from app.documents.schemas import FolderCreate, FolderResponse, FolderUpdate

router = APIRouter(prefix="/folders")


@router.get(
    "",
    response_model=list[FolderResponse],
    summary="List the folders inside a folder",
    description="Without parent_id, the top-level folders.",
    responses=MINE,
)
def list_folders(
    current: SignedIn, db: Db, parent_id: uuid.UUID | None = None
) -> list[FolderResponse]:
    try:
        return service.list_folders(db, current.account_id, parent_id)
    except service.FolderNotFound:
        raise not_found() from None


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FolderResponse,
    summary="Create a folder",
    responses=MINE,
)
def create_folder(body: FolderCreate, current: SignedIn, db: Db) -> FolderResponse:
    try:
        return service.create_folder(db, current.account_id, body)
    except service.FolderNotFound:
        raise not_found() from None


@router.patch(
    "/{folder_id}",
    response_model=FolderResponse,
    summary="Rename or move a folder",
    responses=MINE | {status.HTTP_409_CONFLICT: {"description": "It would end up inside itself."}},
)
def update_folder(
    folder_id: uuid.UUID, body: FolderUpdate, current: SignedIn, db: Db
) -> FolderResponse:
    try:
        return service.update_folder(db, current.account_id, folder_id, body)
    except service.FolderNotFound:
        raise not_found() from None
    except service.FolderCycle:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="A folder cannot go inside itself."
        ) from None


@router.delete(
    "/{folder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete an empty folder",
    responses=MINE | {status.HTTP_409_CONFLICT: {"description": "The folder is not empty."}},
)
def delete_folder(folder_id: uuid.UUID, current: SignedIn, db: Db) -> Response:
    try:
        service.delete_folder(db, current.account_id, folder_id)
    except service.FolderNotFound:
        raise not_found() from None
    except service.FolderNotEmpty:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The folder is not empty.") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
