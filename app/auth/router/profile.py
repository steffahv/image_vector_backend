from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from app.auth.models import AuthUser
from app.auth.schemas import CurrentUserResponse, ProfileUpdate
from app.auth.service import (
    CurrentUser,
    NoUploadedPhoto,
    get_current_user,
    photo_download,
    remove_photo,
    set_photo,
    update_name,
)
from app.documents.router.responses import STORAGE_UNAVAILABLE, Db, Store
from app.storage import service as storage

router = APIRouter(prefix="/profile")

SignedIn = Annotated[CurrentUser, Depends(get_current_user)]
NOT_SIGNED_IN: dict[int | str, dict[str, Any]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not signed in."}
}
# The signed URL lasts 10 minutes: the browser may reuse the redirect for less than that.
PHOTO_CACHE = "private, max-age=300"


async def photo_bytes(request: Request) -> bytes:
    """The request body, read in chunks and cut one byte past the limit."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > storage.PHOTO_MAX_BYTES:
        raise _too_large()
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > storage.PHOTO_MAX_BYTES:
            raise _too_large()
    return bytes(data)


def _too_large() -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="The photo may be up to 2 MB.")


def _answer(user: AuthUser, current: CurrentUser) -> CurrentUserResponse:
    return CurrentUserResponse(
        user_id=user.id,
        account_id=current.account_id,
        email=user.email,
        name=user.name,
        image_url=user.image_url,
    )


@router.patch(
    "",
    response_model=CurrentUserResponse,
    summary="Change the name",
    responses=NOT_SIGNED_IN,
)
def change_name(body: ProfileUpdate, current: SignedIn, db: Db) -> CurrentUserResponse:
    return _answer(update_name(db, current.user_id, body.name), current)


@router.put(
    "/image",
    response_model=CurrentUserResponse,
    summary="Upload the profile photo",
    description=(
        "The raw image as the body. PNG, JPEG or WebP, checked by its content, up to 2 MB and "
        "4096 pixels on each side. "
        "Replaces the previous photo, also one that came from Google."
    ),
    responses=NOT_SIGNED_IN
    | STORAGE_UNAVAILABLE
    | {
        status.HTTP_413_CONTENT_TOO_LARGE: {"description": "Larger than 2 MB."},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"description": "Not a PNG, JPEG or WebP."},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "Over 4096 pixels on a side."},
    },
)
def upload_photo(
    current: SignedIn,
    db: Db,
    store: Store,
    data: Annotated[bytes, Depends(photo_bytes)],
) -> CurrentUserResponse:
    try:
        return _answer(set_photo(db, store, current.user_id, data), current)
    except storage.PhotoTooLarge:
        raise _too_large() from None
    except storage.PhotoNotSupported:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Use a PNG, JPEG or WebP image."
        ) from None
    except storage.PhotoTooBig:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The photo may be up to 4096 pixels on each side.",
        ) from None
    except storage.ObjectStoreError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="File storage is not available."
        ) from None


@router.delete(
    "/image",
    response_model=CurrentUserResponse,
    summary="Remove the profile photo",
    description="Safe to repeat.",
    responses=NOT_SIGNED_IN | STORAGE_UNAVAILABLE,
)
def delete_photo(current: SignedIn, db: Db, store: Store) -> CurrentUserResponse:
    try:
        return _answer(remove_photo(db, store, current.user_id), current)
    except storage.ObjectStoreError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="File storage is not available."
        ) from None


@router.get(
    "/image",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    summary="Show the uploaded profile photo",
    description="Redirects to a signed URL valid for 10 minutes. This is what image_url points to.",
    responses=NOT_SIGNED_IN
    | STORAGE_UNAVAILABLE
    | {status.HTTP_404_NOT_FOUND: {"description": "No uploaded photo."}},
)
def show_photo(current: SignedIn, store: Store) -> RedirectResponse:
    try:
        url = photo_download(store, current.user_id, current.image_url)
    except NoUploadedPhoto:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No uploaded photo.") from None
    return RedirectResponse(
        url, status_code=status.HTTP_302_FOUND, headers={"Cache-Control": PHOTO_CACHE}
    )
