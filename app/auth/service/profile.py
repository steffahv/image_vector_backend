"""The editable profile (VEC-53): the name and the photo of the signed-in user.

A photo uploaded here lives in storage, private; `image_url` then points to our own route, which
answers with a short-lived signed URL. Its `v` changes with every photo, so the browser never
shows a cached old one. A photo that came from Google is a plain URL and is only forgotten.
Signing in with Google again does not bring it back: Google's picture is only used the first time.
"""

import hashlib
import uuid
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.auth.models import AuthUser
from app.core.config import get_settings
from app.storage import service as storage

PHOTO_PATH = "/api/v1/auth/profile/image"
VERSION_LENGTH = 16


class NoUploadedPhoto(Exception):
    """The user has no photo of ours: none, or one that came from Google."""


def update_name(db: Session, user_id: uuid.UUID, name: str) -> AuthUser:
    user = db.get_one(AuthUser, user_id)
    user.name = name
    return _commit(db, user)


def set_photo(db: Session, store: storage.ObjectStore, user_id: uuid.UUID, data: bytes) -> AuthUser:
    """Checks the photo before storing anything: raises `storage.PhotoTooLarge`, `PhotoTooBig`
    or `PhotoNotSupported`."""
    storage.store_profile_photo(store, user_id, data)
    user = db.get_one(AuthUser, user_id)
    version = hashlib.sha256(data).hexdigest()[:VERSION_LENGTH]
    user.image_url = f"{_photo_url()}?v={version}"
    return _commit(db, user)


def remove_photo(db: Session, store: storage.ObjectStore, user_id: uuid.UUID) -> AuthUser:
    """Safe to repeat."""
    user = db.get_one(AuthUser, user_id)
    if _is_uploaded(user.image_url):
        storage.delete_profile_photo(store, user_id)
    user.image_url = None
    return _commit(db, user)


def photo_download(store: storage.ObjectStore, user_id: uuid.UUID, image_url: str | None) -> str:
    """A signed URL to the user's uploaded photo."""
    if not _is_uploaded(image_url):
        raise NoUploadedPhoto(str(user_id))
    return storage.sign_profile_photo(store, user_id)


def _photo_url() -> str:
    return f"{get_settings().api_url}{PHOTO_PATH}"


def _is_uploaded(image_url: str | None) -> bool:
    """By its path, not its host: a photo uploaded before the API moved is still ours."""
    return image_url is not None and urlsplit(image_url).path == PHOTO_PATH


def _commit(db: Session, user: AuthUser) -> AuthUser:
    db.flush()
    db.commit()
    return user
