"""Business logic for documents.

What goes here:
- Ownership and permission checks for every document operation.
- Transactional save: lock in a fixed order (quota, document, files), check the base
  revision, insert the new revision, move the head and update counters (VEC-31).
- Opening documents (VEC-42), folders, versions, trash and sharing (VEC-43).

Uses `app.storage.service` for files and quotas; never touches S3 directly.

One file per use case, imported here so other code imports from `app.documents.service`:
- access.py: ownership checks and the fixed lock order (quota, document, files).
- accounts.py: the product account of a signed-in user (used by auth).
- save.py: the transactional save (VEC-31).
- revisions.py: publishing a revision and reading its files (save and restore).
- open.py: opening a document with signed URLs (VEC-42).
- versions.py: list, keep, prune and restore versions (VEC-42, VEC-43).
- workspaces.py: the account's personal workspace, created with its quota on first use.
- library.py: list, search, create, rename, move, duplicate, trash and restore documents (VEC-43).
- folders.py: folders (VEC-43).
- trash.py: the daily job that empties the trash after 30 days (VEC-43).
- share_links.py: read-only share links and reading a shared document (VEC-43).
"""

from app.documents.service.access import DocumentNotFound
from app.documents.service.accounts import find_account_id, get_or_create_account
from app.documents.service.folders import (
    FolderCycle,
    FolderNotEmpty,
    FolderNotFound,
    create_folder,
    delete_folder,
    list_folders,
    update_folder,
)
from app.documents.service.library import (
    DocumentUnavailable,
    InvalidCursor,
    create_document,
    duplicate_document,
    list_documents,
    read_document,
    restore_document,
    trash_document,
    update_document,
)
from app.documents.service.open import open_document
from app.documents.service.save import (
    IdempotencyKeyReused,
    SaveConflict,
    SaveExpired,
    SaveFilesMissing,
    SaveNotFound,
    SaveRejected,
    commit_save,
    create_save,
    read_save,
)
from app.documents.service.share_links import (
    ExpiryInThePast,
    NothingToShare,
    ShareLinkNotFound,
    create_share_link,
    disable_share_link,
    list_share_links,
    read_shared_document,
)
from app.documents.service.trash import purge_trash
from app.documents.service.versions import (
    NothingToKeep,
    RestoreConflict,
    SourceNotAllowed,
    VersionNotFound,
    VersionUnavailable,
    create_version,
    list_versions,
    prune_versions,
    restore_version,
)
from app.documents.service.workspaces import DEFAULT_STORAGE_BYTES, find_personal_workspace

__all__ = [
    "DEFAULT_STORAGE_BYTES",
    "find_personal_workspace",
    "purge_trash",
    "ExpiryInThePast",
    "NothingToShare",
    "ShareLinkNotFound",
    "create_share_link",
    "disable_share_link",
    "list_share_links",
    "read_shared_document",
    "NothingToKeep",
    "SourceNotAllowed",
    "create_version",
    "list_versions",
    "prune_versions",
    "DocumentNotFound",
    "DocumentUnavailable",
    "FolderCycle",
    "FolderNotEmpty",
    "FolderNotFound",
    "IdempotencyKeyReused",
    "InvalidCursor",
    "RestoreConflict",
    "SaveConflict",
    "SaveExpired",
    "SaveFilesMissing",
    "SaveNotFound",
    "SaveRejected",
    "VersionNotFound",
    "VersionUnavailable",
    "commit_save",
    "create_document",
    "create_folder",
    "create_save",
    "delete_folder",
    "duplicate_document",
    "find_account_id",
    "get_or_create_account",
    "list_documents",
    "list_folders",
    "open_document",
    "read_document",
    "read_save",
    "restore_document",
    "restore_version",
    "trash_document",
    "update_document",
    "update_folder",
]
