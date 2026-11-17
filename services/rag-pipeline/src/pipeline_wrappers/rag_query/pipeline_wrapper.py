import threading
import time
from collections.abc import AsyncGenerator
from typing import Any

from config import (
    CONTEXTUALIZE_HISTORY_TURNS,
    CONTEXTUALIZE_MAX_RETRIES,
    CONTEXTUALIZE_MAX_TOKENS,
    CONTEXTUALIZE_QUERY_ENABLED,
    CONTEXTUALIZE_TEMPLATE,
    CONTEXTUALIZE_TIMEOUT,
    GENERATION_MODEL_ID,
    LLM_API_BASE,
    LLM_API_KEY,
    LLM_TOP_P,
    QDRANT_INDEX,
    REDIS_URL,
    SESSION_STORAGE_ENABLED,
    SESSION_TTL,
    TOP_K,
    USE_SPARSE_EMBEDDINGS,
)
from fastapi import HTTPException
from hayhooks import BasePipelineWrapper, async_streaming_generator
from haystack import Pipeline
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.dataclasses import ChatMessage
from haystack.utils import Secret
from index_config import (
    EmbeddingConfig,
    resolve_embedding_config,
    resolve_sparse_for_index,
)
from loguru import logger
from RedisSessionManager import RedisSessionManager

from .chat_messages import NoUserMessageError, split_question_and_history
from .pipeline_builder import create_document_store, create_rag_pipeline


