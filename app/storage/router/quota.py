from fastapi import APIRouter, status

from app.documents import service as documents
from app.documents.router.responses import Db, SignedIn
from app.storage import service
from app.storage.schemas import QuotaResponse

router = APIRouter()


@router.get(
    "/quota",
    response_model=QuotaResponse,
    summary="Get the space used and left",
    description=(
        "Of the account's workspace. An account that has not created anything yet gets the "
        "space it will have, with nothing used."
    ),
    responses={status.HTTP_401_UNAUTHORIZED: {"description": "Not signed in."}},
)
def read_quota(current: SignedIn, db: Db) -> QuotaResponse:
    workspace_id = documents.find_personal_workspace(db, current.account_id)
    quota = None if workspace_id is None else service.read_quota(db, workspace_id)
    if quota is None:
        return QuotaResponse(
            limit_bytes=documents.DEFAULT_STORAGE_BYTES, used_bytes=0, reserved_bytes=0
        )
    return QuotaResponse.model_validate(quota, from_attributes=True)
