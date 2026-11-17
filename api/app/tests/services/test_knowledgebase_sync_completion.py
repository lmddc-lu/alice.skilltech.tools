"""Index-manifest stamping on KB sync completion."""

import dataclasses
import uuid

from sqlmodel import Session

from app.models.enums import SyncErrorCode
from app.models.tables import KnowledgeBase, User
from app.services import index_manifest as im
from app.services.knowledgebase_service import KnowledgebaseService


def _make_kb(db: Session, user: User, manifest: str | None) -> KnowledgeBase:
    kb = KnowledgeBase(name="kb", user_id=user.id, index_manifest=manifest)
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


def _completion(kb_id: uuid.UUID, *, force: bool) -> dict[str, str | int | bool]:
    return {
        "knowledge_base_id": str(kb_id),
        "files_processed": 1,
        "files_succeeded": 1,
        "files_failed": 0,
        "force": force,
    }


def _stale_manifest() -> str:
    return dataclasses.replace(
        im.desired_manifest(), embedding_model="old-model"
    ).to_json()


def _reload(db: Session, kb_id: uuid.UUID) -> KnowledgeBase:
    db.expire_all()
    kb = db.get(KnowledgeBase, kb_id)
    assert kb is not None
    return kb


class TestSyncCompletionStamping:
    def test_new_kb_null_manifest_gets_stamped(
        self, db: Session, test_user: User
    ) -> None:
        kb = _make_kb(db, test_user, manifest=None)

        KnowledgebaseService(db).handle_knowledgebase_sync_completion(
            _completion(kb.id, force=False)
        )

        # brand-new collection built fresh under current config → stamp desired
        assert _reload(db, kb.id).index_manifest == im.desired_manifest().to_json()

    def test_forced_reindex_restamps_stale_manifest(
        self, db: Session, test_user: User
    ) -> None:
        kb = _make_kb(db, test_user, manifest=_stale_manifest())

        KnowledgebaseService(db).handle_knowledgebase_sync_completion(
            _completion(kb.id, force=True)
        )

        # recreate under current config → manifest advances to desired
        assert _reload(db, kb.id).index_manifest == im.desired_manifest().to_json()

    def test_incremental_add_does_not_mask_drift(
        self, db: Session, test_user: User
    ) -> None:
        stale = _stale_manifest()
        kb = _make_kb(db, test_user, manifest=stale)

        KnowledgebaseService(db).handle_knowledgebase_sync_completion(
            _completion(kb.id, force=False)
        )

        # non-forced add to an already-stamped collection must NOT overwrite a
        # stale manifest the collection really is still on the old config.
        reloaded = _reload(db, kb.id)
        assert reloaded.index_manifest == stale
        assert im.evaluate_drift(reloaded.index_manifest).stale is True

    def test_completion_sets_status_ready(self, db: Session, test_user: User) -> None:
        kb = _make_kb(db, test_user, manifest=None)

        KnowledgebaseService(db).handle_knowledgebase_sync_completion(
            _completion(kb.id, force=False)
        )

        assert _reload(db, kb.id).status == "ready"

    def test_clean_completion_clears_previous_sync_error(
        self, db: Session, test_user: User
    ) -> None:
        kb = _make_kb(db, test_user, manifest=None)
        kb.last_sync_error = SyncErrorCode.PARTIAL_FAILURE
        db.commit()

        KnowledgebaseService(db).handle_knowledgebase_sync_completion(
            _completion(kb.id, force=False)
        )

        assert _reload(db, kb.id).last_sync_error is None


class TestSyncFailureCode:
    def test_failure_without_code_stores_failed(
        self, db: Session, test_user: User
    ) -> None:
        kb = _make_kb(db, test_user, manifest=None)

        KnowledgebaseService(db).handle_knowledgebase_sync_failure(
            {"knowledge_base_id": str(kb.id), "error": "boom"}
        )

        reloaded = _reload(db, kb.id)
        assert reloaded.status == "error"
        assert reloaded.last_sync_error == SyncErrorCode.FAILED

    def test_failure_stores_worker_sync_error_code(
        self, db: Session, test_user: User
    ) -> None:
        kb = _make_kb(db, test_user, manifest=None)

        KnowledgebaseService(db).handle_knowledgebase_sync_failure(
            {
                "knowledge_base_id": str(kb.id),
                "error": "Moodle refused to download https://m/f.pdf",
                "sync_error_code": "moodle_download_denied",
            }
        )

        assert (
            _reload(db, kb.id).last_sync_error == SyncErrorCode.MOODLE_DOWNLOAD_DENIED
        )
