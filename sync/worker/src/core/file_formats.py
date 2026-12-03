"""File formats the indexing pipeline can read.

Matched by extension, like the library upload check.
SUPPORTED_EXTENSIONS mirrors LIBRARY_SUPPORTED_EXTENSIONS in
api/app/services/file_upload_service.py and is pinned to it by
api/app/tests/repositories/test_jobfilestate_contract.py: the docling-serve
from_formats of the rag-pipeline DoclingServeConverter, its local CSV
conversion, and the H5P, SCORM and cmi5 processors.
"""

from __future__ import annotations

from pathlib import Path

SUPPORTED_EXTENSIONS = frozenset(
    {
        ".pdf",
        # docling docx
        ".docx",
        ".dotx",
        ".docm",
        ".dotm",
        # docling pptx
        ".pptx",
        ".potx",
        ".ppsx",
        ".pptm",
        ".potm",
        ".ppsm",
        # docling xlsx
        ".xlsx",
        ".xlsm",
        ".xltx",
        ".xltm",
        # docling html
        ".html",
        ".htm",
        ".xhtml",
        # docling md
        ".md",
        ".markdown",
        ".txt",
        ".text",
        ".qmd",
        ".rmd",
        # docling asciidoc
        ".adoc",
        ".asciidoc",
        ".asc",
        # docling image
        ".png",
        ".jpg",
        ".jpeg",
        ".tif",
        ".tiff",
        ".bmp",
        ".webp",
        ".gif",
        ".csv",
        ".tex",
        ".h5p",
        ".zip",
    }
)

# readable only through a processor: docling cannot read the package itself,
# so a zip no processor recognises (not a SCORM, cmi5 or H5P package) is
# unsupported
PROCESSOR_ONLY_EXTENSIONS = frozenset({".h5p", ".zip"})


def has_supported_extension(path: Path) -> bool:
    """True when the file's extension is one the pipeline can read."""
    return path.suffix.lower() in SUPPORTED_EXTENSIONS
