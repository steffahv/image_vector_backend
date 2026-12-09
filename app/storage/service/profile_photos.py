"""Profile photos (VEC-53): one file per user in the bucket, outside any workspace's quota.

The key is built from the user id, never from anything the user sent. The type is read from the
bytes: only PNG, JPEG and WebP, up to 2 MB. The bucket stays private: the photo is shown through
a short-lived signed URL.
"""

import uuid
from io import BytesIO

from PIL import Image, UnidentifiedImageError

from app.storage.service.file_checks import IMAGE_TYPES
from app.storage.service.object_store import MAX_SIGNED_URL_TTL, ObjectStore

PHOTO_MAX_BYTES = 2 * 1024 * 1024
PHOTO_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
# A few compressed megabytes can hold a huge image that every browser showing it would have to
# decode in full: far more than an avatar needs.
PHOTO_MAX_SIDE = 4096


class PhotoTooLarge(Exception):
    pass


class PhotoNotSupported(Exception):
    """Not an image, or not one of the accepted formats."""


class PhotoTooBig(Exception):
    """Wider or taller than PHOTO_MAX_SIDE pixels."""


def photo_type(data: bytes) -> str:
    """The media type of `data`, read from its bytes. Raises if it is not an accepted photo."""
    if len(data) > PHOTO_MAX_BYTES:
        raise PhotoTooLarge(str(len(data)))
    try:
        with Image.open(BytesIO(data)) as image:
            media_type = IMAGE_TYPES.get(image.format or "")
            size = image.size
            image.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as error:
        raise PhotoNotSupported("invalid_image") from error
    if media_type not in PHOTO_TYPES:
        raise PhotoNotSupported(str(media_type))
    if max(size) > PHOTO_MAX_SIDE:
        raise PhotoTooBig(f"{size[0]}x{size[1]}")
    return media_type


def store_profile_photo(store: ObjectStore, user_id: uuid.UUID, data: bytes) -> None:
    """Replace the user's photo. Checks it first, so a rejected file never reaches the bucket."""
    store.write(_key(user_id), data, content_type=photo_type(data))


def sign_profile_photo(store: ObjectStore, user_id: uuid.UUID) -> str:
    return store.sign_download(_key(user_id), expires_in=MAX_SIGNED_URL_TTL)


def delete_profile_photo(store: ObjectStore, user_id: uuid.UUID) -> None:
    store.delete(_key(user_id))


def _key(user_id: uuid.UUID) -> str:
    return f"profiles/{user_id}"
