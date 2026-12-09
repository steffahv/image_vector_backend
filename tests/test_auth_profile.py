"""The editable profile (VEC-53): name and photo of the signed-in user.

Runs as the platform role, the service's own rights on auth.users.

The risks: a file that is not an image (or is too heavy) reaching the bucket, a key built from
what the user sent, one user's photo shown to another, and a Google photo lost or brought back.
"""

from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.models import AuthUser
from app.auth.service import CurrentUser, get_current_user
from app.core.config import get_settings
from app.core.db import PLATFORM_ROLE, get_db, set_current_account
from app.documents.router.responses import object_store
from app.main import app
from app.storage.service import PHOTO_MAX_BYTES
from app.storage.service.profile_photos import PHOTO_MAX_SIDE
from tests.conftest import as_role
from tests.factories import make_account
from tests.fake_storage import MemoryObjectStore

PROFILE = "/api/v1/auth/profile"
PHOTO = f"{PROFILE}/image"
GOOGLE_PHOTO = "https://lh3.googleusercontent.com/a/photo"


def _image(kind: str = "PNG", size: tuple[int, int] = (8, 8)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, kind)
    return buffer.getvalue()


class Client:
    def __init__(self, db: Session, store: MemoryObjectStore) -> None:
        self.db = db
        self.store = store
        self.user: AuthUser | None = None
        self.http = TestClient(
            app, base_url="https://testserver", headers={"Origin": get_settings().frontend_url}
        )

    def sign_in(self, email: str, image_url: str | None = None) -> AuthUser:
        """Create the user as the test user, then act as the platform role, as the service."""
        self.db.execute(text("RESET ROLE"))
        account = make_account(self.db, email)
        user = self.db.get_one(AuthUser, account.auth_user_id)
        user.image_url = image_url
        self.db.flush()
        as_role(self.db, PLATFORM_ROLE)

        def current() -> CurrentUser:
            # Read the row every time, as get_current_user does from the session.
            set_current_account(self.db, account.id)
            self.db.refresh(user)
            return CurrentUser(user.id, account.id, user.email, user.name, user.image_url)

        app.dependency_overrides[get_current_user] = current
        self.user = user
        return user

    def put_photo(self, data: bytes, content_type: str = "image/png") -> Any:
        return self.http.put(PHOTO, content=data, headers={"content-type": content_type})


@pytest.fixture
def client(db: Session) -> Iterator[Client]:
    store = MemoryObjectStore()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[object_store] = lambda: store
    try:
        yield Client(db, store)
    finally:
        app.dependency_overrides.clear()


def test_the_name_is_changed_trimmed_and_answered_as_the_user(client: Client) -> None:
    user = client.sign_in("ana@example.com")

    response = client.http.patch(PROFILE, json={"name": "  Ana Torres  "})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Ana Torres"
    assert response.json()["user_id"] == str(user.id)
    client.db.refresh(user)
    assert user.name == "Ana Torres"


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_an_empty_or_too_long_name_is_refused(client: Client, name: str) -> None:
    client.sign_in("ana@example.com")

    assert client.http.patch(PROFILE, json={"name": name}).status_code == 422


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
def test_a_photo_is_stored_under_the_users_own_key_and_shown_signed(
    client: Client, kind: str
) -> None:
    user = client.sign_in("ana@example.com")
    data = _image(kind)

    response = client.put_photo(data, "application/octet-stream")

    assert response.status_code == 200, response.text
    assert client.store.files == {f"profiles/{user.id}": data}
    image_url = response.json()["image_url"]
    assert image_url.startswith(f"{get_settings().api_url}{PHOTO}?v=")
    shown = client.http.get(PHOTO, follow_redirects=False)
    assert shown.status_code == 302
    assert client.store.key_of(shown.headers["location"]) == f"profiles/{user.id}"


def test_a_new_photo_changes_the_url_so_the_old_one_is_not_cached(client: Client) -> None:
    client.sign_in("ana@example.com")

    first = client.put_photo(_image(size=(8, 8))).json()["image_url"]
    second = client.put_photo(_image(size=(9, 9))).json()["image_url"]

    assert first != second


def test_a_file_that_is_not_an_image_never_reaches_the_bucket(client: Client) -> None:
    client.sign_in("ana@example.com")

    for data, content_type in [
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/png"),
        (_image("GIF"), "image/gif"),
        (b"not an image", "image/png"),
    ]:
        assert client.put_photo(data, content_type).status_code == 415, content_type
    assert client.store.files == {}


def test_a_photo_past_two_megabytes_is_refused(client: Client) -> None:
    client.sign_in("ana@example.com")

    response = client.put_photo(b"\x89PNG" + b"0" * PHOTO_MAX_BYTES)

    assert response.status_code == 413
    assert client.store.files == {}


def test_a_small_file_with_a_huge_image_is_refused(client: Client) -> None:
    client.sign_in("ana@example.com")
    huge = _image(size=(PHOTO_MAX_SIDE + 1, 2))

    assert len(huge) < PHOTO_MAX_BYTES
    assert client.put_photo(huge).status_code == 422
    assert client.store.files == {}
    assert client.put_photo(_image(size=(PHOTO_MAX_SIDE, 2))).status_code == 200


def test_a_photo_uploaded_before_the_api_moved_is_still_removed(client: Client) -> None:
    user = client.sign_in("ana@example.com")
    client.put_photo(_image())
    user.image_url = f"https://old-api.example.com{PHOTO}?v=abc"
    client.db.flush()

    assert client.http.get(PHOTO, follow_redirects=False).status_code == 302
    client.http.delete(PHOTO)
    assert client.store.files == {}


def test_removing_the_photo_deletes_it_and_is_safe_to_repeat(client: Client) -> None:
    user = client.sign_in("ana@example.com")
    client.put_photo(_image())

    for _ in range(2):
        response = client.http.delete(PHOTO)
        assert response.status_code == 200, response.text
        assert response.json()["image_url"] is None
    assert client.store.files == {}
    assert f"profiles/{user.id}" in client.store.deleted
    assert client.http.get(PHOTO, follow_redirects=False).status_code == 404


def test_a_google_photo_is_replaced_or_forgotten_without_touching_the_bucket(
    client: Client,
) -> None:
    client.sign_in("ana@example.com", image_url=GOOGLE_PHOTO)

    # Nothing of ours to show: the editor uses Google's URL directly.
    assert client.http.get(PHOTO, follow_redirects=False).status_code == 404
    assert client.http.delete(PHOTO).json()["image_url"] is None
    assert client.store.deleted == []


def test_one_user_never_gets_another_users_photo(client: Client) -> None:
    client.sign_in("ana@example.com")
    client.put_photo(_image())
    luis = client.sign_in("luis@example.com")

    assert client.http.get(PHOTO, follow_redirects=False).status_code == 404
    client.put_photo(_image(size=(5, 5)))
    shown = client.http.get(PHOTO, follow_redirects=False)
    assert client.store.key_of(shown.headers["location"]) == f"profiles/{luis.id}"
    assert len(client.store.files) == 2


def test_every_profile_route_needs_a_session(client: Client) -> None:
    for method, body in [("PATCH", {"name": "x"}), ("PUT", None), ("DELETE", None), ("GET", None)]:
        response = client.http.request(method, PHOTO if body is None else PROFILE, json=body)
        assert response.status_code == 401, method
