"""Keeping and pruning versions (VEC-43).

Runs as the platform role, so row-level security applies. The risks: the editor's autosave
filling the history (one automatic version every few seconds), the plan limit dropping a
protected version, and one account listing or keeping versions of another's document.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.core.db import PLATFORM_ROLE, set_current_account
from app.documents import service
from app.documents.models import DocumentVersion, VersionSource
from app.jobs.service.handlers import installed_handlers
from app.main import app
from tests.conftest import as_role
from tests.document_api import Api, Draft
from tests.factories import make_account

FREE_LIMIT = 10


def _keep(api: Api, source: str = "manual", **extra: Any) -> Any:
    return api.client.post(f"{api.doc_url}/versions", json={"source": source} | extra)


def _versions(api: Api) -> list[dict[str, Any]]:
    response = api.client.get(f"{api.doc_url}/versions")
    assert response.status_code == 200, response.text
    body: list[dict[str, Any]] = response.json()
    return body


def _age_versions(api: Api, by: timedelta) -> None:
    api.db.execute(update(DocumentVersion).values(created_at=DocumentVersion.created_at - by))


def _add_versions(api: Api, count: int) -> None:
    """Versions written straight to the table, as if kept under a bigger plan."""
    for index in range(count):
        api.db.add(
            DocumentVersion(
                workspace_id=api.workspace.id,
                document_id=api.document.id,
                revision=1,
                source=VersionSource.AUTOMATIC,
                label=f"v{index}",
                created_at=datetime.now(UTC) - timedelta(minutes=100 - index),
            )
        )
    api.db.flush()


def test_a_manual_version_keeps_the_current_revision_with_its_label(api: Api) -> None:
    api.save(Draft.of())

    response = _keep(api, label="Antes de la reunión")

    assert response.status_code == 201, response.text
    kept = response.json()
    assert (kept["revision"], kept["source"], kept["label"]) == (1, "manual", "Antes de la reunión")
    assert [version["id"] for version in _versions(api)] == [kept["id"]]


def test_versions_are_listed_newest_first(api: Api) -> None:
    api.save(Draft.of())
    first = _keep(api).json()
    _age_versions(api, timedelta(minutes=1))
    second = _keep(api).json()

    assert [version["id"] for version in _versions(api)] == [second["id"], first["id"]]


def test_autosave_keeps_at_most_one_automatic_version_every_ten_minutes(api: Api) -> None:
    api.save(Draft.of())
    first = _keep(api, "automatic").json()
    api.save(Draft.of({"pages": [{"id": "dos"}]}), base_revision=1)

    assert _keep(api, "automatic").json()["id"] == first["id"]

    _age_versions(api, timedelta(minutes=11))
    later = _keep(api, "automatic")
    assert later.status_code == 201
    assert (later.json()["revision"], len(_versions(api))) == (2, 2)


def test_an_automatic_version_of_an_already_kept_revision_adds_nothing(api: Api) -> None:
    api.save(Draft.of())
    manual = _keep(api).json()
    _age_versions(api, timedelta(hours=1))

    assert _keep(api, "automatic").json()["id"] == manual["id"]
    assert len(_versions(api)) == 1


def test_a_never_saved_draft_has_nothing_to_keep(api: Api) -> None:
    assert _keep(api).status_code == 409
    assert _versions(api) == []


def test_the_editor_cannot_keep_agent_or_restore_versions(api: Api) -> None:
    api.save(Draft.of())

    for source in ("pre_agent", "restore"):
        assert _keep(api, source).status_code == 422, source
    assert _versions(api) == []


def test_past_the_plan_limit_the_oldest_unprotected_versions_go(api: Api) -> None:
    api.save(Draft.of())
    oldest = _keep(api, label="protegida").json()
    api.db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == oldest["id"])
        .values(protected_until=datetime.now(UTC) + timedelta(days=1))
    )
    for index in range(FREE_LIMIT + 1):
        _age_versions(api, timedelta(minutes=1))
        _keep(api, label=f"v{index}")

    labels = [version["label"] for version in _versions(api)]
    # 12 kept, limit 10: the two oldest are past it; v0 goes, the protected one stays.
    assert labels == [f"v{index}" for index in range(FREE_LIMIT, 0, -1)] + ["protegida"]


def test_the_daily_job_prunes_versions_kept_without_the_limit(api: Api) -> None:
    api.save(Draft.of())
    _add_versions(api, FREE_LIMIT + 3)

    service.prune_versions(api.db)

    kept = api.db.scalars(select(DocumentVersion.label)).all()
    assert sorted(kept) == sorted(f"v{index}" for index in range(3, FREE_LIMIT + 3))
    assert "prune_versions" in installed_handlers()


def test_another_accounts_versions_cannot_be_listed_or_kept(api: Api, db: Session) -> None:
    api.save(Draft.of())
    _add_versions(api, FREE_LIMIT + 3)
    db.execute(text("RESET ROLE"))
    luis = make_account(db, "luis@example.com")
    as_role(db, PLATFORM_ROLE)

    def as_luis() -> CurrentUser:
        set_current_account(db, luis.id)
        return CurrentUser(luis.auth_user_id, luis.id, "luis@example.com", "Luis", None)

    app.dependency_overrides[get_current_user] = as_luis

    assert api.client.get(f"{api.doc_url}/versions").status_code == 404
    assert _keep(api).status_code == 404
    # The job acting for Luis does not reach Ana's versions either.
    service.prune_versions(db)
    db.execute(text("RESET ROLE"))
    assert len(db.scalars(select(DocumentVersion)).all()) == FREE_LIMIT + 3
