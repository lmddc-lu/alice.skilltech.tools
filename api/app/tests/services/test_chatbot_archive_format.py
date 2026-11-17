"""Tests for the chatbot archive naming rules.

Archive paths and imported library names must open on Windows and macOS,
fit 255 UTF-8 bytes with their extension, and never collide within a
folder. Moodle items are named from their cached course manifest name.
"""

import pytest

from app.services.chatbot_archive_format import (
    MAX_NAME_BYTES,
    moodle_display_name,
    sanitize_segment,
    unique_name,
)


def test_invalid_characters_are_replaced() -> None:
    assert sanitize_segment('a<b>c:d"e/f\\g|h?i*j\x01k\x7f.pdf') == (
        "a_b_c_d_e_f_g_h_i_j_k_.pdf"
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [("notes. . ", "notes"), ("report.pdf. ", "report.pdf"), ("...", "_")],
)
def test_trailing_dots_and_spaces_are_removed(name: str, expected: str) -> None:
    assert sanitize_segment(name) == expected


def test_long_multibyte_name_is_cut_keeping_its_extension() -> None:
    name = sanitize_segment("é" * 200 + ".pdf")

    assert len(name.encode("utf-8")) <= MAX_NAME_BYTES
    assert name == "é" * 125 + ".pdf"


def test_free_name_is_kept() -> None:
    assert unique_name("a.pdf", frozenset({"b.pdf"})) == "a.pdf"


def test_collisions_get_numbered_before_the_extension() -> None:
    taken = frozenset({"a.pdf", "A (2).pdf"})

    assert unique_name("a.pdf", taken) == "a (3).pdf"


def test_numbered_long_name_still_fits() -> None:
    long_name = sanitize_segment("é" * 200 + ".pdf")

    renamed = unique_name(long_name, frozenset({long_name}))

    assert renamed.endswith(" (2).pdf")
    assert len(renamed.encode("utf-8")) <= MAX_NAME_BYTES


@pytest.mark.parametrize(
    ("course_name", "manifest_filename", "is_text", "expected"),
    [
        ("Biology", "Biology > Week 1", True, "Week 1.html"),
        ("Biology", "Biology > Glossary > Osmosis", True, "Glossary - Osmosis.html"),
        ("Biology", "Biology > Lab 2 > protocol.pdf", False, "Lab 2 - protocol.pdf"),
        # renamed in Moodle after the last content sync
        ("Biology 2027", "Biology > Week 1", True, "Week 1.html"),
        ("Biology", "Biology > Lab 2 > demo.mp4", False, "Lab 2 - demo.mp4"),
        ("Bio > Advanced", "Bio > Advanced > Week 1", True, "Week 1.html"),
    ],
)
def test_moodle_display_names(
    course_name: str, manifest_filename: str, is_text: bool, expected: str
) -> None:
    assert moodle_display_name(manifest_filename, course_name, is_text) == expected
