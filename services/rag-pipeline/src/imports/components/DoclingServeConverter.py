"""Haystack component for document conversion via docling-serve API."""

import base64
import json
import mimetypes
import re
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any, TypedDict

import httpx
from docling_core.types import DoclingDocument
from docling_core.types.doc import DescriptionMetaField, PictureMeta
from haystack import component
from loguru import logger
from PIL import Image

# error_code on a failed_files entry whose conversion exceeded max_wait_time
# or stopped at docling's document_timeout; the sync worker reads it to record
# the file as a timeout
CONVERSION_TIMEOUT_ERROR_CODE = "conversion_timeout"

# category docling puts on the error item when document_timeout cut the
# conversion short; the result then only holds the pages built before the limit
DOCLING_TIMEOUT_ERROR_CATEGORY = "timeout"

# a picture description as PICTURE_DESCRIPTION_PROMPT asks for it: a
# "Language: ..." line, then the paragraph that gets indexed
_PICTURE_DESCRIPTION_FORMAT = re.compile(
    r"Language: [^\n]+\n+(?P<paragraph>\S.*)", re.DOTALL
)


# files docling-serve reads with its "image" input format: a standalone image
# becomes one page, and docling only describes the picture items its layout
# model finds on it (none for a text card or a small image)
IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
)

# longest side of the image sent for its description. Vision models
# downscale far below this anyway; it keeps a photo's PNG payload small
IMAGE_DESCRIPTION_MAX_SIDE = 2048

# attempts per image description request; only connection errors, 429 and 5xx
# are retried, as docling does for its picture description requests
IMAGE_DESCRIPTION_ATTEMPTS = 3


class ImageDescriptionError(Exception):
    """The description API gave no usable description for an image file."""


class PictureDescriptionApi(TypedDict):
    """docling-serve ``picture_description_api`` options: an OpenAI-compatible
    chat completions endpoint that receives one picture per request."""

    url: str
    headers: dict[str, str]
    # extra chat completion body fields (model, reasoning_effort, ...)
    params: dict[str, str | int]
    timeout: float
    concurrency: int
    prompt: str


def _pictures_with_failed_description(docling_doc: DoclingDocument) -> list[str]:
    """Return the refs of pictures whose description request failed.

    docling does not fail the conversion when the description API errors: it
    logs the error and stores an empty description. Pictures it skips (too
    small) get no description at all, so they are not reported here.
    """
    return [
        picture.self_ref
        for picture in docling_doc.pictures
        if picture.meta is not None
        and picture.meta.description is not None
        and not picture.meta.description.text.strip()
    ]


def _pictures_with_malformed_description(
    docling_doc: DoclingDocument,
) -> dict[str, str]:
    """Return ref -> description text of the described pictures whose
    description does not start with the "Language: ..." line."""
    return {
        picture.self_ref: picture.meta.description.text
        for picture in docling_doc.pictures
        if picture.meta is not None
        and picture.meta.description is not None
        and _PICTURE_DESCRIPTION_FORMAT.fullmatch(picture.meta.description.text.strip())
        is None
    }


def _image_data_uri(file_path: Path) -> str:
    """The image as an RGBA PNG data URI, the form docling sends a picture in,
    shrunk to IMAGE_DESCRIPTION_MAX_SIDE. Only the first frame of an animated
    GIF or multi-page TIFF is kept."""
    with Image.open(file_path) as image:
        frame = image.convert("RGBA")
    frame.thumbnail((IMAGE_DESCRIPTION_MAX_SIDE, IMAGE_DESCRIPTION_MAX_SIDE))
    buffer = BytesIO()
    frame.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _add_whole_image_description(
    docling_doc: DoclingDocument, description: str
) -> None:
    """Append a picture standing for the whole image, carrying its description.

    The chunker writes a picture's description into the chunk text, after any
    text docling read from the image, so the image is searchable by what it
    shows even when it has no text.
    """
    picture = docling_doc.add_picture()
    picture.meta = PictureMeta(description=DescriptionMetaField(text=description))


