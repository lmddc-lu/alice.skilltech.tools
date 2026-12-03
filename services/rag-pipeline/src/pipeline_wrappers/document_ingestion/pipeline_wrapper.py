import os
import tempfile
import threading
import time
import traceback as tb_module
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from components.DoclingChunker import DoclingChunker
from components.DoclingServeConverter import (
    DoclingServeConverter,
    PictureDescriptionApi,
)
from config import (
    CHUNKER_MAX_TOKENS,
    CHUNKER_TOKENIZER,
    DOCLING_DO_FORMULA_ENRICHMENT,
    DOCLING_DO_PICTURE_DESCRIPTION,
    DOCLING_DOCUMENT_TIMEOUT,
    DOCLING_MAX_WAIT_TIME,
    DOCLING_OCR_LANG,
    DOCLING_OCR_PRESET,
    DOCLING_PDF_BACKEND,
    DOCLING_SERVE_API_KEY,
    DOCLING_SERVE_TIMEOUT,
    DOCLING_SERVE_URL,
    DOCLING_TABLE_MODE,
    EMBED_API_BASE,
    EMBED_API_KEY,
    JOB_TTL,
    LLM_API_BASE,
    LLM_API_KEY,
    PICTURE_DESCRIPTION_CONCURRENCY,
    PICTURE_DESCRIPTION_MODEL,
    PICTURE_DESCRIPTION_PROMPT,
    PICTURE_DESCRIPTION_TIMEOUT,
    QDRANT_HNSW_CONFIG,
    QDRANT_INDEX,
    QDRANT_TIMEOUT,
    QDRANT_URL,
    QDRANT_WRITE_MAX_ATTEMPTS,
    QDRANT_WRITE_RETRY_BACKOFF,
    REDIS_URL,
    SPARSE_EMBED_BATCH_SIZE,
)
from fastapi import UploadFile
from hayhooks import BasePipelineWrapper
from haystack import Pipeline
from haystack.components.embedders import OpenAIDocumentEmbedder
from haystack.components.writers import DocumentWriter
from haystack.core.errors import PipelineRuntimeError
from haystack.document_stores.types import DuplicatePolicy
from haystack.utils import Secret
from haystack_integrations.components.embedders.fastembed import (
    FastembedSparseDocumentEmbedder,
)
from haystack_integrations.document_stores.qdrant import QdrantDocumentStore
from index_config import (
    EmbeddingConfig,
    resolve_embedding_config,
    resolve_sparse_for_index,
)
from loguru import logger
from qdrant_client.http.exceptions import ResponseHandlingException
from RedisJobStore import CorruptJobResultError, RedisJobStore

from .components import DocumentLogger
from .file_metadata import (
    InvalidFileMetadataError,
    MissingUploadFilenameError,
    parse_file_metadata,
    require_upload_filenames,
)

# job stage shown while docling-serve reports each task status. The sync
# worker fails a job whose (status, stage, progress) stays unchanged for
# HAYSTACK_STALE_TIMEOUT, so the move from queued to converting must change it.
_DOCLING_STATUS_STAGES = {
    "pending": "waiting_for_converter",
    "started": "converting",
    "success": "running_pipeline",
    "failure": "running_pipeline",
}


def _picture_description_api() -> PictureDescriptionApi:
    """docling-serve options that send each picture to the LLM endpoint."""
    if not LLM_API_BASE:
        raise ValueError("DOCLING_DO_PICTURE_DESCRIPTION requires LLM_API_BASE")
    return PictureDescriptionApi(
        url=f"{LLM_API_BASE.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {LLM_API_KEY}"},
        params={
            "model": PICTURE_DESCRIPTION_MODEL,
            # the served gemma4 otherwise reasons before answering
            "reasoning_effort": "none",
        },
        timeout=PICTURE_DESCRIPTION_TIMEOUT,
        concurrency=PICTURE_DESCRIPTION_CONCURRENCY,
        prompt=PICTURE_DESCRIPTION_PROMPT,
    )


