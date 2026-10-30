"""Tests for checking the per-file metadata and upload filenames of an
ingestion submit."""

from __future__ import annotations

import pytest

from pipeline_wrappers.document_ingestion.file_metadata import (
    InvalidFileMetadataError,
    MissingUploadFilenameError,
    parse_file_metadata,
    require_upload_filenames,
)


def test_parses_a_list_of_per_file_objects():
    raw = '[{"file_id": "f-1", "filename": "Course > notes.pdf"}]'
    assert parse_file_metadata(raw) == [
        {"file_id": "f-1", "filename": "Course > notes.pdf"}
    ]


def test_rejects_invalid_json():
    with pytest.raises(InvalidFileMetadataError, match="not valid JSON"):
        parse_file_metadata('[{"file_id": "f-1"')


def test_rejects_json_that_is_not_a_list_of_objects():
    with pytest.raises(InvalidFileMetadataError, match="got dict"):
        parse_file_metadata('{"file_id": "f-1"}')
    with pytest.raises(InvalidFileMetadataError, match="got list"):
        parse_file_metadata('["notes.pdf"]')


def test_upload_filenames_in_upload_order():
    assert require_upload_filenames(["a.pdf", "b.docx"]) == ["a.pdf", "b.docx"]


def test_rejects_uploads_without_a_filename():
    with pytest.raises(MissingUploadFilenameError, match=r"positions \[1, 2\]"):
        require_upload_filenames(["a.pdf", None, ""])
