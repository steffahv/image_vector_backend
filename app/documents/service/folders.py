"""Folders of the account's workspace (VEC-43): list, create, rename, move and delete.

A folder can hold folders. The database stops a folder from being its own parent; a longer
cycle (A inside B inside A) is stopped here, by walking up from the new parent.
"""

import uuid

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.documents.models import Document, Folder, Workspace
from app.documents.schemas import FolderCreate, FolderResponse, FolderUpdate
from app.documents.service.workspaces import find_personal_workspace, personal_workspace


class FolderNotFound(Exception):
    """Not a folder of the account. Answered as 404, never 403."""


class FolderCycle(Exception):
    """The move would put the folder inside itself or one of its subfolders."""


class FolderNotEmpty(Exception):
    """The folder still holds folders or documents (also those in the trash)."""


def list_folders(
    db: Session, account_id: uuid.UUID, parent_id: uuid.UUID | None
) -> list[FolderResponse]:
    workspace_id = find_personal_workspace(db, account_id)
    if workspace_id is None:
        if parent_id is not None:
            raise FolderNotFound(str(parent_id))
        return []
    if parent_id is not None:
        own_folder(db, workspace_id, parent_id)
    folders = db.scalars(
        select(Folder)
        .where(Folder.workspace_id == workspace_id, Folder.parent_id == parent_id)
        .order_by(Folder.name, Folder.id)
    )
    return [_response(folder) for folder in folders]


def create_folder(db: Session, account_id: uuid.UUID, body: FolderCreate) -> FolderResponse:
    workspace_id = personal_workspace(db, account_id)
    if body.parent_id is not None:
        own_folder(db, workspace_id, body.parent_id)
    folder = Folder(workspace_id=workspace_id, parent_id=body.parent_id, name=body.name)
    db.add(folder)
    db.flush()
    response = _response(folder)
    db.commit()
    return response


def update_folder(
    db: Session, account_id: uuid.UUID, folder_id: uuid.UUID, body: FolderUpdate
) -> FolderResponse:
    folder = own_folder(db, _workspace(db, account_id, folder_id), folder_id, lock=True)
    if body.name is not None:
        folder.name = body.name
    if body.move_to_root:
        folder.parent_id = None
    elif body.parent_id is not None:
        # Two moves at once (A into B, B into A) would each see no cycle: one at a time.
        db.execute(
            select(Workspace.id).where(Workspace.id == folder.workspace_id).with_for_update()
        )
        _check_no_cycle(db, folder, body.parent_id)
        folder.parent_id = body.parent_id
    db.flush()
    response = _response(folder)
    db.commit()
    return response


def delete_folder(db: Session, account_id: uuid.UUID, folder_id: uuid.UUID) -> None:
    workspace_id = _workspace(db, account_id, folder_id)
    folder = own_folder(db, workspace_id, folder_id, lock=True)
    has_content = db.scalar(
        select(
            exists().where(Folder.workspace_id == workspace_id, Folder.parent_id == folder_id)
            | exists().where(Document.workspace_id == workspace_id, Document.folder_id == folder_id)
        )
    )
    if has_content:
        raise FolderNotEmpty(str(folder_id))
    db.delete(folder)
    db.commit()


def own_folder(
    db: Session, workspace_id: uuid.UUID, folder_id: uuid.UUID, *, lock: bool = False
) -> Folder:
    query = select(Folder).where(Folder.id == folder_id, Folder.workspace_id == workspace_id)
    folder = db.scalar(query.with_for_update() if lock else query)
    if folder is None:
        raise FolderNotFound(str(folder_id))
    return folder


def _workspace(db: Session, account_id: uuid.UUID, folder_id: uuid.UUID) -> uuid.UUID:
    workspace_id = find_personal_workspace(db, account_id)
    if workspace_id is None:
        raise FolderNotFound(str(folder_id))
    return workspace_id


def _check_no_cycle(db: Session, folder: Folder, new_parent_id: uuid.UUID) -> None:
    """Walk up from the new parent; meeting the folder means it would end up inside itself."""
    ancestor: uuid.UUID | None = own_folder(db, folder.workspace_id, new_parent_id).id
    seen: set[uuid.UUID] = set()
    while ancestor is not None and ancestor not in seen:
        if ancestor == folder.id:
            raise FolderCycle(str(folder.id))
        seen.add(ancestor)
        ancestor = db.scalar(select(Folder.parent_id).where(Folder.id == ancestor))


def _response(folder: Folder) -> FolderResponse:
    return FolderResponse.model_validate(folder, from_attributes=True)
