from components.DocumentToRedis import DocumentToRedisComponent
from components.DuplicateChunkFilter import DuplicateChunkFilter
from components.RAGPromptBuilder import RAGPromptBuilder
from components.SmallDocumentExpander import SmallDocumentExpander
from components.SparseQueryEmbedder import SparseQueryEmbedder
from config import (
    CHAT_SYSTEM_TEMPLATE,
    EMBED_API_BASE,
    EMBED_API_KEY,
    FULL_DOCUMENT_MAX_CHUNKS,
    GENERATION_MODEL_ID,
    HISTORY_CHARS_PER_TOKEN,
    LLM_API_BASE,
    LLM_API_KEY,
    LLM_CONTEXT_WINDOW,
    LLM_REASONING_EFFORT,
    LLM_RESPONSE_RESERVE_TOKENS,
    LLM_TEMPERATURE,
    LLM_TOP_K,
    LLM_TOP_P,
    QDRANT_HNSW_CONFIG,
    QDRANT_TIMEOUT,
    QDRANT_URL,
    RAG_USER_TEMPLATE,
    SOURCES_BUDGET_SHARE,
    TOP_K,
)
from haystack import Pipeline
from haystack.components.embedders import OpenAITextEmbedder
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.hooks.compaction import SlidingWindowCompactor
from haystack.token_counters import ApproximateTokenCounter
from haystack.utils import Secret
from haystack_integrations.components.retrievers.qdrant import (
    QdrantEmbeddingRetriever,
    QdrantHybridRetriever,
)
from haystack_integrations.document_stores.qdrant import QdrantDocumentStore
from history_window import prompt_token_budget
from index_config import EmbeddingConfig


def create_document_store(
    index_name: str, use_sparse: bool, cfg: EmbeddingConfig
) -> QdrantDocumentStore:
    """Open a collection for querying.

    ``use_sparse`` must come from ``resolve_sparse_for_index`` so the store
    matches the collection. ``sparse_idf`` only takes effect when a collection
    is created, but it is always passed consistently with the sparse model.
    """
    return QdrantDocumentStore(
        url=QDRANT_URL,
        index=index_name,
        embedding_dim=cfg.dim,
        recreate_index=False,
        use_sparse_embeddings=use_sparse,
        sparse_idf=cfg.sparse is not None and cfg.sparse.uses_idf,
        hnsw_config=QDRANT_HNSW_CONFIG,
        timeout=QDRANT_TIMEOUT,
    )


def create_rag_pipeline(
    document_store: QdrantDocumentStore,
    session_manager,
    cfg: EmbeddingConfig,
) -> Pipeline:
    """RAG pipeline: retrieval, duplicate removal, small document expansion,
    prompt building, generation.

    ``cfg`` is the API-dictated embedding identity; it must match what the
    collection was built with.
    """
    pipeline = Pipeline()

    text_embedder = OpenAITextEmbedder(
        api_key=Secret.from_token(EMBED_API_KEY),
        model=cfg.model,
        api_base_url=EMBED_API_BASE,
    )

    if document_store.use_sparse_embeddings:
        if cfg.sparse is None:
            raise ValueError(
                f"Collection '{document_store.index}' is hybrid but the embedding "
                "config has no sparse model"
            )
        pipeline.add_component(
            "sparse_embedder",
            SparseQueryEmbedder(
                model=cfg.sparse.model, model_kwargs=cfg.sparse.model_kwargs
            ),
        )
        pipeline.add_component("dense_embedder", text_embedder)
        pipeline.add_component(
            "retriever",
            QdrantHybridRetriever(document_store=document_store, top_k=TOP_K),
        )
        pipeline.connect(
            "sparse_embedder.sparse_embedding", "retriever.query_sparse_embedding"
        )
        pipeline.connect("dense_embedder.embedding", "retriever.query_embedding")
    else:
        pipeline.add_component("embedder", text_embedder)
        pipeline.add_component(
            "retriever",
            QdrantEmbeddingRetriever(document_store=document_store, top_k=TOP_K),
        )
        pipeline.connect("embedder.embedding", "retriever.query_embedding")

    # shared so source expansion and history windowing estimate alike
    token_counter = ApproximateTokenCounter(chars_per_token=HISTORY_CHARS_PER_TOKEN)
    prompt_budget = prompt_token_budget(LLM_CONTEXT_WINDOW, LLM_RESPONSE_RESERVE_TOKENS)

    pipeline.add_component("duplicate_filter", DuplicateChunkFilter())
    pipeline.connect("retriever.documents", "duplicate_filter.documents")

    pipeline.add_component(
        "small_document_expander",
        SmallDocumentExpander(
            qdrant_url=QDRANT_URL,
            qdrant_timeout=QDRANT_TIMEOUT,
            index_name=document_store.index,
            sources_token_budget=int(prompt_budget * SOURCES_BUDGET_SHARE),
            token_counter=token_counter,
            max_chunks=FULL_DOCUMENT_MAX_CHUNKS,
        ),
    )
    pipeline.connect("duplicate_filter.documents", "small_document_expander.documents")

    pipeline.add_component(
        "redis_storage",
        DocumentToRedisComponent(session_manager=session_manager),
    )
    pipeline.connect("small_document_expander.documents", "redis_storage.documents")

    pipeline.add_component(
        "prompt_builder",
        RAGPromptBuilder(
            system_template=CHAT_SYSTEM_TEMPLATE,
            rag_template=RAG_USER_TEMPLATE,
            token_counter=token_counter,
            compactor=SlidingWindowCompactor(
                omission_note=(
                    "[{num_removed} earlier messages of this conversation were "
                    "removed to fit the context window.]"
                )
            ),
            prompt_token_budget=prompt_budget,
        ),
    )
    pipeline.add_component(
        "llm",
        OpenAIChatGenerator(
            api_key=Secret.from_token(LLM_API_KEY),
            model=GENERATION_MODEL_ID,
            api_base_url=LLM_API_BASE,
            generation_kwargs={
                "temperature": LLM_TEMPERATURE,
                "top_p": LLM_TOP_P,
                "extra_body": {
                    "top_k": LLM_TOP_K,
                    "reasoning_effort": LLM_REASONING_EFFORT,
                },
            },
        ),
    )

    pipeline.connect("redis_storage.documents", "prompt_builder.documents")
    pipeline.connect("redis_storage.session_id", "prompt_builder.session_id")
    pipeline.connect("prompt_builder.prompt", "llm.messages")

    return pipeline
