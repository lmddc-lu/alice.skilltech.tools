"""cmi5 package text extraction.

A cmi5 package is a zip with cmi5.xml at its root. That file describes the
course and its assignable units (AUs, possibly nested in blocks), each with a
launch URL. The spec says nothing about how AU content is laid out, so text
comes from one of two places:

- Articulate Rise exports: the Rise course payload. Their single AU launches
  the Rustici driver shell, which holds no course text.
- Anything else: each AU launch page. Pages that render client-side keep their
  content in ``<script type="text/template">`` blocks (as the official cmi5
  sample courses do), so those blocks are rendered as pages and the player
  markup around them is skipped.
"""

from __future__ import annotations

import logging
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup, Tag

from core.scorm_parser import RiseArticulateParser, _resolve_within, _safe_extract

logger = logging.getLogger(__name__)

# cmi5 mandates the course structure file at the package root.
MANIFEST_NAME = "cmi5.xml"

_NS_URI = "https://w3id.org/xapi/profiles/cmi5/v1/CourseStructure.xsd"
_NS = {"cmi5": _NS_URI}

# removed before text extraction: code, styling and player controls
_DROPPED_TAGS = ["script", "style", "noscript", "template", "button"]
_HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
# each of these starts its own markdown paragraph
_BLOCK_TAGS = [
    *_HEADING_TAGS,
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "form",
    "header",
    "label",
    "li",
    "main",
    "nav",
    "ol",
    "option",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
]
# paragraph boundary marker, a character that never occurs in page text
_BLOCK_BREAK = "\x00"


class Cmi5ParsingError(Exception):
    """The cmi5 package is malformed or holds no extractable text."""


@dataclass
class Cmi5Au:
    id: str
    title: str
    url: str


@dataclass
class Cmi5Course:
    id: str
    title: str
    description: str
    aus: list[Cmi5Au]


@dataclass
class Cmi5Section:
    """Markdown extracted for one part of the course."""

    title: str
    markdown: str


def package_to_markdown(package_path: Path) -> str:
    """Convert a cmi5 package zip to a markdown document."""
    with zipfile.ZipFile(package_path) as zf:
        if MANIFEST_NAME not in zf.namelist():
            raise Cmi5ParsingError(f"{MANIFEST_NAME} not found at the package root")
        course = parse_course_structure(zf.read(MANIFEST_NAME))
        files = [name for name in zf.namelist() if not name.endswith("/")]
        with tempfile.TemporaryDirectory(prefix="cmi5_") as extracted:
            root = Path(extracted)
            _safe_extract(zf, root)
            sections = _extract_sections(course, files, root)
    return _render_markdown(course, sections)


