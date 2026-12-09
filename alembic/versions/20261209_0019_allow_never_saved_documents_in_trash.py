"""Let a never-saved document go to the trash (VEC-43).

A document without revisions had to be a draft, so a draft could not be trashed and restored
like any other document. Now it may also be in the trash; it still needs a revision to be active.

Downgrade takes trashed drafts out of the trash first, so the old rule holds again.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "documents"
SCHEMA = "platform"
NAME = "ck_documents_current_revision_required"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), TABLE, schema=SCHEMA, type_="check")
    op.create_check_constraint(
        op.f(NAME),
        TABLE,
        "status IN ('draft', 'trash') OR current_revision IS NOT NULL",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.execute(
        "UPDATE platform.documents SET status = 'draft', deleted_at = NULL, updated_at = now()"
        " WHERE status = 'trash' AND current_revision IS NULL"
    )
    op.drop_constraint(op.f(NAME), TABLE, schema=SCHEMA, type_="check")
    op.create_check_constraint(
        op.f(NAME), TABLE, "status = 'draft' OR current_revision IS NOT NULL", schema=SCHEMA
    )
