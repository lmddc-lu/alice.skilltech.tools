"""Index manifest fingerprinting and drift detection."""

import dataclasses
import json
import uuid
from typing import TypedDict, Unpack

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.models.tables import KnowledgeBase
from app.services import index_manifest as im

SPLADE = "prithvida/Splade_PP_en_v1"
BM25_PARAMS = im.Bm25Params(disable_stemmer=True, avg_len=180.0)


class _ManifestOverrides(TypedDict, total=False):
    schema_version: int
    embedding_model: str
    embedding_dim: int
    distance: str
    sparse_model: str | None
    sparse_bm25: im.Bm25Params | None
    chunker_tokenizer: str
    chunker_max_tokens: int


def _manifest(**overrides: Unpack[_ManifestOverrides]) -> im.IndexManifest:
    base = im.desired_manifest()
    return dataclasses.replace(base, **overrides)


def _splade() -> im.IndexManifest:
    return _manifest(sparse_model=SPLADE, sparse_bm25=None)


def _bm25() -> im.IndexManifest:
    return _manifest(sparse_model=im.BM25_MODEL, sparse_bm25=BM25_PARAMS)


@pytest.fixture
def desired_bm25(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPARSE_EMBEDDING_MODEL", im.BM25_MODEL)
    monkeypatch.setattr(settings, "SPARSE_BM25_AVG_LEN", BM25_PARAMS.avg_len)


class TestFingerprint:
    def test_stable_for_same_config(self) -> None:
        assert _manifest().fingerprint == _manifest().fingerprint

    def test_survives_json_roundtrip(self) -> None:
        m = _manifest()
        assert im.IndexManifest.from_json(m.to_json()).fingerprint == m.fingerprint

    def test_bm25_params_survive_json_roundtrip(self) -> None:
        m = _bm25()
        assert im.IndexManifest.from_json(m.to_json()) == m

    def test_manifest_without_bm25_field_parses(self) -> None:
        # manifests stamped before BM25 support have no sparse_bm25 key.
        raw = json.loads(_splade().to_json())
        del raw["sparse_bm25"]
        assert im.IndexManifest.from_json(json.dumps(raw)) == _splade()

    @pytest.mark.parametrize(
        ("sparse_model", "sparse_bm25"),
        [(im.BM25_MODEL, None), (SPLADE, {"disable_stemmer": True, "avg_len": 1.0})],
    )
    def test_mismatched_bm25_params_force_rebuild(
        self, sparse_model: str, sparse_bm25: dict[str, bool | float] | None
    ) -> None:
        raw = json.loads(_manifest().to_json())
        raw["sparse_model"] = sparse_model
        raw["sparse_bm25"] = sparse_bm25
        assert im.rebuild_decision(json.dumps(raw)).stale is True

    @pytest.mark.parametrize(
        "overrides",
        [
            {"embedding_model": "some-other-model"},
            {"embedding_dim": 1024},
            {"distance": "dot"},
            {"schema_version": 99},
        ],
    )
    def test_query_breaking_changes_change_fingerprint(
        self, overrides: _ManifestOverrides
    ) -> None:
        assert _manifest(**overrides).fingerprint != _manifest().fingerprint

    @pytest.mark.parametrize(
        "overrides",
        [
            {"chunker_tokenizer": "bert-base-uncased"},
            {"chunker_max_tokens": 256},
        ],
    )
    def test_quality_only_changes_do_not_change_fingerprint(
        self, overrides: _ManifestOverrides
    ) -> None:
        # chunker drift is recorded but must not, by itself, flag a collection
        # stale; bump INDEX_SCHEMA_VERSION for that.
        assert _manifest(**overrides).fingerprint == _manifest().fingerprint

    def test_sparse_changes_do_not_change_fingerprint(self) -> None:
        # sparse models roll out progressively (forced reindex only).
        fingerprints = {m.fingerprint for m in (_manifest(), _splade(), _bm25())}
        assert len(fingerprints) == 1


class TestWireEmbeddingConfig:
    def test_matches_desired_manifest_fields(self) -> None:
        # the pushed config must describe exactly what the manifest records, so
        # build/query/manifest stay in lockstep.
        m = im.desired_manifest()
        wire = im.wire_embedding_config()
        assert wire == {
            "model": m.embedding_model,
            "dim": m.embedding_dim,
            "distance": m.distance,
            "sparse_model": m.sparse_model,
            "sparse_bm25": None,
        }

    def test_desired_bm25_carries_params(self, desired_bm25: None) -> None:
        wire = im.wire_embedding_config()
        assert wire["sparse_model"] == im.BM25_MODEL
        assert wire["sparse_bm25"] == {"disable_stemmer": True, "avg_len": 180.0}

    def test_carries_no_secrets(self) -> None:
        # identity only; endpoint/keys stay in the pipeline's env.
        assert set(im.wire_embedding_config()) == {
            "model",
            "dim",
            "distance",
            "sparse_model",
            "sparse_bm25",
        }


class TestWireConfigForManifest:
    def test_stale_kb_is_served_with_its_own_model(self) -> None:
        # progressive migration: a KB built on the old model must be queried
        # with that model, NOT the current desired one, until it is reindexed.
        stored = _manifest(embedding_model="old-model", embedding_dim=1024).to_json()
        wire = im.wire_config_for_manifest(stored)
        assert wire["model"] == "old-model"
        assert wire["dim"] == 1024
        assert wire["model"] != im.desired_manifest().embedding_model

    def test_splade_kb_stays_on_splade_when_bm25_is_desired(
        self, desired_bm25: None
    ) -> None:
        wire = im.wire_config_for_manifest(_splade().to_json())
        assert wire["sparse_model"] == SPLADE
        assert wire["sparse_bm25"] is None

    def test_dense_kb_stays_dense_when_bm25_is_desired(
        self, desired_bm25: None
    ) -> None:
        wire = im.wire_config_for_manifest(
            _manifest(sparse_model=None, sparse_bm25=None).to_json()
        )
        assert wire["sparse_model"] is None

    def test_null_manifest_falls_back_to_desired(self) -> None:
        # a brand-new / pre-tracking KB has no recorded model: use desired.
        assert im.wire_config_for_manifest(None) == im.wire_embedding_config()
        assert im.wire_config_for_manifest("") == im.wire_embedding_config()

    def test_unparseable_manifest_falls_back_to_desired(self) -> None:
        assert im.wire_config_for_manifest("not json") == im.wire_embedding_config()


class TestEvaluateDrift:
    def test_null_manifest_is_not_stale(self) -> None:
        # existing rows are backfilled by migration; a brand-new KB has no
        # collection to be stale against yet.
        assert im.evaluate_drift(None).stale is False
        assert im.evaluate_drift("").stale is False

    def test_unparseable_manifest_is_not_stale(self) -> None:
        assert im.evaluate_drift("not json").stale is False
        assert im.evaluate_drift('{"embedding_model": "x"}').stale is False

    def test_matching_manifest_is_not_stale(self) -> None:
        assert im.evaluate_drift(im.desired_manifest().to_json()).stale is False

    def test_model_swap_is_stale(self) -> None:
        stored = _manifest(embedding_model="old-model").to_json()
        result = im.evaluate_drift(stored)
        assert result.stale is True
        assert result.reason is not None
        assert "old-model" in result.reason

    @pytest.mark.parametrize("sparse_model", [None, SPLADE])
    def test_sparse_difference_is_not_stale(
        self, desired_bm25: None, sparse_model: str | None
    ) -> None:
        # progressive rollout: SPLADE and dense KBs keep being served as built.
        stored = _manifest(sparse_model=sparse_model, sparse_bm25=None).to_json()
        assert im.evaluate_drift(stored).stale is False


class TestRebuildDecision:
    def test_null_manifest_requires_rebuild(self) -> None:
        # unlike evaluate_drift, a missing manifest must force a rebuild so
        # the collection is guaranteed to match the config that gets stamped.
        assert im.rebuild_decision(None).stale is True
        assert im.rebuild_decision("").stale is True

    def test_unparseable_manifest_requires_rebuild(self) -> None:
        assert im.rebuild_decision("not json").stale is True
        assert im.rebuild_decision('{"embedding_model": "x"}').stale is True

    def test_matching_manifest_allows_incremental(self) -> None:
        assert im.rebuild_decision(im.desired_manifest().to_json()).stale is False

    @pytest.mark.parametrize("sparse_model", [None, SPLADE])
    def test_sparse_difference_stays_incremental(
        self, desired_bm25: None, sparse_model: str | None
    ) -> None:
        # a scheduled sync or file add must not escalate to a rebuild just
        # because the desired sparse model changed.
        stored = _manifest(sparse_model=sparse_model, sparse_bm25=None).to_json()
        assert im.rebuild_decision(stored).stale is False

    def test_drifted_manifest_requires_rebuild(self) -> None:
        stored = _manifest(embedding_model="old-model").to_json()
        result = im.rebuild_decision(stored)
        assert result.stale is True
        assert result.reason is not None
        assert "old-model" in result.reason


class TestSparseMigrationPending:
    def test_splade_kb_is_pending_when_bm25_is_desired(
        self, desired_bm25: None
    ) -> None:
        assert im.sparse_migration_pending(_splade().to_json()) is True

    def test_bm25_kb_with_other_params_is_pending(self, desired_bm25: None) -> None:
        other = _manifest(
            sparse_model=im.BM25_MODEL,
            sparse_bm25=im.Bm25Params(disable_stemmer=True, avg_len=99.0),
        )
        assert im.sparse_migration_pending(other.to_json()) is True

    def test_bm25_kb_on_desired_params_is_not_pending(self, desired_bm25: None) -> None:
        assert im.sparse_migration_pending(_bm25().to_json()) is False

    def test_dense_and_untracked_kbs_are_not_pending(self, desired_bm25: None) -> None:
        dense = _manifest(sparse_model=None, sparse_bm25=None).to_json()
        assert im.sparse_migration_pending(dense) is False
        assert im.sparse_migration_pending(None) is False


class TestUpgradeAvailable:
    def test_current_and_untracked_kbs_have_no_upgrade(self) -> None:
        assert im.upgrade_available(_manifest().to_json()) is False
        assert im.upgrade_available(None) is False

    def test_dense_drift_is_an_upgrade(self) -> None:
        stored = _manifest(embedding_model="old-model").to_json()
        assert im.upgrade_available(stored) is True

    def test_sparse_change_is_an_upgrade_without_drift(
        self, desired_bm25: None
    ) -> None:
        # served as is, so not stale, but a forced rebuild would move it
        stored = _splade().to_json()
        assert im.evaluate_drift(stored).stale is False
        assert im.upgrade_available(stored) is True

    def test_chunker_change_is_an_upgrade(self) -> None:
        current = im.desired_manifest().chunker_max_tokens
        stored = _manifest(chunker_max_tokens=current + 1).to_json()
        assert im.upgrade_available(stored) is True


class TestAsBuiltManifest:
    def _built(
        self,
        base: im.IndexManifest,
        *,
        has_sparse: bool,
        sparse_idf: bool,
        dim: int | None = None,
    ) -> im.IndexManifest:
        return im.as_built_manifest(
            base,
            dense_dim=dim or base.embedding_dim,
            has_sparse=has_sparse,
            sparse_idf=sparse_idf,
            legacy_sparse_model=SPLADE,
        )

    def test_dense_collection(self, desired_bm25: None) -> None:
        built = self._built(im.desired_manifest(), has_sparse=False, sparse_idf=False)
        assert (built.sparse_model, built.sparse_bm25) == (None, None)

    def test_sparse_without_idf_is_legacy_splade(self, desired_bm25: None) -> None:
        built = self._built(im.desired_manifest(), has_sparse=True, sparse_idf=False)
        assert (built.sparse_model, built.sparse_bm25) == (SPLADE, None)

    def test_sparse_with_idf_keeps_bm25_manifest(self) -> None:
        assert self._built(_bm25(), has_sparse=True, sparse_idf=True) == _bm25()

    def test_sparse_with_idf_without_bm25_manifest_raises(self) -> None:
        with pytest.raises(ValueError):
            self._built(_splade(), has_sparse=True, sparse_idf=True)

    def test_dim_mismatch_raises(self) -> None:
        with pytest.raises(ValueError):
            self._built(_manifest(), has_sparse=False, sparse_idf=False, dim=1024)


def _kb(manifest: str | None) -> KnowledgeBase:
    return KnowledgeBase(name="kb-1", user_id=uuid.uuid4(), index_manifest=manifest)


class TestEnforceIndexFreshness:
    def test_off_never_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "INDEX_DRIFT_ENFORCEMENT", "off")
        stale = _kb(_manifest(embedding_model="old").to_json())
        im.enforce_index_freshness(stale)  # no raise

    def test_warn_logs_but_serves(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "INDEX_DRIFT_ENFORCEMENT", "warn")
        stale = _kb(_manifest(embedding_model="old").to_json())
        im.enforce_index_freshness(stale)  # no raise

    def test_block_rejects_stale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "INDEX_DRIFT_ENFORCEMENT", "block")
        stale = _kb(_manifest(embedding_model="old").to_json())
        with pytest.raises(HTTPException) as exc:
            im.enforce_index_freshness(stale)
        assert exc.value.status_code == 409

    def test_block_serves_fresh(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "INDEX_DRIFT_ENFORCEMENT", "block")
        fresh = _kb(im.desired_manifest().to_json())
        im.enforce_index_freshness(fresh)  # no raise