def parse_course_structure(xml_bytes: bytes) -> Cmi5Course:
    """Parse cmi5.xml into the course and its AUs in document order."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise Cmi5ParsingError(f"{MANIFEST_NAME} is not valid XML: {e}") from e

    if root.tag != f"{{{_NS_URI}}}courseStructure":
        raise Cmi5ParsingError(
            f"{MANIFEST_NAME} root element is {root.tag!r}, expected "
            f"courseStructure in namespace {_NS_URI}"
        )

    course = root.find("cmi5:course", _NS)
    if course is None:
        raise Cmi5ParsingError(f"{MANIFEST_NAME} has no <course> element")

    aus = [_parse_au(au) for au in root.iter(f"{{{_NS_URI}}}au")]
    if not aus:
        raise Cmi5ParsingError(f"{MANIFEST_NAME} has no <au> element")

    return Cmi5Course(
        id=_required_attribute(course, "id"),
        title=_required_langstring(course, "title"),
        description=_langstring(course, "description"),
        aus=aus,
    )


def _parse_au(au: ET.Element) -> Cmi5Au:
    au_id = _required_attribute(au, "id")
    url = (au.findtext("cmi5:url", default="", namespaces=_NS)).strip()
    if not url:
        raise Cmi5ParsingError(f"AU {au_id!r} has no <url>")
    return Cmi5Au(id=au_id, title=_required_langstring(au, "title"), url=url)


def _required_attribute(element: ET.Element, name: str) -> str:
    value = element.get(name)
    if not value:
        raise Cmi5ParsingError(
            f"<{element.tag.removeprefix(f'{{{_NS_URI}}}')}> has no {name!r} attribute"
        )
    return value


def _langstring(parent: ET.Element, tag: str) -> str:
    """First non-empty langstring of a title or description, whitespace collapsed."""
    for langstring in parent.findall(f"cmi5:{tag}/cmi5:langstring", _NS):
        text = " ".join((langstring.text or "").split())
        if text:
            return text
    return ""


def _required_langstring(parent: ET.Element, tag: str) -> str:
    text = _langstring(parent, tag)
    if not text:
        raise Cmi5ParsingError(
            f"<{parent.tag.removeprefix(f'{{{_NS_URI}}}')} id={parent.get('id')!r}> "
            f"has no non-empty <{tag}> langstring"
        )
    return text


def _extract_sections(
    course: Cmi5Course, files: list[str], root: Path
) -> list[Cmi5Section]:
    """Extract the course text, from the Rise payload or the AU launch pages."""
    rise_parser = RiseArticulateParser(root)
    if rise_parser.is_rise_package(files):
        rise_course = rise_parser.extract_rise_content(files)
        if rise_course is None:
            raise Cmi5ParsingError(
                "Rise player files found but no decodable Rise course payload"
            )
        return [
            Cmi5Section(
                title="Rise Articulate Course",
                markdown=rise_parser.extract_text_content(rise_course),
            )
        ]

    sections: list[Cmi5Section] = []
    for au in course.aus:
        page = _au_launch_page(au, root)
        if page is None:
            logger.warning(
                "cmi5 AU %s launches %s outside the package, skipped", au.id, au.url
            )
            continue
        html = page.read_text(encoding="utf-8", errors="ignore")
        sections.append(Cmi5Section(title=au.title, markdown=_render_page(html)))

    if not any(section.markdown for section in sections):
        raise Cmi5ParsingError(
            f"No text found in the launch pages of {len(course.aus)} AU(s): "
            f"{[au.url for au in course.aus]}"
        )
    return sections


def _au_launch_page(au: Cmi5Au, root: Path) -> Path | None:
    """Local file an AU launches, or None when its URL points outside the package."""
    parts = urlsplit(au.url)
    if parts.scheme or parts.netloc:
        return None
    page = _resolve_within(root, unquote(parts.path))
    if page is None or not page.is_file():
        raise Cmi5ParsingError(
            f"AU {au.id!r} launch file {au.url!r} is not in the package"
        )
    return page


def _render_page(html: str) -> str:
    """Markdown for an AU launch page: its text templates if any, else its body."""
    soup = BeautifulSoup(html, "html.parser")
    templates = soup.find_all("script", attrs={"type": "text/template"})
    if not templates:
        return _fragment_to_markdown(soup.body or soup)

    pages: list[str] = []
    for template in templates:
        text = _fragment_to_markdown(
            BeautifulSoup(template.string or "", "html.parser")
        )
        if not text:
            continue
        title = " ".join(str(template.get("data-title") or "").split())
        pages.append(f"#### {title}\n\n{text}" if title else text)
    return "\n\n".join(pages)


def _html_to_markdown(html: str) -> str:
    return _fragment_to_markdown(BeautifulSoup(html, "html.parser"))


def _fragment_to_markdown(fragment: Tag) -> str:
    """One paragraph per block element, with headings and list items marked.

    Mutates the parsed fragment, so callers pass a tree parsed for this call.
    """
    for tag in fragment.find_all(_DROPPED_TAGS):
        tag.decompose()
    # page titles are level 4, so headings inside a page sit one level below
    for heading in fragment.find_all(_HEADING_TAGS):
        heading.insert(0, "##### ")
    for item in fragment.find_all("li"):
        item.insert(0, "- ")
    # source newlines are only formatting, so block boundaries get their own
    # marker and every other whitespace run collapses to one space
    for block in fragment.find_all(_BLOCK_TAGS):
        block.insert_before(_BLOCK_BREAK)
        block.insert_after(_BLOCK_BREAK)
    paragraphs = (
        " ".join(text.split()) for text in fragment.get_text().split(_BLOCK_BREAK)
    )
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def _render_markdown(course: Cmi5Course, sections: list[Cmi5Section]) -> str:
    parts: list[str] = [
        f"# {course.title}\n\n",
        "**Format:** cmi5\n",
        f"**Course ID:** {course.id}\n\n",
    ]
    description = _html_to_markdown(course.description)
    if description:
        parts.append(f"## Description\n\n{description}\n\n")
    parts.append("## Content\n\n")
    for section in sections:
        if section.markdown:
            parts.append(f"### {section.title}\n\n{section.markdown}\n\n")
    return "".join(parts)
