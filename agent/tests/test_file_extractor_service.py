"""Unit tests for file-type extraction."""

from pathlib import Path
from types import SimpleNamespace

import pypdf
import pytest
from docx import Document

from app.services.file_extractor_service import FileExtractorService


def test_extract_text_file(tmp_path: Path) -> None:
    path = tmp_path / "notes.md"
    path.write_text("# Recovery\nRestart the service.", encoding="utf-8")

    result = FileExtractorService().extract(path)

    assert len(result) == 1
    assert result[0].content == "# Recovery\nRestart the service."
    assert result[0].element_type == "document"
    assert result[0].extraction_method == "native"


def test_extract_docx_preserves_order_sections_and_tables(tmp_path: Path) -> None:
    path = tmp_path / "runbook.docx"
    document = Document()
    document.add_heading("Restart", level=1)
    document.add_paragraph("Stop the service safely.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Command"
    table.cell(0, 1).text = "Purpose"
    table.cell(1, 0).text = "service stop"
    table.cell(1, 1).text = "Stop service"
    document.save(path)

    result = FileExtractorService().extract(path)

    assert [element.element_type for element in result] == ["heading", "paragraph", "table"]
    assert [element.element_index for element in result] == [0, 1, 2]
    assert result[1].section_title == "Restart"
    assert "| Command | Purpose |" in result[2].content


def test_extract_image_uses_ocr(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "logs.png"
    path.write_bytes(b"mock image")
    service = FileExtractorService()
    monkeypatch.setattr(service, "_run_ocr", lambda _: "ERROR connection timeout")

    result = service.extract(path)

    assert len(result) == 1
    assert result[0].content == "ERROR connection timeout"
    assert result[0].element_type == "image"
    assert result[0].extraction_method == "ocr"


def test_pdf_uses_native_text_and_ocr_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "incident.pdf"
    path.write_bytes(b"mock pdf")
    pages = [
        SimpleNamespace(extract_text=lambda: "Native PDF text describing the recovery procedure."),
        SimpleNamespace(extract_text=lambda: ""),
    ]
    renderer = SimpleNamespace(close=lambda: None)
    service = FileExtractorService()

    monkeypatch.setattr(pypdf, "PdfReader", lambda _: SimpleNamespace(pages=pages))
    monkeypatch.setattr(service, "_open_pdf_renderer", lambda _: renderer)
    monkeypatch.setattr(service, "_ocr_pdf_page", lambda _renderer, page: f"OCR page {page + 1}")

    result = service.extract(path)

    assert [element.page_number for element in result] == [1, 2]
    assert [element.extraction_method for element in result] == ["native", "ocr"]
    assert result[1].content == "OCR page 2"


def test_unsupported_extension_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("a,b", encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported file format"):
        FileExtractorService().extract(path)
