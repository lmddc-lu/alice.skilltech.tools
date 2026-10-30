import hashlib
import logging
from collections.abc import Iterator
from pathlib import Path

from minio import Minio
from minio.datatypes import Object
from urllib3 import BaseHTTPResponse

logger = logging.getLogger(__name__)


class StorageListingError(Exception):
    """A storage listing or stat failed for a reason other than a missing object.

    Sync callers treat "not listed" as "no longer selected" and delete the
    matching chunks from the vector index, so a transient storage failure
    must raise instead of degrading to a partial (or empty) result.
    """


def object_etag(obj) -> str | None:
    """Normalized etag of a listed/statted object, or None when absent.

    Some S3 implementations quote etags in listings; strip the quotes so the
    value compares equal to the one stamped into chunk metadata at ingestion.
    """
    etag = getattr(obj, "etag", None)
    if not etag:
        return None
    return str(etag).strip('"')


def _file_md5(path: Path) -> str:
    """MD5 hex digest of a file's content, for comparison with S3 etags."""
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


class MinioStorage:
    def __init__(
        self, url: str, access_key: str, secret_key: str, region: str = "garage"
    ):
        self.client = Minio(
            endpoint=url,
            access_key=access_key,
            secret_key=secret_key,
            secure=False,
            region=region,
        )

    def _upload_with_retry(
        self, bucket: str, object_name: str, file_path: Path, max_retries: int = 3
    ) -> None:
        for attempt in range(max_retries):
            try:
                self.client.fput_object(
                    bucket_name=bucket,
                    object_name=object_name,
                    file_path=str(file_path),
                )
                logger.info(f"Uploaded {file_path} to {object_name}")
                break
            except Exception:
                if attempt == max_retries - 1:
                    raise
                logger.warning(
                    f"Upload attempt {attempt + 1} failed for {file_path}, retrying..."
                )

    def download_file(self, bucket: str, object_name: str, destination: Path) -> None:
        self.client.fget_object(
            bucket_name=bucket, object_name=object_name, file_path=str(destination)
        )

    def list_objects(self, bucket: str, prefix: str) -> Iterator[Object]:
        return self.client.list_objects(
            bucket_name=bucket, prefix=prefix, recursive=True
        )

    def remove_object(self, bucket: str, object_name: str) -> None:
        self.client.remove_object(bucket_name=bucket, object_name=object_name)