class IngestionPipelineWrapper(BasePipelineWrapper):
    """Document ingestion with optional hybrid search."""

    def setup(self) -> None:
        self._document_stores: dict[str, QdrantDocumentStore] = {}
        self._default_index = QDRANT_INDEX

        # Indexing pipelines are expensive to build: each loads native
        # tokenizer/ONNX models whose memory is never returned to the OS, so
        # rebuilding per job leaks. Cache them per config and reuse across jobs.
        self._pipelines: dict[
            tuple[str, EmbeddingConfig, bool], tuple[Pipeline, threading.Lock]
        ] = {}
        self._pipeline_cache_lock = threading.Lock()

        self.job_store = RedisJobStore(REDIS_URL, JOB_TTL)

        logger.info(f"Docling-serve URL: {DOCLING_SERVE_URL}")

    def _get_document_store(
        self,
        index_name: str | None,
        recreate: bool,
        cfg: EmbeddingConfig,
    ) -> QdrantDocumentStore:
        if index_name is None:
            index_name = self._default_index

        # Checked on every job, not only when the store is built: raises if an
        # existing collection was built with another sparse config, so new
        # chunks never get vectors that don't match the collection's. A
        # recreated or missing collection is built from ``cfg``.
        use_sparse = resolve_sparse_for_index(index_name, recreate, cfg.sparse)

        if recreate or index_name not in self._document_stores:
            logger.info(
                f"Creating document store for index: {index_name} with sparse embeddings: {use_sparse}"
            )
            self._document_stores[index_name] = QdrantDocumentStore(
                url=QDRANT_URL,
                index=index_name,
                embedding_dim=cfg.dim,
                recreate_index=recreate,
                use_sparse_embeddings=use_sparse,
                # only takes effect when the collection is (re)created
                sparse_idf=cfg.sparse is not None and cfg.sparse.uses_idf,
                hnsw_config=QDRANT_HNSW_CONFIG,
                timeout=QDRANT_TIMEOUT,
            )

        return self._document_stores[index_name]

    def _create_indexing_pipeline(
        self,
        document_store,
        force_ocr: bool,
        cfg: EmbeddingConfig,
    ) -> Pipeline:
        pipeline = Pipeline()

        pipeline.add_component(
            "converter",
            DoclingServeConverter(
                url=DOCLING_SERVE_URL,
                timeout=DOCLING_SERVE_TIMEOUT,
                api_key=DOCLING_SERVE_API_KEY,
                to_format="json",  # json lets us reconstruct DoclingDocument
                do_ocr=True,
                force_ocr=force_ocr,
                ocr_preset=DOCLING_OCR_PRESET,
                ocr_lang=DOCLING_OCR_LANG,
                pdf_backend=DOCLING_PDF_BACKEND,
                table_mode=DOCLING_TABLE_MODE,
                do_formula_enrichment=DOCLING_DO_FORMULA_ENRICHMENT,
                do_picture_description=DOCLING_DO_PICTURE_DESCRIPTION,
                picture_description_api=(
                    _picture_description_api()
                    if DOCLING_DO_PICTURE_DESCRIPTION
                    else None
                ),
                document_timeout=DOCLING_DOCUMENT_TIMEOUT,
                max_wait_time=DOCLING_MAX_WAIT_TIME,
            ),
        )

        pipeline.add_component(
            "chunker",
            DoclingChunker(
                tokenizer=CHUNKER_TOKENIZER,
                max_tokens=CHUNKER_MAX_TOKENS,
                merge_peers=True,
            ),
        )

        pipeline.add_component("log_chunked", DocumentLogger("CHUNKED"))

        use_sparse = document_store.use_sparse_embeddings
        if use_sparse:
            if cfg.sparse is None:
                raise ValueError(
                    f"Collection '{document_store.index}' is hybrid but the "
                    "embedding config has no sparse model"
                )
            pipeline.add_component(
                "sparse_embedder",
                FastembedSparseDocumentEmbedder(
                    model=cfg.sparse.model,
                    model_kwargs=cfg.sparse.model_kwargs,
                    batch_size=SPARSE_EMBED_BATCH_SIZE,
                ),
            )

        pipeline.add_component(
            "dense_embedder",
            OpenAIDocumentEmbedder(
                api_key=Secret.from_token(EMBED_API_KEY),
                model=cfg.model,
                api_base_url=EMBED_API_BASE,
            ),
        )

        pipeline.add_component("log_embedded", DocumentLogger("EMBEDDED"))

        pipeline.add_component(
            "writer",
            DocumentWriter(document_store=document_store, policy=DuplicatePolicy.SKIP),
        )

        pipeline.connect("converter.docling_documents", "chunker.docling_documents")
        pipeline.connect("converter.doc_metadata", "chunker.doc_metadata")
        pipeline.connect("chunker.documents", "log_chunked.documents")

        if use_sparse:
            pipeline.connect("log_chunked.documents", "sparse_embedder.documents")
            pipeline.connect("sparse_embedder", "dense_embedder")
            pipeline.connect("dense_embedder", "log_embedded.documents")
            pipeline.connect("log_embedded.documents", "writer.documents")
        else:
            pipeline.connect("log_chunked.documents", "dense_embedder.documents")
            pipeline.connect("dense_embedder", "log_embedded.documents")
            pipeline.connect("log_embedded.documents", "writer.documents")

        return pipeline

    def _get_indexing_pipeline(
        self,
        index_name: str | None,
        document_store,
        force_ocr: bool,
        cfg: EmbeddingConfig,
    ) -> tuple[Pipeline, threading.Lock]:
        """Return a cached indexing pipeline and its run lock for this config.

        Building a pipeline loads native tokenizer/ONNX models whose memory is
        never returned to the OS, so pipelines are cached per config and reused.
        The returned lock serializes runs on the shared instance, since Haystack
        components are not safe to run concurrently on one pipeline.
        """
        key = (index_name or self._default_index, cfg, bool(force_ocr))
        with self._pipeline_cache_lock:
            entry = self._pipelines.get(key)
            if entry is None:
                entry = (
                    self._create_indexing_pipeline(
                        document_store, force_ocr=force_ocr, cfg=cfg
                    ),
                    threading.Lock(),
                )
                self._pipelines[key] = entry
            return entry

    def _invalidate_pipeline_cache(self, index_name: str | None) -> None:
        """Drop cached pipelines bound to an index after it is recreated.

        A recreated index gets a fresh document store; pipelines built against
        the old store must be discarded so the writer targets the new one.
        """
        target = index_name or self._default_index
        with self._pipeline_cache_lock:
            stale = [key for key in self._pipelines if key[0] == target]
            for key in stale:
                del self._pipelines[key]

    def _save_uploaded_files(self, files: list[UploadFile]) -> list[str]:
        """Save uploaded files to a temp dir and return paths.

        :raises MissingUploadFilenameError: when an upload has no filename,
            checked before the temp dir is created so a rejected submit
            leaves nothing behind.
        """
        filenames = require_upload_filenames([file.filename for file in files])
        temp_dir = tempfile.mkdtemp()
        temp_paths = []

        for file, filename in zip(files, filenames, strict=True):
            safe_filename = Path(filename).name
            temp_path = os.path.join(temp_dir, safe_filename)

            with open(temp_path, "wb") as temp_file:
                content = file.file.read()
                temp_file.write(content)

            temp_paths.append(temp_path)
            file.file.seek(0)

        return temp_paths

    def _cleanup_temp_files(self, temp_paths: list[str]) -> None:
        for temp_path in temp_paths:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
                    temp_dir = os.path.dirname(temp_path)
                    if os.path.exists(temp_dir) and not os.listdir(temp_dir):
                        os.rmdir(temp_dir)
            except OSError as e:
                logger.warning(
                    "Could not clean up temporary file {temp_path}: {error}",
                    temp_path=temp_path,
                    error=str(e),
                )

    @staticmethod
    def _build_path_metadata(
        valid_paths: list[str], parsed_file_metadata: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Map each input path to its per-file metadata entry.

        Matches on basename via ``stored_filename`` (what the file was saved as
        on disk), falling back to ``filename``. The converter then carries the
        result onto its docling_documents/doc_metadata outputs, so the pipeline
        doesn't have to re-match by filename downstream.
        """
        meta_by_name: dict[str, dict[str, Any]] = {}
        for meta in parsed_file_metadata:
            for key in ("stored_filename", "filename"):
                name = meta.get(key)
                if name:
                    meta_by_name.setdefault(Path(name).name, meta)

        path_metadata: dict[str, dict[str, Any]] = {}
        for path in valid_paths:
            matched = meta_by_name.get(Path(path).name)
            if matched:
                path_metadata[path] = matched
        return path_metadata

    @staticmethod
    def _is_qdrant_connection_error(exc: BaseException) -> bool:
        """True when exc (or a cause in its chain) is a transient Qdrant
        connection failure.

        Qdrant closes idle keep-alive connections after ~5s; a reused stale
        connection surfaces as a RemoteProtocolError, wrapped by qdrant-client
        as ResponseHandlingException and by Haystack as PipelineRuntimeError.
        A fresh connection on retry succeeds.
        """
        transient = (
            ResponseHandlingException,
            httpx.RemoteProtocolError,
            httpx.ConnectError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.PoolTimeout,
        )
        seen: set[int] = set()
        current: BaseException | None = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if isinstance(current, transient):
                return True
            current = current.__cause__ or current.__context__
        return False

    def _docling_status_reporter(
        self, job_id: str, progress_pct: int
    ) -> Callable[[str], None]:
        """Return a callback that writes the docling task status of the file
        being converted to the job as its stage."""

        def report(task_status: str) -> None:
            if task_status not in _DOCLING_STATUS_STAGES:
                raise ValueError(
                    f"Unknown docling-serve task status {task_status!r} for job "
                    f"{job_id}; expected one of {list(_DOCLING_STATUS_STAGES)}"
                )
            self.job_store.update_job(
                job_id,
                status="running",
                stage=_DOCLING_STATUS_STAGES[task_status],
                progress_pct=progress_pct,
            )

        return report

    def _run_pipeline_with_qdrant_retry(
        self, pipeline: Pipeline, pipeline_input: dict, job_id: str
    ) -> dict:
        """Run the pipeline, retrying only on transient Qdrant connection errors.

        Any other failure (conversion, embedding) is raised immediately - only
        the stale-keep-alive write error is worth retrying, since a fresh
        connection resolves it. Raises the last error after exhausting attempts.
        """
        last_exc: PipelineRuntimeError | None = None
        for attempt in range(1, QDRANT_WRITE_MAX_ATTEMPTS + 1):
            try:
                return pipeline.run(pipeline_input)
            except PipelineRuntimeError as e:
                if not self._is_qdrant_connection_error(e):
                    raise
                last_exc = e
                if attempt < QDRANT_WRITE_MAX_ATTEMPTS:
                    logger.warning(
                        f"[Job {job_id}] Qdrant connection dropped on attempt "
                        f"{attempt}/{QDRANT_WRITE_MAX_ATTEMPTS}, retrying: {e}"
                    )
                    time.sleep(QDRANT_WRITE_RETRY_BACKOFF * attempt)
        if last_exc is None:
            raise ValueError(
                f"QDRANT_WRITE_MAX_ATTEMPTS must be at least 1, got {QDRANT_WRITE_MAX_ATTEMPTS}"
            )
        raise last_exc

    def _run_pipeline_background(
        self,
        job_id: str,
        valid_paths: list[str],
        temp_paths: list[str],
        index_name: str | None,
        recreate_index: bool,
        parsed_file_metadata: list[dict[str, Any]] | None,
        had_files: bool,
        force_ocr: bool = False,
        embedding_config: dict | str | None = None,
    ) -> None:
        """Run the ingestion pipeline in a thread, updating Redis job state."""
        try:
            self.job_store.update_job(job_id, status="running", stage="converting")

            # API-dictated embedding config (falls back to env). The same config
            # must shape both the store (dim/sparse) and the embedders (models).
            cfg = resolve_embedding_config(embedding_config)
            if recreate_index:
                self._invalidate_pipeline_cache(index_name)
            document_store = self._get_document_store(index_name, recreate_index, cfg)
            pipeline, run_lock = self._get_indexing_pipeline(
                index_name, document_store, force_ocr=force_ocr, cfg=cfg
            )

            self.job_store.update_job(
                job_id, status="running", stage="running_pipeline", progress_pct=30
            )

            logger.info(
                f"[Job {job_id}] Starting pipeline run with paths: {valid_paths}"
            )
            path_metadata = (
                self._build_path_metadata(valid_paths, parsed_file_metadata)
                if parsed_file_metadata
                else {}
            )

            # Run one file at a time: a whole-job run holds every file's
            # converted document, chunks and embeddings in memory at once, so
            # peak RSS grows with job size instead of the largest single file.
            documents_written = 0
            failed_files = []
            for file_index, path in enumerate(valid_paths):
                pipeline_input: dict[str, dict[str, Any]] = {
                    "converter": {
                        "paths": [path],
                        "on_docling_status": self._docling_status_reporter(
                            job_id, 30 + (60 * file_index) // len(valid_paths)
                        ),
                    }
                }
                if path in path_metadata:
                    pipeline_input["converter"]["path_metadata"] = {
                        path: path_metadata[path]
                    }
                with run_lock:
                    result = self._run_pipeline_with_qdrant_retry(
                        pipeline, pipeline_input, job_id
                    )
                documents_written += result.get("writer", {}).get(
                    "documents_written", 0
                )
                failed_files.extend(result.get("converter", {}).get("failed_files", []))
                self.job_store.update_job(
                    job_id,
                    status="running",
                    stage="running_pipeline",
                    progress_pct=30 + (60 * (file_index + 1)) // len(valid_paths),
                )

            self.job_store.update_job(
                job_id, status="running", stage="finalizing", progress_pct=90
            )

            all_failed = len(failed_files) == len(valid_paths)
            response = {
                "success": not all_failed,
                "processed_files": len(valid_paths),
                "documents_created": documents_written,
                "failed_files": failed_files,
                "recreated_index": recreate_index,
                "index_name": index_name or self._default_index,
                "file_paths": valid_paths,
                "upload_mode": had_files,
                "hybrid_search_enabled": document_store.use_sparse_embeddings,
            }

            if failed_files:
                # log full error detail (not just filenames) so admin triage
                # can recover Docling's failure reason from container logs
                # even if the Redis job store has expired.
                logger.warning(
                    f"[Job {job_id}] {len(failed_files)}/{len(valid_paths)} file(s) failed conversion: "
                    f"{[(f.get('filename'), f.get('error')) for f in failed_files]}"
                )

            if all_failed:
                error_msg = f"All {len(valid_paths)} file(s) failed conversion"
                logger.error(f"[Job {job_id}] {error_msg}")
                # store result first so callers can inspect failed_files details
                self.job_store.set_result(job_id, response)
                self.job_store.set_failed(job_id, error_msg)
            else:
                self.job_store.set_result(job_id, response)

        except Exception as e:
            logger.error(f"[Job {job_id}] Pipeline failed: {e}")
            logger.error(f"[Job {job_id}] Traceback: {tb_module.format_exc()}")
            self.job_store.set_failed(job_id, str(e))

        finally:
            if temp_paths:
                self._cleanup_temp_files(temp_paths)

    def run_api(
        self,
        files: list[UploadFile] | None = None,
        file_paths: list[str] | None = None,
        recreate_index: bool = False,
        index_name: str | None = None,
        file_metadata: str | None = None,
        force_ocr: bool = False,
        action: str = "submit",
        job_id: str | None = None,
        client_job_id: str | None = None,
        embedding_config: str | None = None,
    ) -> dict[str, Any]:
        """Run the ingestion pipeline.

        :param action: "submit", "status", or "result".
        :param file_metadata: JSON string of per-file metadata.
        :param client_job_id: the calling platform's job id, logged and kept
            in job metadata so this run can be correlated with the caller's
            job from either side.
        :param embedding_config: JSON string of the API-dictated embedding
            config ({model, dim, distance, sparse_model, sparse_bm25}); falls
            back to this service's env when absent.
        """
        if action == "status":
            if not job_id:
                return {"error": "job_id is required for action=status"}
            job = self.job_store.get_job(job_id)
            if not job:
                return {"error": f"Job {job_id} not found"}
            return job

        if action == "result":
            if not job_id:
                return {"error": "job_id is required for action=result"}
            job = self.job_store.get_job(job_id)
            if not job:
                return {"error": f"Job {job_id} not found"}
            if job["status"] not in ("completed", "failed"):
                return {"status": job["status"], "message": "Job is still running"}
            try:
                result = self.job_store.get_result(job_id)
            except CorruptJobResultError as e:
                logger.error(
                    "Could not read result of job {job_id}: {error}",
                    job_id=job_id,
                    error=str(e),
                )
                return {"error": str(e)}
            if job["status"] == "completed":
                return {"status": "completed", "result": result}
            # all_failed runs store per-file errors via set_result before
            # calling set_failed (see the pipeline run branch). Return that
            # payload so the worker can surface Docling-level error detail.
            response = {
                "status": "failed",
                "error": job.get("error", "Unknown error"),
            }
            if result is not None:
                response["result"] = result
            return response

        if action == "submit":
            # parsed before uploads are saved, so a rejected submit leaves no
            # temp files behind
            parsed_file_metadata = None
            if file_metadata:
                try:
                    parsed_file_metadata = parse_file_metadata(file_metadata)
                except InvalidFileMetadataError as e:
                    logger.error(f"Rejected submit, client_job_id={client_job_id}: {e}")
                    return {"error": str(e)}

            temp_paths = []
            processing_paths = []

            if files:
                try:
                    temp_paths = self._save_uploaded_files(files)
                except MissingUploadFilenameError as e:
                    logger.error(
                        "Rejected submit, client_job_id={client_job_id}: {error}",
                        client_job_id=client_job_id,
                        error=str(e),
                    )
                    return {"error": str(e)}
                processing_paths = temp_paths
            elif file_paths:
                processing_paths = file_paths
            else:
                return {"error": "No files or file_paths provided"}

            valid_paths = [p for p in processing_paths if Path(p).exists()]
            if not valid_paths:
                return {"error": "No valid file paths found"}

            new_job_id = self.job_store.create_job(
                metadata={
                    "file_count": len(valid_paths),
                    "index_name": index_name or self._default_index,
                    "client_job_id": client_job_id,
                }
            )
            logger.info(
                f"[Job {new_job_id}] Submitted: {len(valid_paths)} file(s), "
                f"index={index_name or self._default_index}, "
                f"client_job_id={client_job_id}"
            )

            thread = threading.Thread(
                target=self._run_pipeline_background,
                args=(
                    new_job_id,
                    valid_paths,
                    temp_paths,
                    index_name,
                    recreate_index,
                    parsed_file_metadata,
                    bool(files),
                    force_ocr,
                    embedding_config,
                ),
                daemon=True,
            )
            thread.start()

            return {"job_id": new_job_id, "status": "pending"}

        return {"error": f"Unknown action: {action}"}


PipelineWrapper = IngestionPipelineWrapper
