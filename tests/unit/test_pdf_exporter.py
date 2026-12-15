"""Searchable PDF exports preserve source pixels and add invisible OCR text."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image

from src.constants import PageType
from src.core.exceptions import ExportError
from src.core.models import (
    BoundingBox,
    OCRBlock,
    OCRDocument,
    OCRLine,
    OCRPage,
    OCRWord,
)
from src.exporters.pdf_exporter import PDFExporter

pytestmark = pytest.mark.unit


@pytest.fixture
def scanned_source(tmp_path: Path) -> Path:
    source = tmp_path / "source.pdf"
    image = Image.fromarray(np.full((100, 200, 3), (235, 240, 245), dtype=np.uint8))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    document = pymupdf.open()
    page = document.new_page(width=200, height=100)
    page.insert_image(page.rect, stream=stream.getvalue())
    document.save(source)
    document.close()
    return source


def _ocr_document(source: Path) -> OCRDocument:
    first_box = BoundingBox(10, 10, 70, 30)
    second_box = BoundingBox(80, 10, 145, 30)
    line = OCRLine(
        words=(OCRWord("Hello", first_box), OCRWord("world", second_box)),
        bbox=BoundingBox(10, 10, 145, 30),
    )
    block = OCRBlock(lines=(line,), bbox=line.bbox)
    page = OCRPage(
        page_number=1,
        width=200,
        height=100,
        blocks=(block,),
        page_type=PageType.SCANNED,
        dpi=72,
    )
    return OCRDocument((page,), source_path=str(source), title="Searchable scan")


def test_exports_searchable_invisible_text_over_unchanged_source_pixels(
    scanned_source: Path, tmp_path: Path
) -> None:
    destination = tmp_path / "searchable.pdf"

    PDFExporter().export(_ocr_document(scanned_source), destination)

    source = pymupdf.open(scanned_source)
    exported = pymupdf.open(destination)
    assert exported.page_count == 1
    assert " ".join(exported[0].get_text().split()) == "Hello world"
    assert exported[0].search_for("Hello")
    assert exported[0].get_pixmap().samples == source[0].get_pixmap().samples
    streams = [exported.xref_stream(xref) for xref in exported[0].get_contents()]
    assert any(b"3 Tr" in content for content in streams)
    source.close()
    exported.close()


def test_scales_ocr_coordinates_to_the_source_page(
    scanned_source: Path, tmp_path: Path
) -> None:
    document = _ocr_document(scanned_source)
    scaled_page = document.pages[0].with_updates(width=400, height=200)
    destination = tmp_path / "scaled.pdf"

    PDFExporter().export(document.with_updates(pages=(scaled_page,)), destination)

    exported = pymupdf.open(destination)
    match = exported[0].search_for("Hello")[0]
    exported.close()
    assert match.x0 == pytest.approx(5, abs=2)
    assert match.y0 == pytest.approx(5, abs=3)


def test_rejects_missing_source_or_page_mismatch(tmp_path: Path) -> None:
    missing = _ocr_document(tmp_path / "missing.pdf")
    with pytest.raises(ExportError, match="nguồn"):
        PDFExporter().export(missing, tmp_path / "missing-output.pdf")

    source = tmp_path / "one-page.pdf"
    pdf = pymupdf.open()
    pdf.new_page()
    pdf.save(source)
    pdf.close()
    invalid_page = missing.pages[0].with_updates(page_number=2)
    mismatched = missing.with_updates(pages=(invalid_page,), source_path=str(source))
    with pytest.raises(ExportError, match="trang"):
        PDFExporter().export(mismatched, tmp_path / "mismatch.pdf")


def _source_with_native_text(tmp_path: Path) -> Path:
    """A page whose "Hello" is real text and whose right half is a bare scan."""
    source = tmp_path / "hybrid.pdf"
    document = pymupdf.open()
    page = document.new_page(width=200, height=100)
    page.insert_text((10, 26), "Hello", fontsize=14)
    document.save(source)
    document.close()
    return source


def test_text_the_source_already_carries_is_not_duplicated(tmp_path: Path) -> None:
    """A second, invisible copy would double every search hit and every paste."""
    source = _source_with_native_text(tmp_path)
    destination = tmp_path / "no-duplicates.pdf"

    PDFExporter().export(_ocr_document(source), destination)

    exported = pymupdf.open(destination)
    words = [entry[4] for entry in exported[0].get_text("words")]
    exported.close()
    assert words.count("Hello") == 1
    assert words.count("world") == 1


@pytest.mark.parametrize("level", ["fast", "balanced", "max"])
def test_pdf_exporter_supports_compression_levels(
    scanned_source: Path, tmp_path: Path, level: str
) -> None:
    destination = tmp_path / f"compressed-{level}.pdf"
    exporter = PDFExporter(compression_level=level)

    exporter.export(_ocr_document(scanned_source), destination)

    with pymupdf.open(destination) as exported:
        assert exported.page_count == 1
        assert exported[0].search_for("Hello")


def test_pdf_exporter_rejects_unknown_compression_level() -> None:
    with pytest.raises(ValueError, match="nén"):
        PDFExporter(compression_level="ultra")


def test_only_the_glyphs_in_use_are_embedded(
    scanned_source: Path, tmp_path: Path
) -> None:
    """A whole Unicode font made every one-page export about 15 MB."""
    pytest.importorskip("fontTools")
    destination = tmp_path / "small.pdf"

    PDFExporter(compression_level="balanced").export(
        _ocr_document(scanned_source), destination
    )

    assert destination.stat().st_size < 300_000
    with pymupdf.open(destination) as exported:
        assert exported[0].search_for("world")


def test_a_page_that_is_already_searchable_embeds_no_font(tmp_path: Path) -> None:
    """An unused font cannot be subset, so it added ~0.5 MB to every page."""
    source = tmp_path / "digital.pdf"
    document = pymupdf.open()
    page = document.new_page(width=200, height=100)
    page.insert_text((10, 26), "Hello", fontsize=14)
    page.insert_text((80, 26), "world", fontsize=14)
    document.save(source)
    document.close()
    destination = tmp_path / "digital-out.pdf"

    PDFExporter().export(_ocr_document(source), destination)

    with pymupdf.open(destination) as exported:
        fonts = {entry[4] for entry in exported[0].get_fonts()}
    assert "ocrfont" not in fonts


def test_hidden_text_keeps_plain_spaces_and_hyphens(
    scanned_source: Path, tmp_path: Path
) -> None:
    """Arial shares one glyph between " " and a no-break space, and between
    "-" and a soft hyphen; readers then searched and copied the wrong one."""
    pytest.importorskip("fontTools")
    box = BoundingBox(10, 10, 190, 40)
    line = OCRLine(words=(OCRWord("Tự do - Hạnh phúc", box),), bbox=box)
    page = OCRPage(
        page_number=1,
        width=200,
        height=100,
        blocks=(OCRBlock(lines=(line,), bbox=box),),
        page_type=PageType.SCANNED,
        dpi=72,
    )
    destination = tmp_path / "motto.pdf"

    PDFExporter().export(
        OCRDocument((page,), source_path=str(scanned_source)), destination
    )

    with pymupdf.open(destination) as exported:
        assert exported[0].get_text().strip() == "Tự do - Hạnh phúc"
        assert exported[0].search_for("do - Hạnh")


def test_invisible_text_font_size_matches_word_height_not_eleven_times_smaller(
    scanned_source: Path, tmp_path: Path
) -> None:
    box = BoundingBox(10, 10, 130, 34)
    line = OCRLine(words=(OCRWord("Hello", box),), bbox=box)
    page = OCRPage(
        page_number=1,
        width=200,
        height=100,
        blocks=(OCRBlock(lines=(line,), bbox=box),),
        page_type=PageType.SCANNED,
        dpi=72,
    )
    destination = tmp_path / "sized.pdf"

    PDFExporter().export(
        OCRDocument((page,), source_path=str(scanned_source)), destination
    )

    with pymupdf.open(destination) as exported:
        spans = [
            span
            for block in exported[0].get_text("dict")["blocks"]
            for line_item in block.get("lines", [])
            for span in line_item.get("spans", [])
        ]
    assert spans
    assert spans[0]["size"] >= 10.0
