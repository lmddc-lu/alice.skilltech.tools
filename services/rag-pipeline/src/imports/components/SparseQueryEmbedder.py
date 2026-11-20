from haystack import component
from haystack.dataclasses import SparseEmbedding
from haystack_integrations.components.embedders.fastembed import (
    FastembedSparseTextEmbedder,
)


@component
class SparseQueryEmbedder(FastembedSparseTextEmbedder):
    """Embed a search query with fastembed's query path (``query_embed``).

    ``FastembedSparseTextEmbedder`` embeds queries like documents. For BM25 the
    query side must not apply term-frequency and length weighting: fastembed's
    ``query_embed`` gives each query term a weight of 1 and lets the
    collection's IDF modifier do the scoring. For SPLADE ``query_embed`` is the
    same as ``embed``. The model backend is shared with the parent class, so it
    is loaded once per model and arguments.
    """

    @component.output_types(sparse_embedding=SparseEmbedding)
    def run(self, text: str) -> dict[str, SparseEmbedding]:
        if self.embedding_backend is None:
            self.warm_up()
        if self.embedding_backend is None:
            raise RuntimeError(
                f"Fastembed sparse backend for model {self.model_name} is not "
                "initialized after warm_up"
            )
        embedding = next(iter(self.embedding_backend.model.query_embed(text)))
        return {
            "sparse_embedding": SparseEmbedding(
                indices=embedding.indices.tolist(),
                # BM25 query weights come back as ints
                values=embedding.values.astype(float).tolist(),
            )
        }
