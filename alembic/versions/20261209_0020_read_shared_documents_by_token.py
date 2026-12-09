"""Read a shared document without an account, by its link's token (VEC-43).

Whoever opens a share link has no account, so `account_isolation` shows them nothing. The
platform puts the SHA-256 of the link's token in `app.share_token_hash` for that one request, and
these read-only policies show exactly what the link allows: the link itself, its document (unless
in the trash), the document's revisions and images, and the files those use. Nothing else of the
workspace, and never a write.

- platform.current_share_token_hash(): the hash set for the request, NULL when none (fail closed).
- platform.shared_document_id(): the document of an active, unexpired link with that hash.

Only the platform role gets the policies and the functions. The agent does not; the worker
inherits them through the platform role but never sets a token, so they show it nothing.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Written out instead of imported: a migration must not change if the code changes later.
PLATFORM = "vectoredit_platform"
MIGRATOR = "vectoredit_migrator"
SETTING = "app.share_token_hash"
POLICY = "shared_link_read"

# Wrapped in SELECT so PostgreSQL computes it once per query, not once per row: these policies
# are checked on every platform query of these tables, not only on shared reads.
SHARED = "(SELECT platform.shared_document_id())"
POLICIES = {
    "platform.share_links": "token_hash = (SELECT platform.current_share_token_hash())",
    "platform.documents": f"id = {SHARED} AND status <> 'trash'",
    "platform.document_revisions": f"document_id = {SHARED}",
    "platform.revision_images": f"document_id = {SHARED}",
    "storage.objects": (
        "id IN ("
        f"SELECT r.json_object_id FROM platform.document_revisions r WHERE r.document_id = {SHARED}"
        " UNION ALL SELECT r.thumbnail_object_id FROM platform.document_revisions r"
        f" WHERE r.document_id = {SHARED}"
        " UNION ALL SELECT i.image_object_id FROM platform.revision_images i"
        f" WHERE i.document_id = {SHARED})"
    ),
}


def upgrade() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.current_share_token_hash() RETURNS bytea
        LANGUAGE sql STABLE
        AS $$ SELECT decode(nullif(current_setting('{SETTING}', true), ''), 'hex') $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION platform.shared_document_id() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$
            SELECT l.document_id FROM platform.share_links l
            WHERE l.token_hash = platform.current_share_token_hash()
                AND l.active
                AND (l.expires_at IS NULL OR l.expires_at > now())
        $$
        """
    )
    for name in ("current_share_token_hash", "shared_document_id"):
        op.execute(f"ALTER FUNCTION platform.{name}() OWNER TO {MIGRATOR}")
        op.execute(f"GRANT EXECUTE ON FUNCTION platform.{name}() TO {PLATFORM}")
    for table, rule in POLICIES.items():
        op.execute(f"CREATE POLICY {POLICY} ON {table} FOR SELECT TO {PLATFORM} USING ({rule})")


def downgrade() -> None:
    for table in reversed(POLICIES):
        op.execute(f"DROP POLICY {POLICY} ON {table}")
    op.execute("DROP FUNCTION platform.shared_document_id()")
    op.execute("DROP FUNCTION platform.current_share_token_hash()")
