"""The personal workspace of an account: where its folders, documents and files live.

Nothing creates it at sign-in, so the first document or folder creates it, with its quota row.
Two first requests can run at once: ON CONFLICT lets the second find what the first created.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.documents.models import Workspace, WorkspaceType
from app.storage.models import WorkspaceQuota

# shortcut: one fixed space for every account until the plans set real limits (VEC-40);
# then read it from the plan and update the quota when the plan changes.
DEFAULT_STORAGE_BYTES = 1024**3
PERSONAL_NAME = "Personal"


def find_personal_workspace(db: Session, account_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(Workspace.id).where(
            Workspace.owner_id == account_id, Workspace.type == WorkspaceType.PERSONAL
        )
    )


def personal_workspace(db: Session, account_id: uuid.UUID) -> uuid.UUID:
    """The account's personal workspace, created with its quota the first time."""
    found = find_personal_workspace(db, account_id)
    if found is not None:
        return found
    db.execute(
        insert(Workspace)
        .values(owner_id=account_id, name=PERSONAL_NAME, type=WorkspaceType.PERSONAL)
        .on_conflict_do_nothing(
            index_elements=[Workspace.owner_id],
            index_where=Workspace.type == WorkspaceType.PERSONAL,
        )
    )
    workspace_id = find_personal_workspace(db, account_id)
    if workspace_id is None:
        raise RuntimeError("The personal workspace was neither created nor found")
    db.execute(
        insert(WorkspaceQuota)
        .values(
            workspace_id=workspace_id,
            limit_bytes=DEFAULT_STORAGE_BYTES,
            used_bytes=0,
            reserved_bytes=0,
        )
        .on_conflict_do_nothing(index_elements=[WorkspaceQuota.workspace_id])
    )
    return workspace_id
