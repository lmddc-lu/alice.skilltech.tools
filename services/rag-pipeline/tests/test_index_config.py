"""Per-collection embedding config resolution.

Only the pure decision logic is exercised; the Qdrant inspection in
``inspect_collection`` is monkeypatched, so no qdrant install/connection is
needed (its heavy imports are deferred inside the module).
"""

from __future__ import annotations

import pytest

SPLADE = "prithvida/Splade_PP_en_v1"
BM25 = "Qdrant/bm25"
BM25_PARAMS = {"disable_stemmer": True, "avg_len": 180.0}


@pytest.fixture
def index_config():
    import index_config as module

    return module


def _splade(index_config):
    return index_config.SparseSpec(model=SPLADE, bm25=None)


def _bm25(index_config):
    return index_config.parse_sparse_spec(BM25, BM25_PARAMS)


def _layout(index_config, has_sparse: bool, sparse_idf: bool):
    return index_config.CollectionLayout(has_sparse=has_sparse, sparse_idf=sparse_idf)


class TestResolveSparseForIndex:
    def test_recreate_follows_config(self, index_config, monkeypatch) -> None:
        # a forced reindex builds from the passed config without inspecting the
        # old collection: this is how a collection migrates.
        def fail(_):
            raise AssertionError("recreate must not inspect the old collection")

        monkeypatch.setattr(index_config, "inspect_collection", fail)
        assert index_config.resolve_sparse_for_index("kb", True, _bm25(index_config))
        assert not index_config.resolve_sparse_for_index("kb", True, None)

    def test_missing_collection_follows_config(self, index_config, monkeypatch) -> None:
        monkeypatch.setattr(index_config, "inspect_collection", lambda _: None)
        assert index_config.resolve_sparse_for_index("kb", False, _bm25(index_config))
        assert not index_config.resolve_sparse_for_index("kb", False, None)

    @pytest.mark.parametrize(
        ("has_sparse", "sparse_idf", "spec"),
        [
            (True, False, "splade"),
            (True, True, "bm25"),
            (False, False, None),
        ],
    )
    def test_matching_collection_is_served(
        self, index_config, monkeypatch, has_sparse, sparse_idf, spec
    ) -> None:
        # SPLADE, BM25 and dense collections coexist, each served with its own
        # config.
        layout = _layout(index_config, has_sparse, sparse_idf)
        monkeypatch.setattr(index_config, "inspect_collection", lambda _: layout)
        sparse = (
            {"splade": _splade, "bm25": _bm25}[spec](index_config) if spec else None
        )
        assert index_config.resolve_sparse_for_index("kb", False, sparse) is has_sparse

    @pytest.mark.parametrize(
        ("has_sparse", "sparse_idf", "spec"),
        [
            (True, False, None),  # hybrid collection, dense config
            (False, False, "bm25"),  # dense collection, sparse config
            (True, False, "bm25"),  # SPLADE collection, BM25 config
            (True, True, "splade"),  # BM25 collection, SPLADE config
        ],
    )
    def test_mismatching_collection_raises(
        self, index_config, monkeypatch, has_sparse, sparse_idf, spec
    ) -> None:
        # a wrong sparse model returns silently wrong results, so it must fail.
        layout = _layout(index_config, has_sparse, sparse_idf)
        monkeypatch.setattr(index_config, "inspect_collection", lambda _: layout)
        sparse = (
            {"splade": _splade, "bm25": _bm25}[spec](index_config) if spec else None
        )
        with pytest.raises(index_config.SparseConfigMismatchError):
            index_config.resolve_sparse_for_index("kb", False, sparse)


class TestParseSparseSpec:
    def test_bm25_carries_params_and_idf(self, index_config) -> None:
        spec = _bm25(index_config)
        assert spec.uses_idf is True
        assert spec.model_kwargs == BM25_PARAMS

    def test_splade_has_no_params_nor_idf(self, index_config) -> None:
        spec = index_config.parse_sparse_spec(SPLADE, None)
        assert spec.uses_idf is False
        assert spec.model_kwargs is None

    @pytest.mark.parametrize(
        ("model", "params"),
        [
            (BM25, None),
            (BM25, {"disable_stemmer": True}),
            (BM25, {"disable_stemmer": "yes", "avg_len": 180}),
            (BM25, {"disable_stemmer": True, "avg_len": 0}),
            (SPLADE, BM25_PARAMS),
            (None, BM25_PARAMS),
        ],
    )
    def test_invalid_combinations_raise(self, index_config, model, params) -> None:
        with pytest.raises(ValueError):
            index_config.parse_sparse_spec(model, params)


class TestResolveEmbeddingConfig:
    def test_none_falls_back_to_env(self, index_config, monkeypatch) -> None:
        monkeypatch.setattr(index_config, "EMBED_MODEL", "env-model")
        monkeypatch.setattr(index_config, "EMBEDDING_DIM", 1234)
        monkeypatch.setattr(index_config, "USE_SPARSE_EMBEDDINGS", False)
        assert index_config.resolve_embedding_config(
            None
        ) == index_config.EmbeddingConfig(
            model="env-model", dim=1234, distance="cosine", sparse=None
        )

    def test_env_sparse_default_used_when_absent(
        self, index_config, monkeypatch
    ) -> None:
        monkeypatch.setattr(index_config, "USE_SPARSE_EMBEDDINGS", True)
        monkeypatch.setattr(index_config, "SPARSE_EMBED_MODEL", SPLADE)
        assert index_config.resolve_embedding_config(None).sparse == _splade(
            index_config
        )

    def test_env_bm25_without_params_raises(self, index_config, monkeypatch) -> None:
        monkeypatch.setattr(index_config, "USE_SPARSE_EMBEDDINGS", True)
        monkeypatch.setattr(index_config, "SPARSE_EMBED_MODEL", BM25)
        with pytest.raises(ValueError):
            index_config.resolve_embedding_config(None)

    def test_passed_config_overrides_env(self, index_config, monkeypatch) -> None:
        monkeypatch.setattr(index_config, "EMBED_MODEL", "env-model")
        cfg = index_config.resolve_embedding_config(
            {
                "model": "api-model",
                "dim": 2560,
                "sparse_model": BM25,
                "sparse_bm25": BM25_PARAMS,
            }
        )
        assert cfg.model == "api-model"
        assert cfg.dim == 2560
        assert cfg.sparse == _bm25(index_config)

    def test_explicit_null_sparse_means_dense(self, index_config, monkeypatch) -> None:
        # an explicit null sparse_model forces dense even if env wants sparse.
        monkeypatch.setattr(index_config, "USE_SPARSE_EMBEDDINGS", True)
        monkeypatch.setattr(index_config, "SPARSE_EMBED_MODEL", SPLADE)
        cfg = index_config.resolve_embedding_config({"sparse_model": None})
        assert cfg.sparse is None

    def test_accepts_json_string(self, index_config) -> None:
        cfg = index_config.resolve_embedding_config('{"model": "m", "dim": 8}')
        assert cfg.model == "m"
        assert cfg.dim == 8

    def test_unparseable_string_falls_back(self, index_config, monkeypatch) -> None:
        monkeypatch.setattr(index_config, "EMBED_MODEL", "env-model")
        assert index_config.resolve_embedding_config("not json").model == "env-model"
