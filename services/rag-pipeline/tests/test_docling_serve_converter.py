"""Unit tests for DoclingServeConverter.

A .txt file is submitted to docling-serve under a .md name: for .txt docling
probes the content first and reads prose with a few commas or tabs as CSV,
which its CSV backend then fails to parse.

Contract under test:

* path_metadata lookup works by full path or basename
* a .txt file reaches docling-serve under a .md name, with its own bytes
* DoclingDocument.origin.filename reflects the user-facing filename, never
  the name submitted to docling-serve
* doc_metadata is a parallel list aligned with docling_documents
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def converter_cls():
    from DoclingServeConverter import DoclingServeConverter

    return DoclingServeConverter


@pytest.fixture
def make_converter(converter_cls):
    def _make():
        return converter_cls(url="http://fake", timeout=1.0)

    return _make


def _stub_conversion_chain(converter, *, origin_filename_seen_by_docling: str):
    """Replace the docling-serve round-trip with in-process fakes.

    Returned dict records the display name submitted/polled with so tests
    can assert log/display path stayed consistent.
    """
    seen: dict[str, list[str]] = {"submitted": [], "polled": []}

    def fake_submit(_client, file_path: Path, describe_pictures: bool) -> str:
        seen["submitted"].append(file_path.name)
        return "task-123"

    def fake_poll(_client, _task_id, file_name, _on_status):
        seen["polled"].append(file_name)
        return {"status": "success", "processing_time": 0.01}

    def fake_extract(_result):
        # docling-serve returns origin.filename = whatever was submitted
        # (a .md name for .txt files)
        return SimpleNamespace(
            origin=SimpleNamespace(filename=origin_filename_seen_by_docling),
        )

    converter._submit_file_async = fake_submit
    converter._poll_for_result = fake_poll
    converter._extract_docling_document = fake_extract
    return seen


class TestTextFileSubmission:
    def test_txt_is_submitted_under_md_name(
        self, make_converter, tmp_path, monkeypatch
    ):
        """Regression: under its .txt name docling read a free-text entry as CSV."""
        source = tmp_path / "notes.txt"
        source.write_bytes(b"Budget:\titems, costs\nTotal | 3, 4\n")
        submitted: list[tuple[str, bytes]] = []

        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"task_id": "t-1"}

        class FakeClient:
            def __init__(self, timeout):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def post(self, _endpoint, data, files, headers):
                name, stream, _mime = files["files"]
                submitted.append((name, stream.read()))
                return FakeResponse()

        monkeypatch.setattr("httpx.Client", FakeClient)
        converter = make_converter()
        converter._poll_for_result = lambda *_a: {"status": "success"}
        converter._extract_docling_document = lambda _r: SimpleNamespace(
            origin=SimpleNamespace(filename="notes.md")
        )

        result = converter.run(paths=[str(source)])

        assert result["failed_files"] == []
        assert submitted == [("notes.md", source.read_bytes())]

    def test_submitted_md_name_is_replaced_by_user_filename(
        self, make_converter, tmp_path
    ):
        """Chunks must be labelled notes.txt, not the notes.md name docling saw."""
        source = tmp_path / "notes.txt"
        source.write_text("hello world", encoding="utf-8")

        converter = make_converter()
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="notes.md")

        result = converter.run(
            paths=[str(source)],
            path_metadata={
                str(source): {
                    "file_id": "uuid-1",
                    "filename": "notes.txt",
                    "mime_type": "text/plain",
                }
            },
        )

        assert result["failed_files"] == []
        assert len(result["docling_documents"]) == 1
        docling_doc = result["docling_documents"][0]
        assert docling_doc.origin.filename == "notes.txt"


class TestDocMetadataOutput:
    def test_doc_metadata_is_parallel_to_docling_documents(
        self, make_converter, tmp_path
    ):
        path_a = tmp_path / "a.pdf"
        path_a.write_bytes(b"%PDF-1.4\n%fake")
        path_b = tmp_path / "b.pdf"
        path_b.write_bytes(b"%PDF-1.4\n%fake")

        converter = make_converter()
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="ignored")

        path_metadata = {
            str(path_a): {"file_id": "uuid-a", "filename": "a.pdf"},
            str(path_b): {"file_id": "uuid-b", "filename": "b.pdf"},
        }

        result = converter.run(
            paths=[str(path_a), str(path_b)], path_metadata=path_metadata
        )

        assert len(result["docling_documents"]) == 2
        assert len(result["doc_metadata"]) == 2
        # input order preserved
        assert result["doc_metadata"][0]["file_id"] == "uuid-a"
        assert result["doc_metadata"][1]["file_id"] == "uuid-b"
        # origin.filename overridden to user-facing name
        assert result["docling_documents"][0].origin.filename == "a.pdf"
        assert result["docling_documents"][1].origin.filename == "b.pdf"

    def test_path_metadata_lookup_falls_back_to_basename(
        self, make_converter, tmp_path
    ):
        """path_metadata may be keyed by basename instead of full path."""
        path_a = tmp_path / "report.pdf"
        path_a.write_bytes(b"%PDF-1.4\n")

        converter = make_converter()
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="ignored")

        # keyed by basename
        path_metadata = {"report.pdf": {"file_id": "uuid-r", "filename": "report.pdf"}}

        result = converter.run(paths=[str(path_a)], path_metadata=path_metadata)

        assert result["doc_metadata"] == [
            {"file_id": "uuid-r", "filename": "report.pdf"}
        ]

    def test_run_without_path_metadata_still_works(self, make_converter, tmp_path):
        """Back-compat path: no metadata supplied."""
        path_a = tmp_path / "legacy.pdf"
        path_a.write_bytes(b"%PDF-1.4\n")

        converter = make_converter()
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="legacy.pdf")

        result = converter.run(paths=[str(path_a)])

        assert len(result["docling_documents"]) == 1
        assert result["doc_metadata"] == [{}]
        # no caller override, docling's filename is used
        assert result["docling_documents"][0].origin.filename == "legacy.pdf"


class TestPartialConversion:
    """docling returns partial_success when document_timeout cuts it short;
    the truncated document must not be indexed as if it were complete."""

    def _run_with_result(self, make_converter, tmp_path, result: dict) -> dict:
        source = tmp_path / "outlook.pdf"
        source.write_bytes(b"%PDF-1.4\n")
        converter = make_converter()
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="x.pdf")
        converter._poll_for_result = lambda *_a: result
        return converter.run(
            paths=[str(source)],
            path_metadata={str(source): {"file_id": "u", "filename": "outlook.pdf"}},
        )

    def test_page_limit_timeout_fails_file_as_conversion_timeout(
        self, make_converter, tmp_path
    ):
        from DoclingServeConverter import CONVERSION_TIMEOUT_ERROR_CODE

        result = self._run_with_result(
            make_converter,
            tmp_path,
            {
                "status": "partial_success",
                "errors": [
                    {
                        "component_type": "pipeline",
                        "module_name": "StandardPdfPipeline",
                        "error_message": "Pipeline stage timeout: processed 10/267 pages successfully, 257 pages failed or incomplete.",
                        "category": "timeout",
                    }
                ],
            },
        )

        assert result["docling_documents"] == []
        assert len(result["failed_files"]) == 1
        failed = result["failed_files"][0]
        assert failed["filename"] == "outlook.pdf"
        assert failed["error_code"] == CONVERSION_TIMEOUT_ERROR_CODE
        assert "processed 10/267 pages" in failed["error"]

    def test_page_parse_failure_still_indexes_the_document(
        self, make_converter, tmp_path
    ):
        result = self._run_with_result(
            make_converter,
            tmp_path,
            {
                "status": "partial_success",
                "errors": [
                    {
                        "component_type": "document_backend",
                        "module_name": "DoclingParseDocumentBackend",
                        "error_message": "Page failed to parse.",
                        "category": "backend_failure",
                        "page_no": 42,
                    }
                ],
            },
        )

        assert result["failed_files"] == []
        assert len(result["docling_documents"]) == 1


class TestFormulaEnrichmentOption:
    """do_formula_enrichment must reach docling-serve or formulas stay undecoded."""

    def test_flag_is_included_in_async_submission_payload(
        self, converter_cls, tmp_path
    ):
        source = tmp_path / "paper.pdf"
        source.write_bytes(b"%PDF-1.4\n")

        converter = converter_cls(
            url="http://fake", timeout=1.0, do_formula_enrichment=True
        )

        captured: dict[str, dict] = {}

        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"task_id": "t-1"}

        class FakeClient:
            def post(self, _endpoint, data, files, headers):
                captured["data"] = data
                return FakeResponse()

        task_id = converter._submit_file_async(
            FakeClient(), source, describe_pictures=False
        )

        assert task_id == "t-1"
        assert captured["data"]["do_formula_enrichment"] == "true"


_PICTURE_DESCRIPTION_API = {
    "url": "http://llm/v1/chat/completions",
    "headers": {"Authorization": "Bearer k"},
    "params": {"model": "gemma", "max_tokens": 300},
    "timeout": 60.0,
    "concurrency": 4,
    "prompt": "Describe.",
}


def _picture(ref: str, description_text: str | None) -> SimpleNamespace:
    description = (
        None if description_text is None else SimpleNamespace(text=description_text)
    )
    return SimpleNamespace(self_ref=ref, meta=SimpleNamespace(description=description))


class TestPictureDescription:
    """docling-serve reports success even when every description request
    failed; the converter must not index such a document as described."""

    def _run_with_pictures(self, converter_cls, tmp_path, pictures) -> dict:
        source = tmp_path / "report.pdf"
        source.write_bytes(b"%PDF-1.4\n")
        converter = converter_cls(
            url="http://fake",
            timeout=1.0,
            do_picture_description=True,
            picture_description_api=_PICTURE_DESCRIPTION_API,
        )
        _stub_conversion_chain(converter, origin_filename_seen_by_docling="x.pdf")
        converter._extract_docling_document = lambda _r: SimpleNamespace(
            origin=SimpleNamespace(filename="x.pdf"), pictures=pictures
        )
        return converter.run(paths=[str(source)])

    def test_failed_description_fails_the_file(self, converter_cls, tmp_path):
        result = self._run_with_pictures(
            converter_cls,
            tmp_path,
            [
                _picture("#/pictures/0", "Language: none\nA bar chart."),
                _picture("#/pictures/1", ""),
            ],
        )

        assert result["docling_documents"] == []
        assert len(result["failed_files"]) == 1
        assert "#/pictures/1" in result["failed_files"][0]["error"]
        assert "#/pictures/0" not in result["failed_files"][0]["error"]

    def test_skipped_small_picture_still_indexes_the_document(
        self, converter_cls, tmp_path
    ):
        result = self._run_with_pictures(
            converter_cls,
            tmp_path,
            [
                _picture("#/pictures/0", "Language: none\nA bar chart."),
                _picture("#/pictures/1", None),
            ],
        )

        assert result["failed_files"] == []
        assert len(result["docling_documents"]) == 1

    def test_language_line_is_not_indexed(self, converter_cls, tmp_path):
        result = self._run_with_pictures(
            converter_cls,
            tmp_path,
            [_picture("#/pictures/0", "Language: French\n\nUn graphique à barres.")],
        )

        assert result["failed_files"] == []
        [document] = result["docling_documents"]
        assert document.pictures[0].meta.description.text == "Un graphique à barres."

    def test_description_without_language_line_fails_the_file(
        self, converter_cls, tmp_path
    ):
        result = self._run_with_pictures(
            converter_cls,
            tmp_path,
            [_picture("#/pictures/0", "The language of the text is English. A table.")],
        )

        assert result["docling_documents"] == []
        assert len(result["failed_files"]) == 1
        assert "#/pictures/0" in result["failed_files"][0]["error"]
        assert (
            "The language of the text is English" in result["failed_files"][0]["error"]
        )

    def test_api_options_reach_async_submission_as_json(self, converter_cls, tmp_path):
        import json

        source = tmp_path / "report.pdf"
        source.write_bytes(b"%PDF-1.4\n")
        converter = converter_cls(
            url="http://fake",
            timeout=1.0,
            do_picture_description=True,
            picture_description_api=_PICTURE_DESCRIPTION_API,
        )
        captured: dict[str, dict] = {}

        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"task_id": "t-1"}

        class FakeClient:
            def post(self, _endpoint, data, files, headers):
                captured["data"] = data
                return FakeResponse()

        converter._submit_file_async(FakeClient(), source, describe_pictures=True)

        assert captured["data"]["do_picture_description"] == "true"
        assert (
            json.loads(captured["data"]["picture_description_api"])
            == _PICTURE_DESCRIPTION_API
        )

    def test_enabling_without_api_options_is_rejected(self, converter_cls):
        with pytest.raises(ValueError, match="picture_description_api"):
            converter_cls(url="http://fake", timeout=1.0, do_picture_description=True)


class TestPollTimeout:
    """docling-serve cannot cancel a task, so a file given up on while still
    queued is converted later for nobody. max_wait_time bounds the queue wait
    and the conversion separately."""

    def _poll(self, converter_cls, monkeypatch, statuses: list[str]):
        """Poll a fake task that reports one status per poll, with a clock
        that advances 100s per poll and max_wait_time=250s."""
        import DoclingServeConverter as module

        clock = {"now": 0.0}
        monkeypatch.setattr(module.time, "time", lambda: clock["now"])
        monkeypatch.setattr(
            module.time,
            "sleep",
            lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
        )
        polls = iter(statuses)

        class FakeResponse:
            def __init__(self, body: dict):
                self.body = body
                self.status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return self.body

        class FakeClient:
            def get(self, endpoint, headers):
                if "/v1/result/" in endpoint:
                    return FakeResponse({"status": "success"})
                return FakeResponse({"task_status": next(polls), "task_position": 1})

        converter = converter_cls(
            url="http://fake", timeout=1.0, poll_interval=100.0, max_wait_time=250.0
        )
        reported: list[str] = []
        return converter._poll_for_result(
            FakeClient(), "t-1", "big.pdf", reported.append
        ), reported

    def test_queue_wait_does_not_count_against_conversion(
        self, converter_cls, monkeypatch
    ):
        result, reported = self._poll(
            converter_cls,
            monkeypatch,
            ["pending", "pending", "started", "started", "success"],
        )

        assert result == {"status": "success"}
        assert reported == ["pending", "started", "success"]

    def test_conversion_over_the_limit_times_out(self, converter_cls, monkeypatch):
        with pytest.raises(TimeoutError, match="Conversion timed out after 250.0s"):
            self._poll(
                converter_cls,
                monkeypatch,
                ["pending", "started", "started", "started", "started"],
            )

    def test_queue_wait_over_the_limit_times_out(self, converter_cls, monkeypatch):
        with pytest.raises(TimeoutError, match="docling-serve queue"):
            self._poll(
                converter_cls,
                monkeypatch,
                ["pending", "pending", "pending", "pending", "pending"],
            )


class TestWholeImageDescription:
    """A standalone image is described whole, like a picture in a PDF:
    docling's layout model often finds no picture item in it (a text card,
    a small image), so docling's own description pass would skip it."""

    def _run(self, converter_cls, monkeypatch, tmp_path, llm_responses, files):
        import DoclingServeConverter as module
        import httpx
        from PIL import Image

        paths = []
        for name in files:
            path = tmp_path / name
            if path.suffix == ".png":
                Image.new("RGB", (40, 20), "green").save(path)
            else:
                path.write_bytes(b"%PDF-1.4\n")
            paths.append(str(path))

        llm_requests: list[dict] = []
        replies = iter(llm_responses)

        def llm(request: httpx.Request) -> httpx.Response:
            import json

            llm_requests.append(json.loads(request.content))
            return next(replies)

        real_client = httpx.Client
        monkeypatch.setattr(
            module.httpx,
            "Client",
            lambda timeout: real_client(
                transport=httpx.MockTransport(llm), timeout=timeout
            ),
        )
        converter = converter_cls(
            url="http://fake",
            timeout=1.0,
            do_picture_description=True,
            picture_description_api=_PICTURE_DESCRIPTION_API,
        )
        submitted: dict[str, bool] = {}

        def fake_submit(_client, file_path: Path, describe_pictures: bool) -> str:
            submitted[file_path.name] = describe_pictures
            return "task"

        converter._submit_file_async = fake_submit
        converter._poll_for_result = lambda *_a: {"status": "success"}
        # docling read one heading from the card and found no picture item
        converter._extract_docling_document = lambda _r: _CardDocument()
        result = converter.run(paths=paths)
        return result, submitted, llm_requests

    def test_image_file_is_described_whole_and_indexed(
        self, converter_cls, monkeypatch, tmp_path
    ):
        result, submitted, llm_requests = self._run(
            converter_cls,
            monkeypatch,
            tmp_path,
            [_llm_reply("Language: English\nA green card titled European Green Deal.")],
            ["Timeline_EGD.png", "report.pdf"],
        )

        assert result["failed_files"] == []
        # docling still describes the pictures inside a PDF itself
        assert submitted == {"Timeline_EGD.png": False, "report.pdf": True}
        [request] = llm_requests
        image_part, text_part = request["messages"][0]["content"]
        assert image_part["image_url"]["url"].startswith("data:image/png;base64,")
        assert text_part == {"type": "text", "text": "Describe."}
        assert request["model"] == "gemma"
        image_doc = result["docling_documents"][0]
        assert [p.meta.description.text for p in image_doc.pictures] == [
            "A green card titled European Green Deal."
        ]

    def test_server_errors_are_retried(self, converter_cls, monkeypatch, tmp_path):
        import httpx

        result, _, llm_requests = self._run(
            converter_cls,
            monkeypatch,
            tmp_path,
            [
                httpx.Response(503, text="busy"),
                _llm_reply("Language: none\nA green rectangle."),
            ],
            ["photo.png"],
        )

        assert result["failed_files"] == []
        assert len(llm_requests) == 2

    def test_description_failure_fails_the_file(
        self, converter_cls, monkeypatch, tmp_path
    ):
        import httpx

        result, _, llm_requests = self._run(
            converter_cls,
            monkeypatch,
            tmp_path,
            [httpx.Response(500, text="model crashed")] * 3,
            ["photo.png"],
        )

        assert result["docling_documents"] == []
        [failed] = result["failed_files"]
        assert "after 3 attempts" in failed["error"]
        assert "model crashed" in failed["error"]
        assert len(llm_requests) == 3


def _llm_reply(content: str):
    import httpx

    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


class _CardDocument:
    """A converted text card: docling read its heading and found no picture
    item. add_picture mirrors DoclingDocument.add_picture."""

    def __init__(self) -> None:
        self.origin = SimpleNamespace(filename="card.png")
        self.pictures: list[SimpleNamespace] = []

    def add_picture(self) -> SimpleNamespace:
        picture = SimpleNamespace(
            self_ref=f"#/pictures/{len(self.pictures)}", meta=None
        )
        self.pictures.append(picture)
        return picture