def _drop_description_language_lines(docling_doc: DoclingDocument) -> None:
    """Keep only the paragraph of each picture description, so the
    "Language: ..." line is not indexed. run calls it only once
    _pictures_with_malformed_description found no malformed description, so
    every description matches _PICTURE_DESCRIPTION_FORMAT as a whole."""
    for picture in docling_doc.pictures:
        if picture.meta is not None and picture.meta.description is not None:
            picture.meta.description.text = _PICTURE_DESCRIPTION_FORMAT.sub(
                r"\g<paragraph>", picture.meta.description.text.strip(), count=1
            )


@component
class DoclingServeConverter:
    """Convert documents through a remote docling-serve instance.

    Uses the async API to submit jobs and poll for results.
    """

    def __init__(
        self,
        url: str,
        timeout: float,
        api_key: str | None = None,
        from_formats: list[str] | None = None,
        to_format: str = "json",
        do_ocr: bool = True,
        force_ocr: bool = False,
        ocr_preset: str = "easyocr",
        ocr_lang: list[str] | None = None,
        pdf_backend: str = "docling_parse",
        table_mode: str = "accurate",
        do_table_structure: bool = True,
        do_formula_enrichment: bool = False,
        include_images: bool = False,
        do_picture_description: bool = False,
        picture_description_api: PictureDescriptionApi | None = None,
        abort_on_error: bool = False,
        document_timeout: float = 600.0,
        poll_interval: float = 2.0,
        max_wait_time: float = 600.0,
    ):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.api_key = api_key

        self.from_formats = from_formats or [
            "docx",
            "pptx",
            "html",
            "image",
            "pdf",
            "asciidoc",
            "md",
            "csv",
            "xlsx",
        ]
        self.to_format = to_format
        self.do_ocr = do_ocr
        self.force_ocr = force_ocr
        self.ocr_preset = ocr_preset
        self.ocr_lang = ocr_lang or ["en", "fr", "de"]
        self.pdf_backend = pdf_backend
        self.table_mode = table_mode
        self.do_table_structure = do_table_structure
        self.do_formula_enrichment = do_formula_enrichment
        self.include_images = include_images
        if do_picture_description and picture_description_api is None:
            raise ValueError("do_picture_description requires picture_description_api")
        self.do_picture_description = do_picture_description
        self.picture_description_api = picture_description_api
        self.abort_on_error = abort_on_error
        self.document_timeout = document_timeout

        self.poll_interval = poll_interval
        self.max_wait_time = max_wait_time

    def _get_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return headers

    def _submit_file_async(
        self, client: httpx.Client, file_path: Path, describe_pictures: bool
    ) -> str:
        """Submit a file for async conversion and return task_id.

        describe_pictures asks docling to describe the picture items it finds.
        """
        endpoint = f"{self.url}/v1/convert/file/async"

        data = {
            "from_formats": self.from_formats,
            "to_formats": [self.to_format],
            "do_ocr": str(self.do_ocr).lower(),
            "force_ocr": str(self.force_ocr).lower(),
            "ocr_preset": self.ocr_preset,
            "pdf_backend": self.pdf_backend,
            "table_mode": self.table_mode,
            "do_table_structure": str(self.do_table_structure).lower(),
            "do_formula_enrichment": str(self.do_formula_enrichment).lower(),
            "include_images": str(self.include_images).lower(),
            "do_picture_description": str(describe_pictures).lower(),
            "abort_on_error": str(self.abort_on_error).lower(),
            "document_timeout": str(self.document_timeout),
        }
        if describe_pictures:
            data["picture_description_api"] = json.dumps(self.picture_description_api)

        data["ocr_lang"] = self.ocr_lang

        # docling probes the content of a .txt file before reading it as
        # Markdown, and csv.Sniffer takes prose with a few commas or tabs for
        # CSV, which docling's CSV backend then fails to parse. Under a .md
        # name docling reads the text as Markdown without probing. run puts
        # the user-facing filename back on the converted document.
        upload_name = (
            file_path.with_suffix(".md").name
            if file_path.suffix.lower() == ".txt"
            else file_path.name
        )
        mime_type = self._get_mime_type(Path(upload_name))
        with open(file_path, "rb") as f:
            files = {"files": (upload_name, f, mime_type)}

            # multipart sets its own Content-Type
            headers = self._get_headers()
            headers.pop("Content-Type", None)

            response = client.post(
                endpoint,
                data=data,
                files=files,
                headers=headers,
            )

        response.raise_for_status()
        result = response.json()
        return result["task_id"]

    def _poll_for_result(
        self,
        client: httpx.Client,
        task_id: str,
        file_name: str,
        on_status: Callable[[str], None] | None,
    ) -> dict[str, Any]:
        """Poll for task completion and return result.

        max_wait_time bounds the time the task waits in docling-serve's queue
        and, separately, the time docling spends converting it once a worker
        picks it up. docling-serve cannot cancel a task, so a file given up
        on while still queued would be converted later for nobody; waiting
        behind other files must not eat into the conversion budget.

        on_status is called with each new docling task status (pending,
        started, success, failure).
        """
        poll_endpoint = f"{self.url}/v1/status/poll/{task_id}"
        result_endpoint = f"{self.url}/v1/result/{task_id}"

        # restarted when docling starts converting the task
        start_time = time.time()
        last_status: str | None = None

        while True:
            response = client.get(poll_endpoint, headers=self._get_headers())
            response.raise_for_status()
            status_data = response.json()

            task_status = status_data.get("task_status", "unknown")
            task_position = status_data.get("task_position", "?")

            if task_status != last_status:
                if task_status == "started":
                    start_time = time.time()
                if on_status is not None:
                    on_status(task_status)
                last_status = task_status

            elapsed = time.time() - start_time

            if task_status == "success":
                logger.info(f"{file_name}: Conversion complete, fetching result")
                result_response = client.get(
                    result_endpoint, headers=self._get_headers()
                )
                result_response.raise_for_status()
                return result_response.json()

            elif task_status == "failure":
                # result endpoint may carry richer error details than status
                error_details = status_data.get("errors", [])
                try:
                    result_response = client.get(
                        result_endpoint, headers=self._get_headers()
                    )
                    if result_response.status_code == 200:
                        result_data = result_response.json()
                        error_details = result_data.get("errors", error_details)
                except Exception:
                    pass
                raise RuntimeError(
                    f"Conversion failed for {file_name}: {error_details}"
                )

            if elapsed > self.max_wait_time:
                if task_status == "pending":
                    raise TimeoutError(
                        f"Waited {self.max_wait_time}s in the docling-serve queue "
                        f"without starting (position {task_position})"
                    )
                raise TimeoutError(f"Conversion timed out after {self.max_wait_time}s")

            if task_status in ("pending", "started"):
                logger.info(
                    f"{file_name}: Status={task_status}, position={task_position}, elapsed={elapsed:.1f}s"
                )
                time.sleep(self.poll_interval)

            else:
                logger.warning(f"{file_name}: Unknown status: {task_status}")
                time.sleep(self.poll_interval)

    def _describe_image(
        self, client: httpx.Client, file_path: Path, display_name: str
    ) -> str:
        """Describe a whole image file with the picture description API.

        Sends the request docling sends for one picture (the image, then
        the prompt, plus the API params) and returns the raw reply, its
        "Language: ..." line included. Connection errors, 429 and 5xx are
        retried with a warning; raises ImageDescriptionError with the last
        error, or at once for another status or an empty reply.
        """
        api = self.picture_description_api
        if api is None:
            raise ValueError("_describe_image requires picture_description_api")
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": _image_data_uri(file_path)},
                        },
                        {"type": "text", "text": api["prompt"]},
                    ],
                }
            ],
            **api["params"],
        }

        last_error = ""
        for attempt in range(1, IMAGE_DESCRIPTION_ATTEMPTS + 1):
            try:
                response = client.post(
                    api["url"],
                    headers=api["headers"],
                    json=payload,
                    timeout=api["timeout"],
                )
            except httpx.TransportError as e:
                last_error = f"{type(e).__name__}: {e}"
            else:
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}: {response.text[:500]}"
                elif response.is_error:
                    raise ImageDescriptionError(
                        f"Image description of {display_name} refused by "
                        f"{api['url']} (model {api['params'].get('model')}): "
                        f"HTTP {response.status_code}: {response.text[:500]}"
                    )
                else:
                    content = response.json()["choices"][0]["message"]["content"]
                    if not content or not content.strip():
                        raise ImageDescriptionError(
                            f"Image description of {display_name} came back "
                            f"empty from {api['url']} (model "
                            f"{api['params'].get('model')}): {response.text[:500]}"
                        )
                    return str(content)
            logger.warning(
                f"Image description attempt {attempt}/{IMAGE_DESCRIPTION_ATTEMPTS} "
                f"failed for {display_name}: {last_error}"
            )
        raise ImageDescriptionError(
            f"Image description of {display_name} failed after "
            f"{IMAGE_DESCRIPTION_ATTEMPTS} attempts at {api['url']} (model "
            f"{api['params'].get('model')}): {last_error}"
        )

    def _get_mime_type(self, file_path: Path) -> str:
        mime_type, _ = mimetypes.guess_type(file_path.name)
        return mime_type or "application/octet-stream"

    def _extract_docling_document(
        self, result: dict[str, Any]
    ) -> DoclingDocument | None:
        doc = result.get("document", {})
        json_content = doc.get("json_content")

        if not json_content:
            return None

        try:
            return DoclingDocument.model_validate(json_content)
        except Exception as e:
            logger.error(f"Failed to reconstruct DoclingDocument: {e}")
            return None

    @component.output_types(
        docling_documents=list[DoclingDocument],
        doc_metadata=list[dict[str, Any]],
        failed_files=list[dict[str, str]],
    )
    def run(
        self,
        paths: list[str | Path],
        meta: dict[str, Any] | None = None,
        path_metadata: dict[str, dict[str, Any]] | None = None,
        on_docling_status: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Convert documents using the docling-serve async API.

        :param path_metadata: per-path metadata (file_id, filename, mime_type,
            source_url, ...), keyed by path string or basename. Travels with each
            produced DoclingDocument via the parallel ``doc_metadata`` output so
            downstream components don't need filename matching.
        :param on_docling_status: called with each new docling task status
            (pending, started, success, failure) of the file being converted.
        """
        docling_documents = []
        doc_metadata: list[dict[str, Any]] = []
        failed_files = []
        meta = meta or {}

        path_meta_lookup: dict[str, dict[str, Any]] = {}
        if path_metadata:
            for key, value in path_metadata.items():
                path_meta_lookup[key] = value
                path_meta_lookup[Path(key).name] = value

        with httpx.Client(timeout=self.timeout) as client:
            for path in paths:
                file_path = Path(path)

                if not file_path.exists():
                    logger.warning(f"File not found: {file_path}")
                    failed_files.append(
                        {"filename": str(path), "error": "File not found"}
                    )
                    continue

                file_meta = (
                    path_meta_lookup.get(str(path))
                    or path_meta_lookup.get(file_path.name)
                    or {}
                )
                display_name = file_meta.get("filename") or file_path.name

                # a standalone image is described whole below, like a picture
                # in a PDF; docling's own pass would only describe the regions
                # its layout model labels as pictures, often none
                describe_whole_image = (
                    self.do_picture_description
                    and file_path.suffix.lower() in IMAGE_SUFFIXES
                )

                try:
                    logger.info(f"Submitting file to docling-serve: {display_name}")

                    task_id = self._submit_file_async(
                        client,
                        file_path,
                        describe_pictures=(
                            self.do_picture_description and not describe_whole_image
                        ),
                    )
                    logger.info(f"{display_name}: Submitted, task_id={task_id}")

                    result = self._poll_for_result(
                        client, task_id, display_name, on_docling_status
                    )

                    status = result.get("status", "unknown")
                    if status == "failure":
                        errors = result.get("errors", [])
                        logger.error(f"Conversion failed for {display_name}: {errors}")
                        failed_files.append(
                            {"filename": display_name, "error": str(errors)}
                        )
                        continue

                    if status == "partial_success":
                        errors = result.get("errors", [])
                        timeout_errors = [
                            e.get("error_message", "")
                            for e in errors
                            if e.get("category") == DOCLING_TIMEOUT_ERROR_CATEGORY
                        ]
                        # indexing a truncated document would silently drop
                        # every page past the limit
                        if timeout_errors:
                            logger.error(
                                f"Conversion of {display_name} stopped at "
                                f"document_timeout={self.document_timeout}s: {timeout_errors}"
                            )
                            failed_files.append(
                                {
                                    "filename": display_name,
                                    "error": (
                                        f"Timeout: docling stopped at document_timeout="
                                        f"{self.document_timeout}s: {'; '.join(timeout_errors)}"
                                    ),
                                    "error_code": CONVERSION_TIMEOUT_ERROR_CODE,
                                }
                            )
                            continue
                        # single pages docling could not parse; the rest of
                        # the document is still indexed
                        logger.warning(
                            f"Partial conversion of {display_name}: {errors}"
                        )

                    docling_doc = self._extract_docling_document(result)

                    if not docling_doc:
                        logger.warning(
                            f"No DoclingDocument extracted from {display_name}"
                        )
                        failed_files.append(
                            {
                                "filename": display_name,
                                "error": "No document extracted from conversion result",
                            }
                        )
                        continue

                    # added before the picture checks below, which then
                    # validate it and drop its language line like docling's
                    if describe_whole_image:
                        _add_whole_image_description(
                            docling_doc,
                            self._describe_image(client, file_path, display_name),
                        )

                    failed_pictures = (
                        _pictures_with_failed_description(docling_doc)
                        if self.do_picture_description
                        else []
                    )
                    # indexing without them would silently drop the picture
                    # content the description is meant to make searchable
                    if failed_pictures:
                        logger.error(
                            f"Picture description failed for {display_name}: "
                            f"{failed_pictures}"
                        )
                        failed_files.append(
                            {
                                "filename": display_name,
                                "error": (
                                    f"Picture description failed for "
                                    f"{len(failed_pictures)} picture(s) "
                                    f"{failed_pictures}: the description API "
                                    f"returned an error, see docling-serve logs"
                                ),
                            }
                        )
                        continue

                    malformed_pictures = (
                        _pictures_with_malformed_description(docling_doc)
                        if self.do_picture_description
                        else {}
                    )
                    # the model did not follow the prompt's format, so its
                    # language line cannot be told apart from the paragraph
                    if malformed_pictures:
                        logger.error(
                            f"Malformed picture description for {display_name}: "
                            f"{list(malformed_pictures)}"
                        )
                        failed_files.append(
                            {
                                "filename": display_name,
                                "error": (
                                    f"Picture description of "
                                    f"{len(malformed_pictures)} picture(s) does "
                                    f"not start with a 'Language: ...' line: "
                                    + "; ".join(
                                        f"{ref}: {text[:200]!r}"
                                        for ref, text in malformed_pictures.items()
                                    )
                                ),
                            }
                        )
                        continue
                    if self.do_picture_description:
                        _drop_description_language_lines(docling_doc)

                    if docling_doc.origin is None:
                        raise ValueError(
                            f"docling-serve returned a document without origin for {display_name}"
                        )
                    # restore user-facing filename from metadata.
                    docling_doc.origin.filename = display_name

                    docling_documents.append(docling_doc)
                    doc_metadata.append(dict(file_meta))

                    logger.info(
                        f"Converted {display_name}: "
                        f"status={status}, time={result.get('processing_time', 0):.2f}s"
                    )

                except httpx.HTTPStatusError as e:
                    logger.error(f"HTTP error converting {display_name}: {e}")
                    failed_files.append(
                        {"filename": display_name, "error": f"HTTP error: {e}"}
                    )
                except TimeoutError as e:
                    logger.error(f"Timeout converting {display_name}: {e}")
                    failed_files.append(
                        {
                            "filename": display_name,
                            "error": f"Timeout: {e}",
                            "error_code": CONVERSION_TIMEOUT_ERROR_CODE,
                        }
                    )
                except Exception as e:
                    logger.error(f"Error converting {display_name}: {e}")
                    failed_files.append({"filename": display_name, "error": str(e)})

        if failed_files:
            logger.warning(
                f"{len(failed_files)}/{len(paths)} file(s) failed conversion: {[f['filename'] for f in failed_files]}"
            )

        return {
            "docling_documents": docling_documents,
            "doc_metadata": doc_metadata,
            "failed_files": failed_files,
        }
