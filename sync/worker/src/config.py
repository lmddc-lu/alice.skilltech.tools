import os
from dataclasses import dataclass


@dataclass
class Config:
    rabbitmq_url: str
    minio_url: str
    minio_access_key: str
    minio_secret_key: str
    bucket_name: str
    # self-hosted Firecrawl behind its token-checking proxy (services/firecrawl);
    # both None on a deployment without web pages (URL_SOURCES_ENABLED=false
    # on the API), where a fetch fails and stored pages are still indexed
    firecrawl_url: str | None
    firecrawl_api_key: str | None
    max_retries: int = 3
    app_s3_namespace: str = "alice"
    haystack_stale_timeout: int = 900
    haystack_absolute_timeout: int = 86400
    # the worker claims one message at a time, a slow Moodle stalls it entirely
    moodle_request_timeout: int = 30
    # debounce so docling ticks don't flood rabbit and hammer the API db
    haystack_progress_pct_step: int = 5
    haystack_progress_max_interval_seconds: float = 30.0
    worker_metrics_port: int = 9100
    # where chatbot archives are built before upload; per container, emptied
    # at start-up, so it must never be a volume shared between replicas
    export_tmp_dir: str = "/tmp/exports"
    # wall-clock budget of one web page crawl: seconds per page of its cap,
    # never below the minimum. 10 s per page leaves room over the ~7.5 s per
    # page seen on a slow site (reach.lu, preprod 2026-11-20)
    url_crawl_seconds_per_page: float = 10.0
    url_crawl_min_budget_seconds: float = 300.0

    @classmethod
    def from_env(cls) -> "Config":
        required_vars = [
            "RABBITMQ_URL",
            "MINIO_URL",
            "MINIO_ACCESS_KEY",
            "MINIO_SECRET_KEY",
        ]
        missing = [var for var in required_vars if var not in os.environ]
        if missing:
            raise ValueError(
                f"Missing required environment variables: {', '.join(missing)}"
            )

        # compose passes an unset variable through as an empty string
        firecrawl_url = os.environ.get("FIRECRAWL_URL") or None
        firecrawl_api_key = os.environ.get("FIRECRAWL_API_KEY") or None
        if (firecrawl_url is None) != (firecrawl_api_key is None):
            raise ValueError(
                "FIRECRAWL_URL and FIRECRAWL_API_KEY must be set together, or "
                "both left empty to run without web pages"
            )

        return cls(
            rabbitmq_url=os.environ["RABBITMQ_URL"],
            minio_url=os.environ["MINIO_URL"],
            minio_access_key=os.environ["MINIO_ACCESS_KEY"],
            minio_secret_key=os.environ["MINIO_SECRET_KEY"],
            bucket_name=os.environ.get("BUCKET_NAME", "echt"),
            firecrawl_url=firecrawl_url,
            firecrawl_api_key=firecrawl_api_key,
            max_retries=int(os.environ.get("MAX_RETRIES", "3")),
            haystack_stale_timeout=int(os.environ.get("HAYSTACK_STALE_TIMEOUT", "900")),
            haystack_absolute_timeout=int(
                os.environ.get("HAYSTACK_ABSOLUTE_TIMEOUT", "86400")
            ),
            moodle_request_timeout=int(os.environ.get("MOODLE_REQUEST_TIMEOUT", "30")),
            haystack_progress_pct_step=int(
                os.environ.get("HAYSTACK_PROGRESS_PCT_STEP", "5")
            ),
            haystack_progress_max_interval_seconds=float(
                os.environ.get("HAYSTACK_PROGRESS_MAX_INTERVAL_SECONDS", "30")
            ),
            worker_metrics_port=int(os.environ.get("WORKER_METRICS_PORT", "9100")),
            export_tmp_dir=os.environ.get("EXPORT_TMP_DIR", "/tmp/exports"),
            url_crawl_seconds_per_page=float(
                os.environ.get("URL_CRAWL_SECONDS_PER_PAGE", "10")
            ),
            url_crawl_min_budget_seconds=float(
                os.environ.get("URL_CRAWL_MIN_BUDGET_SECONDS", "300")
            ),
        )
