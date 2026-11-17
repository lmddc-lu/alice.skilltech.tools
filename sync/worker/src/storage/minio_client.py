import io
import logging
from collections.abc import Callable, Iterator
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


class _PartProgressReader(io.BufferedReader):
    """File reader that reports, from the reading thread, each time
    put_object has read another part."""

    def __init__(
        self,
        raw: io.FileIO,
        total: int,
        part_size: int,
        on_part: Callable[[int, int], None],
    ) -> None:
        super().__init__(raw)
        self._total = total
        self._part_size = part_size
        self._on_part = on_part
        self._done = 0
        self._reported_parts = 0

    def read(self, size: int | None = -1, /) -> bytes:
        data = super().read(size)
        self._done += len(data)
        parts = self._done // self._part_size
        if parts > self._reported_parts:
            self._reported_parts = parts
            self._on_part(self._done, self._total)
        return data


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

    def open_object(self, bucket: str, object_name: str) -> BaseHTTPResponse:
        """A readable stream of the object. The caller closes it and
        releases its connection."""
        return self.client.get_object(bucket_name=bucket, object_name=object_name)

    def upload_multipart(
        self,
        bucket: str,
        object_name: str,
        path: Path,
        part_size: int,
        on_part: Callable[[int, int], None],
    ) -> None:
        """Upload a local file in parts of part_size bytes, one part at a
        time from the calling thread.

        on_part(done_bytes, total_bytes) runs after each part is read, so the
        caller can publish progress or raise to stop; an exception aborts the
        multipart upload.
        """
        total = path.stat().st_size
        with _PartProgressReader(
            io.FileIO(path, "r"), total, part_size, on_part
        ) as reader:
            self.client.put_object(
                bucket_name=bucket,
                object_name=object_name,
                data=reader,
                length=total,
                content_type="application/zip",
                part_size=part_size,
                num_parallel_uploads=1,
            )
