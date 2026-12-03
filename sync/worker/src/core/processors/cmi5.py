"""cmi5 package processor."""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path

from core.cmi5_parser import MANIFEST_NAME, package_to_markdown

logger = logging.getLogger(__name__)


class Cmi5Processor:
    """Convert a cmi5 package (.zip containing cmi5.xml) to markdown."""

    name = "cmi5"

    MANIFEST_NAME = MANIFEST_NAME

    def can_handle(self, path: Path) -> bool:
        if path.suffix.lower() != ".zip":
            return False
        try:
            if not zipfile.is_zipfile(path):
                return False
            with zipfile.ZipFile(path) as zf:
                return self.MANIFEST_NAME in zf.namelist()
        except (zipfile.BadZipFile, OSError):
            return False

    def process(self, path: Path, temp_dir: Path) -> Path:
        markdown_path = temp_dir / (path.stem + ".md")
        markdown_path.write_text(package_to_markdown(path), encoding="utf-8")
        logger.info("Processed cmi5: %s -> %s", path.name, markdown_path.name)
        return markdown_path
