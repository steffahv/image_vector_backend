"""Share links (VEC-43): a public, read-only link to a document's current revision.

The link carries a random token; the database keeps only its SHA-256, so a leaked table does not
open anything. Reading a shared document needs no account: the token's hash is put in
`app.share_token_hash` for that request, and the `shared_link_read` policies (migration 0020)
show only that link's document and files, never a write.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.documents.models import Document, DocumentStatus, ShareLink
from app.documents.schemas import (
    SharedDocumentResponse,
    ShareLinkCreate,
    ShareLinkCreatedResponse,
    ShareLinkResponse,
)
from app.documents.service.access import lock_document, own_document_workspace
from app.documents.service.open import signed_revision
from app.storage import service as storage

SHARE_TOKEN_SETTING = "app.share_token_hash"
TOKEN_BYTES = 32


class ShareLinkNotFound(Exception):
    """Unknown, disabled or expired: all answered as 404, so a token cannot be probed."""


class NothingToShare(Exception):
    """The document was never saved, so a link would open nothing."""


class ExpiryInThePast(Exception):
    pass


def create_share_link(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID, body: ShareLinkCreate
) -> ShareLinkCreatedResponse:
    if body.expires_at is not None and body.expires_at <= datetime.now(UTC):
        raise ExpiryInThePast(str(body.expires_at))
    workspace_id = own_document_workspace(db, account_id, document_id)
    if lock_document(db, workspace_id, document_id).current_revision is None:
        raise NothingToShare(str(document_id))
    token = secrets.token_urlsafe(TOKEN_BYTES)
    link = ShareLink(
        workspace_id=workspace_id,
        document_id=document_id,
        token_hash=_hash(token),
        active=True,
        allows_download=body.allows_download,
        expires_at=body.expires_at,
    )
    db.add(link)
    db.flush()
    db.refresh(link)
    response = ShareLinkCreatedResponse(**_response(link).model_dump(), token=token)
    db.commit()
    return response


def list_share_links(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID
) -> list[ShareLinkResponse]:
    """Newest first. Tokens are never listed: only their hash is stored."""
    workspace_id = own_document_workspace(db, account_id, document_id)
    links = db.scalars(
        select(ShareLink)
        .where(ShareLink.workspace_id == workspace_id, ShareLink.document_id == document_id)
        .order_by(ShareLink.created_at.desc(), ShareLink.id.desc())
    )
    return [_response(link) for link in links]


def disable_share_link(
    db: Session, account_id: uuid.UUID, document_id: uuid.UUID, link_id: uuid.UUID
) -> None:
    """Safe to repeat. A disabled link is kept, so the list still shows it was shared."""
    workspace_id = own_document_workspace(db, account_id, document_id)
    link = db.scalar(
        select(ShareLink)
        .where(
            ShareLink.id == link_id,
            ShareLink.workspace_id == workspace_id,
            ShareLink.document_id == document_id,
        )
        .with_for_update()
    )
    if link is None:
        raise ShareLinkNotFound(str(link_id))
    link.active = False
    db.commit()


def read_shared_document(
    db: Session, store: storage.ObjectStore, token: str
) -> SharedDocumentResponse:
    """The current revision of an active link's document, with signed URLs. No account."""
    db.execute(select(func.set_config(SHARE_TOKEN_SETTING, _hash(token).hex(), True)))
    link = db.scalar(
        select(ShareLink).where(
            ShareLink.token_hash == _hash(token),
            ShareLink.document_id == func.platform.shared_document_id(),
        )
    )
    document = None if link is None else db.get(Document, link.document_id)
    # Checked here too: the owner, if signed in, also sees their own document in the trash.
    if (
        link is None
        or document is None
        or document.status == DocumentStatus.TRASH
        or document.current_revision is None
    ):
        raise ShareLinkNotFound
    content = signed_revision(
        db, store, document.workspace_id, document.id, document.current_revision
    )
    return SharedDocumentResponse.model_validate(
        {
            "name": document.name,
            "width": document.width,
            "height": document.height,
            "revision": document.current_revision,
            "allows_download": link.allows_download,
        }
        | content
    )


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _response(link: ShareLink) -> ShareLinkResponse:
    return ShareLinkResponse.model_validate(link, from_attributes=True)
