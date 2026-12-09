import uuid

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from app.documents import service
from app.documents.router.responses import MINE, Db, SignedIn, not_found
from app.documents.router.saves import CONFLICT
from app.documents.schemas import (
    VersionCreate,
    VersionResponse,
    VersionRestore,
    VersionRestoreResponse,
)
from app.documents.schemas.save import SaveConflictResponse

router = APIRouter(prefix="/documents")


@router.get(
    "/{document_id}/versions",
    response_model=list[VersionResponse],
    summary="List the versions of a document",
    description="Newest first.",
    responses=MINE,
)
def list_versions(document_id: uuid.UUID, current: SignedIn, db: Db) -> list[VersionResponse]:
    try:
        return service.list_versions(db, current.account_id, document_id)
    except service.DocumentNotFound:
        raise not_found() from None


@router.post(
    "/{document_id}/versions",
    status_code=status.HTTP_201_CREATED,
    response_model=VersionResponse,
    summary="Keep the current revision as a version",
    description=(
        "`automatic` keeps at most one every 10 minutes and none if this revision is already "
        "kept: the existing version is answered instead. Past the plan's limit, the oldest "
        "unprotected versions are dropped."
    ),
    responses=MINE
    | {
        status.HTTP_409_CONFLICT: {"description": "The document was never saved."},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "Not automatic or manual."},
    },
)
def create_version(
    document_id: uuid.UUID, body: VersionCreate, current: SignedIn, db: Db
) -> VersionResponse:
    try:
        return service.create_version(db, current.account_id, document_id, body)
    except service.DocumentNotFound:
        raise not_found() from None
    except service.SourceNotAllowed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The editor keeps only automatic and manual versions.",
        ) from None
    except service.NothingToKeep:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="The document was never saved."
        ) from None


@router.post(
    "/{document_id}/versions/{version_id}/restore",
    response_model=VersionRestoreResponse,
    summary="Restore a version as a new revision",
    description=(
        "Publishes the version's revision again as the next revision: the number always goes "
        "up. The revision that was current is kept as a `restore` version (undo_version_id)."
    ),
    responses=MINE | CONFLICT,
)
def restore_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    body: VersionRestore,
    current: SignedIn,
    db: Db,
) -> VersionRestoreResponse | JSONResponse:
    try:
        return service.restore_version(
            db, current.account_id, document_id, version_id, body.base_revision
        )
    except (service.DocumentNotFound, service.VersionNotFound):
        raise not_found() from None
    except service.RestoreConflict as conflict:
        answer = SaveConflictResponse(
            detail="Another revision was saved meanwhile. Nothing was changed.",
            current_revision=conflict.current_revision,
        )
        return JSONResponse(answer.model_dump(), status_code=status.HTTP_409_CONFLICT)
    except service.VersionUnavailable:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="This version can no longer be restored."
        ) from None