class RAGPipelineWrapper(BasePipelineWrapper):
    """RAG query pipeline."""

    def setup(self) -> None:
        self._default_index = QDRANT_INDEX

        # Building a pipeline per request allocates Qdrant/OpenAI clients whose
        # freed memory glibc never returns to the OS, so worker RSS grows with
        # query volume. Pipelines are cached per config and reused; runs on a
        # shared pipeline are safe because streaming callbacks and top_k are
        # passed as per-run arguments, never set on components.
        self._pipelines: dict[tuple[str, EmbeddingConfig, bool], Pipeline] = {}
        self._pipelines_lock = threading.Lock()

        # Dedicated generator for query rewriting. Temperature 0 and thinking
        # off keep the rewrite deterministic and fast; it must emit only the
        # query text so it can be embedded directly. The call runs before any
        # token streams to the user, so it is bounded hard: explicit timeout,
        # retry, and token caps instead of the client defaults (30s x 6
        # attempts, unbounded output).
        self.query_rewriter = OpenAIChatGenerator(
            api_key=Secret.from_token(LLM_API_KEY),
            model=GENERATION_MODEL_ID,
            api_base_url=LLM_API_BASE,
            timeout=CONTEXTUALIZE_TIMEOUT,
            max_retries=CONTEXTUALIZE_MAX_RETRIES,
            generation_kwargs={
                "temperature": 0.0,
                "top_p": LLM_TOP_P,
                "max_tokens": CONTEXTUALIZE_MAX_TOKENS,
                "extra_body": {
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            },
        )

        self.session_manager: RedisSessionManager | None = None
        if SESSION_STORAGE_ENABLED:
            try:
                self.session_manager = RedisSessionManager(
                    redis_url=REDIS_URL, session_ttl=SESSION_TTL
                )
                logger.info("Valkey session storage enabled")
            except Exception as e:
                logger.warning(f"Failed to initialize Valkey session manager: {e}")
                logger.info("Session storage disabled, sources will not be cached")

        logger.info(
            f"RAG Pipeline initialized with hybrid search: {USE_SPARSE_EMBEDDINGS}"
        )
        logger.info(f"Session storage enabled: {SESSION_STORAGE_ENABLED}")

    def _get_pipeline(self, index_name: str | None = None, embedding_config=None):
        """Return a cached pipeline for this config, building it on first use.
        Returns (pipeline, use_sparse) so the caller can shape pipeline inputs
        to match the collection's retriever.

        ``embedding_config`` is the API-dictated config (dict or JSON string);
        it falls back to this service's env when absent.

        Sparse-ness is re-resolved against Qdrant on every call and is part of
        the cache key: when a reindex flips a collection between dense and
        sparse, the next query builds a fresh pipeline against the new
        collection instead of reusing a stale one.
        """
        name = index_name or self._default_index
        cfg = resolve_embedding_config(embedding_config)
        # an existing collection's actual sparse-ness wins; the dictated config
        # is the desired default for a not-yet-built collection.
        use_sparse = resolve_sparse_for_index(
            name, desired_sparse=bool(cfg["sparse_model"])
        )
        key = (name, cfg["model"], cfg["sparse_model"], cfg["dim"], use_sparse)
        with self._pipelines_lock:
            pipeline = self._pipelines.get(key)
            if pipeline is None:
                document_store = create_document_store(
                    name, use_sparse=use_sparse, embedding_dim=cfg["dim"]
                )
                pipeline = create_rag_pipeline(
                    document_store,
                    self.session_manager,
                    embed_model=cfg["model"],
                    sparse_model=cfg["sparse_model"],
                )
                self._pipelines[key] = pipeline
        return pipeline, use_sparse

    def _convert_history_to_messages(
        self, conversation_history: list[dict[str, str]] | None
    ) -> list[ChatMessage]:
        if not conversation_history:
            return []

        messages = []
        for msg in conversation_history:
            role = msg.get("role", "user")
            content = msg.get("content", "")

            if role == "user":
                messages.append(ChatMessage.from_user(content))
            elif role == "assistant":
                messages.append(ChatMessage.from_assistant(content))
            elif role == "system":
                messages.append(ChatMessage.from_system(content))
            else:
                messages.append(ChatMessage.from_user(content))

        return messages

    async def _contextualize_query(
        self, question: str, conversation_history: list[dict[str, str]]
    ) -> str:
        """Rewrite a follow-up question into a standalone retrieval query.

        Resolves pronouns and ellipsis against the recent conversation so the
        embedded search query carries the topic the user is referring to.
        Returns the question unchanged when there is no history to resolve
        against or the model returns an empty rewrite.
        """
        if not conversation_history:
            return question

        recent = conversation_history[-CONTEXTUALIZE_HISTORY_TURNS:]
        history_text = "\n".join(f"{msg['role']}: {msg['content']}" for msg in recent)
        prompt = CONTEXTUALIZE_TEMPLATE.format(history=history_text, question=question)

        # Contextualization only improves retrieval; a rewrite failure must
        # not take the whole turn down, so it degrades to the raw question
        # with a warning instead of raising.
        start = time.monotonic()
        try:
            result = await self.query_rewriter.run_async(
                messages=[ChatMessage.from_user(prompt)]
            )
        except Exception as e:
            logger.warning(
                f"Query contextualization failed after "
                f"{time.monotonic() - start:.1f}s, using raw question. "
                f"error={type(e).__name__}: {e}"
            )
            logger.debug(f"Failed rewrite input: question={question!r}")
            return question

        duration = time.monotonic() - start
        replies = result.get("replies", [])
        rewritten = (replies[0].text or "").strip() if replies else ""

        if not rewritten:
            logger.warning(
                f"Query contextualization returned empty after {duration:.1f}s; "
                f"using raw question"
            )
            logger.debug(f"Empty rewrite input: question={question!r}")
            return question

        logger.debug(
            f"Query contextualized in {duration:.1f}s: {question!r} -> {rewritten!r}"
        )
        return rewritten

    def _prepare_pipeline_inputs(
        self,
        question: str,
        chat_messages: list[ChatMessage],
        session_id: str | None = None,
        system_prompt: str | None = None,
        rag_template: str | None = None,
        cite_sources: bool = True,
        use_sparse: bool = False,
        retrieval_query: str | None = None,
        top_k: int | None = None,
        *,
        knowledge_only_file_ids: list[str],
    ) -> dict[str, Any]:
        # The prompt sees the user's real question; the embedder sees the
        # (possibly rewritten) retrieval query. They diverge only when
        # contextualization is on.
        search_text = retrieval_query if retrieval_query is not None else question

        # top_k travels as a run argument: the pipeline is shared across
        # requests, so the retriever component must never be mutated.
        pipeline_inputs = {
            "prompt_builder": {
                "query": question,
                "conversation_history": chat_messages,
                "cite_sources": cite_sources,
                "knowledge_only_file_ids": knowledge_only_file_ids,
            },
            "redis_storage": {
                "session_id": session_id,
                "knowledge_only_file_ids": knowledge_only_file_ids,
            },
            "retriever": {"top_k": sources_top_k * RETRIEVAL_CANDIDATE_FACTOR},
            "duplicate_filter": {"top_k": sources_top_k},
        }

        if system_prompt is not None:
            pipeline_inputs["prompt_builder"]["system_prompt"] = system_prompt
        if rag_template is not None:
            pipeline_inputs["prompt_builder"]["rag_template"] = rag_template

        if use_sparse:
            pipeline_inputs["sparse_embedder"] = {"text": search_text}
            pipeline_inputs["dense_embedder"] = {"text": search_text}
        else:
            pipeline_inputs["embedder"] = {"text": search_text}

        return pipeline_inputs

    async def run_chat_completion_async(
        self, model: str, messages: list[dict], body: dict
    ) -> AsyncGenerator:
        """OpenAI-compatible async chat completion endpoint."""
        knowledge_only_file_ids = knowledge_only_file_ids_from_body(body)
        try:
            question, conversation_history = split_question_and_history(messages)
        except NoUserMessageError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        use_sparse: bool | None = None
        try:
            top_k = body.get("top_k", TOP_K)
            index_name = body.get("index_name", None)
            custom_chat_id = body.get("custom_id")
            system_prompt = body.get("system_prompt")
            rag_template = body.get("rag_template")
            cite_sources = body.get("cite_sources", True)
            embedding_config = body.get("embedding_config")
            contextualize_query = body.get(
                "contextualize_query", CONTEXTUALIZE_QUERY_ENABLED
            )

            if not custom_chat_id:
                timestamp = int(time.time() * 1000)
                custom_chat_id = f"{model}-{timestamp}"

            retrieval_query = question
            if contextualize_query:
                retrieval_query = await self._contextualize_query(
                    question, conversation_history
                )

            pipeline, use_sparse = self._get_pipeline(index_name, embedding_config)

            chat_messages = self._convert_history_to_messages(conversation_history)
            pipeline_inputs = self._prepare_pipeline_inputs(
                question,
                chat_messages,
                custom_chat_id,
                system_prompt,
                rag_template,
                cite_sources,
                use_sparse=use_sparse,
                retrieval_query=retrieval_query,
                top_k=top_k,
                knowledge_only_file_ids=knowledge_only_file_ids,
            )

            return async_streaming_generator(
                pipeline=pipeline, pipeline_run_args=pipeline_inputs
            )

        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=_error_detail(
                    str(e), index_name or self._default_index, use_sparse
                ),
            ) from e

    async def run_api_async(
        self,
        question: str,
        knowledge_only_file_ids: list[str],
        top_k: int | None = None,
        conversation_history: list[dict[str, str]] | None = None,
        index_name: str | None = None,
        system_prompt: str | None = None,
        rag_template: str | None = None,
        cite_sources: bool = True,
        embedding_config: dict | str | None = None,
        contextualize_query: bool | None = None,
    ) -> dict[str, Any]:
        """Answer a question with document context."""
        if top_k is None:
            top_k = TOP_K
        if contextualize_query is None:
            contextualize_query = CONTEXTUALIZE_QUERY_ENABLED

        use_sparse: bool | None = None
        try:
            retrieval_query = question
            if contextualize_query:
                retrieval_query = await self._contextualize_query(
                    question, conversation_history or []
                )

            pipeline, use_sparse = self._get_pipeline(index_name, embedding_config)

            chat_messages = self._convert_history_to_messages(conversation_history)
            pipeline_inputs = self._prepare_pipeline_inputs(
                question,
                chat_messages,
                system_prompt=system_prompt,
                rag_template=rag_template,
                cite_sources=cite_sources,
                use_sparse=use_sparse,
                retrieval_query=retrieval_query,
                top_k=top_k,
                knowledge_only_file_ids=knowledge_only_file_ids,
            )

            result = await pipeline.run_async(
                pipeline_inputs,
                include_outputs_from={"llm", "redis_storage", "prompt_builder"},
            )

            llm_replies = result.get("llm", {}).get("replies", [])
            redis_result = result.get("redis_storage", {})
            prompt_builder_result = result.get("prompt_builder", {})

            answer_text = ""
            if llm_replies and len(llm_replies) > 0:
                answer_text = llm_replies[0].text

            session_id = redis_result.get("session_id")
            documents = redis_result.get("documents", [])
            citations = prompt_builder_result.get("citations", [])

            response = {
                "success": True,
                "answer": answer_text,
                "citations": citations,
                "session_id": session_id,
                "question": question,
                "index_name": index_name or self._default_index,
                "conversation_history": conversation_history,
                "hybrid_search_enabled": use_sparse,
                "retrieved_documents": len(documents),
                "top_k": top_k,
                "session_storage_enabled": SESSION_STORAGE_ENABLED,
            }

            if system_prompt is not None:
                response["custom_system_prompt"] = True
            if rag_template is not None:
                response["custom_rag_template"] = True

            return response

        except Exception as e:
            logger.exception(f"Error in RAG pipeline: {e}")
            raise HTTPException(
                status_code=500,
                detail=_error_detail(
                    str(e), index_name or self._default_index, use_sparse
                ),
            ) from e


PipelineWrapper = RAGPipelineWrapper
