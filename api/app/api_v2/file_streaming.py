"""Streaming helpers for serving stored uploads to the browser."""

from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from app.core.storage import StorageManager
from app.models.tables import UploadedFile

# rendered in the browser instead of downloaded
_INLINE_TYPES = {
    "application/pdf",
    "text/plain",
    "text/html",
    "text/csv",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/bmp",
}

# text formats browsers download as-is; served as text/plain so they show inline
_PLAIN_TEXT_TYPES = {"text/markdown", "text/x-tex", "application/x-latex"}


def content_disposition(filename: str, disposition: str) -> str:
    """``Content-Disposition`` value for ``disposition`` ("inline" or
    "attachment"). RFC 5987: ASCII fallback plus UTF-8 filename* for
    non-ASCII names."""
    ascii_filename = filename.encode("ascii", "replace").decode()
    utf8_filename = quote(filename)
    return (
        f'{disposition}; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{utf8_filename}"
    )


def stream_uploaded_file(uploaded_file: UploadedFile) -> StreamingResponse:
    """Stream an uploaded file from object storage for preview or download."""
    storage = StorageManager()
    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name,
            object_name=uploaded_file.storage_path,
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve file")

    media_type = (
        "text/plain"
        if uploaded_file.mime_type in _PLAIN_TEXT_TYPES
        else uploaded_file.mime_type
    )
    disposition_type = "inline" if media_type in _INLINE_TYPES else "attachment"

    headers = {
        "Content-Disposition": content_disposition(
            uploaded_file.original_filename, disposition_type
        ),
        "Content-Length": str(uploaded_file.file_size),
        # the browser must not guess another type, e.g. HTML hidden in an image
        "X-Content-Type-Options": "nosniff",
    }
    # uploaded HTML is served from the app's own origin: the sandbox gives it
    # an opaque origin so its scripts cannot reach the user's session. PDFs are
    # left out because Chrome refuses to render them in a sandbox.
    if media_type == "text/html":
        headers["Content-Security-Policy"] = "sandbox"

    return StreamingResponse(
        response.stream(),
        media_type=media_type,
        headers=headers,
    )


def read_stored_text(storage_path: str) -> str:
    """Read a stored text object's full content as UTF-8."""
    storage = StorageManager()
    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name,
            object_name=storage_path,
        )
        return response.read().decode("utf-8")
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to load text content")
