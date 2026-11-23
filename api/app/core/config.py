import warnings
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AnyUrl,
    BeforeValidator,
    Field,
    HttpUrl,
    PostgresDsn,
    computed_field,
    model_validator,
)
from pydantic_core import MultiHostUrl
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_cors(v: Any) -> list[str] | str:
    if isinstance(v, str) and not v.startswith("["):
        return [i.strip() for i in v.split(",")]
    elif isinstance(v, list | str):
        return v
    raise ValueError(v)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file="../.env",
        env_ignore_empty=True,
        extra="ignore",
    )
    API_V1_STR: str = "/api/v1"
    API_V2_STR: str = "/api/v2"

    APP_S3_NAMESPACE: str = "alice"

    SECRET_KEY: str
    FRONTEND_HOST: str = "http://localhost:4200"
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"

    BACKEND_CORS_ORIGINS: Annotated[
        list[AnyUrl] | str, BeforeValidator(parse_cors)
    ] = []

    # container runs in UTC but schedules are stored as local wall-clock;
    # APScheduler's CronTrigger uses this zone (ZoneInfo handles DST).
    SCHEDULER_TIMEZONE: str = "Europe/Luxembourg"

    # Storage backend for the slowapi rate limiter. The compose files point
    # this at the shared valkey service so all uvicorn workers count together;
    # memory:// keeps per-process counters and only fits single-process runs
    # (tests, local scripts).
    RATELIMIT_STORAGE_URI: str = "memory://"

    # Pub/sub fan-out for supervised-session live updates (SSE) across
    # uvicorn workers. The compose files point this at the shared valkey
    # service on its own database, separate from the rate-limit counters;
    # memory:// keeps events in-process and only fits single-process runs
    # (tests, local scripts).
    EVENT_BUS_URL: str = "memory://"

    # Custom persona length. The persona is part of the system prompt, so it
    # competes with the retrieved sources, the history and the question for
    # the LLM context window (LLM_CONTEXT_WINDOW of the rag-pipeline); 40k
    # characters is about 11k tokens of a 64k window. Mirrored in the
    # frontend (core/chat-limits.ts).
    CHATBOT_PERSONA_MAX_CHARS: int = 40_000

    # Total size of a user's library files (uploads, text entries, imported
    # files), so one user cannot fill the object store and the indexing
    # queue on their own. Web pages have their own page budget.
    LIBRARY_STORAGE_LIMIT_BYTES: int = 1024**3

    # Library web pages need a Firecrawl server (FIRECRAWL_* on the workers).
    # Without one, set URL_SOURCES_ENABLED=false: pages can no longer be
    # added or fetched, and pages already linked to chatbots keep answering
    # from their stored copies.
    URL_SOURCES_ENABLED: bool = True

    # Library web pages. A crawl follows at most CRAWL_MAX_DEPTH link hops
    # and asks for at most CRAWL_MAX_PAGES pages. Page budgets count a single
    # page as 1 and a crawl as its page cap: CHATBOT_MAX_PAGES across the web
    # pages linked to one chatbot, LIBRARY_MAX_PAGES across a user's library.
    # Admins get the URL_ADMIN_* values instead.
    URL_CRAWL_MAX_DEPTH: int = Field(default=2, ge=1)
    URL_CRAWL_MAX_PAGES: int = Field(default=25, ge=1)
    URL_CHATBOT_MAX_PAGES: int = Field(default=50, ge=1)
    URL_LIBRARY_MAX_PAGES: int = Field(default=200, ge=1)
    URL_ADMIN_CRAWL_MAX_DEPTH: int = Field(default=5, ge=1)
    URL_ADMIN_CRAWL_MAX_PAGES: int = Field(default=100, ge=1)
    URL_ADMIN_CHATBOT_MAX_PAGES: int = Field(default=200, ge=1)
    URL_ADMIN_LIBRARY_MAX_PAGES: int = Field(default=1000, ge=1)
    # Addresses one add request may carry, and the longest address accepted.
    URL_ADD_MAX_URLS: int = Field(default=50, ge=1)
    URL_MAX_LENGTH: int = Field(default=2048, ge=1)

    # Supervised sessions. A session must end within MAX_HOURS of creation;
    # rooms per session are capped to keep the dashboard and the printable
    # hand-out usable. HISTORY_MAX_MESSAGES bounds the transcript slice sent
    # to the LLM on each turn.
    SUPERVISED_SESSION_MAX_HOURS: int = 24
    SUPERVISED_MAX_ROOMS_PER_SESSION: int = 60
    SUPERVISED_HISTORY_MAX_MESSAGES: int = 40
    # End-of-room summaries: retried up to MAX_ATTEMPTS, then the transcript
    # is deleted anyway.
    SUPERVISED_SUMMARY_MAX_ATTEMPTS: int = 3
    # SSE heartbeat cadence; must stay well under the 90 s idle cut-off of the
    # global reverse proxy. Presence TTL is what "connected" means on the
    # dashboard: a student stream refreshes it on every heartbeat.
    SUPERVISED_SSE_HEARTBEAT_SECONDS: int = 15
    SUPERVISED_PRESENCE_TTL_SECONDS: int = 45

    @computed_field  # type: ignore[prop-decorator]
    @property
    def all_cors_origins(self) -> list[str]:
        return [str(origin).rstrip("/") for origin in self.BACKEND_CORS_ORIGINS] + [
            self.FRONTEND_HOST
        ]

    PROJECT_NAME: str
    SENTRY_DSN: HttpUrl | None = None
    POSTGRES_SERVER: str
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = ""

    ENABLE_OAUTH_SIGNUP: bool = True
    OAUTH_MERGE_ACCOUNTS_BY_EMAIL: bool = False

    OPENID_PROVIDER_URL: str | None = None
    OAUTH_CLIENT_ID: str | None = None
    OAUTH_CLIENT_SECRET: str | None = None
    OAUTH_SCOPES: str = "openid email profile"

    OAUTH_PROVIDER_NAME: str = "OIDC"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def OAUTH_REDIRECT_URI(self) -> str:
        return f"{self.FRONTEND_HOST}/api/v2/oauth/callback"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def SQLALCHEMY_DATABASE_URI(self) -> PostgresDsn:
        return MultiHostUrl.build(  # type: ignore[return-value]
            scheme="postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=self.POSTGRES_PORT,
            path=self.POSTGRES_DB,
        )

    EMAILS_FROM_NAME: str | None = None

    @model_validator(mode="after")
    def _set_default_emails_from(self) -> Self:
        if not self.EMAILS_FROM_NAME:
            self.EMAILS_FROM_NAME = self.PROJECT_NAME
        return self

    def _check_default_secret(self, var_name: str, value: str | None) -> None:
        if value == "changethis":
            message = (
                f'The value of {var_name} is "changethis", '
                "for security, please change it, at least for deployments."
            )
            if self.ENVIRONMENT == "local":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    @model_validator(mode="after")
    def _enforce_non_default_secrets(self) -> Self:
        self._check_default_secret("SECRET_KEY", self.SECRET_KEY)
        self._check_default_secret("POSTGRES_PASSWORD", self.POSTGRES_PASSWORD)

        return self

    # job timeouts in minutes. running jobs are reaped after STALE_MINUTES
    # without progress, or ABSOLUTE_MINUTES total runtime (hard ceiling).
    JOB_RUNNING_STALE_MINUTES: int = 30
    JOB_RUNNING_ABSOLUTE_MINUTES: int = 360
    JOB_PENDING_TIMEOUT_MINUTES: int = 120
    # terminal jobs (and their job files/events) and chat completion errors
    # older than this are pruned by the daily retention sweep. <= 0 disables
    # the sweep.
    JOB_RETENTION_DAYS: int = 60
    # exported chatbot archives are deleted from storage this long after
    # their job ended, by the hourly export retention sweep. <= 0 disables
    # the sweep.
    EXPORT_RETENTION_HOURS: int = 24

    HAYSTACK_INFERENCE_URL: str
    HAYSTACK_INGESTION_URL: str
    # Chat answers streamed at once by one uvicorn worker; the API runs 8
    # workers. A slot is held for the whole answer, so a request beyond the
    # cap waits for one to free up before anything streams.
    HAYSTACK_INFERENCE_CONCURRENCY: int = 4

    # Index build configuration. These describe how Qdrant collections are
    # built by the rag-pipeline and must mirror its config; they let the API
    # detect "index drift" (embedding model swap, dim change, sparse toggle)
    # before a stale collection is queried. Qdrant exposes dim and sparse-ness
    # but NOT the embedding model, so a same-dim model swap would
    # otherwise return silently-wrong results. Defaults match the pipeline's
    # current values so existing collections fingerprint as up-to-date.
    EMBEDDING_MODEL: str = "qwen3-embedding:4b"
    EMBEDDING_DIM: int = 2560
    EMBEDDING_DISTANCE: str = "cosine"
    # Sparse model new and force-reindexed collections are built with, e.g.
    # "Qdrant/bm25". None means dense only. Existing collections keep the
    # sparse model recorded in their manifest (see index_manifest).
    SPARSE_EMBEDDING_MODEL: str | None = None
    # BM25 average chunk length in words (document-side length normalization).
    # 256.0 is fastembed's default.
    SPARSE_BM25_AVG_LEN: float = Field(default=256.0, gt=0)
    CHUNKER_TOKENIZER: str = "Qwen/Qwen2.5-0.5B"
    CHUNKER_MAX_TOKENS: int = 1024
    # Bump to force a rebuild when a quality-only change (e.g. chunking) that
    # isn't otherwise in the fingerprint should still invalidate collections.
    INDEX_SCHEMA_VERSION: int = 1
    # Drift policy applied before chat: "off" ignores, "warn" logs only
    # (default dormant), "block" rejects a stale KB with 409.
    INDEX_DRIFT_ENFORCEMENT: Literal["off", "warn", "block"] = "warn"

    PII_FILTER_URL: str

    RABBITMQ_URL: str

    MINIO_URL: str
    MINIO_ACCESS_KEY: str
    MINIO_SECRET_KEY: str
    MINIO_BUCKET_NAME: str
    MINIO_REGION: str


settings = Settings()  # type: ignore
