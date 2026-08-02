"""Unit tests for format-aware grouping and splitting."""

from app.services.document_splitter_service import DocumentSplitterService
from app.services.file_extractor_service import ExtractedDocument


def _element(
    content: str,
    element_type: str,
    element_index: int,
    *,
    extension: str,
    page_number: int | None = None,
    section_title: str | None = None,
    extraction_method: str = "native",
) -> ExtractedDocument:
    return ExtractedDocument(
        content=content,
        source=f"/uploads/runbook{extension}",
        file_name=f"runbook{extension}",
        extension=extension,
        element_type=element_type,
        element_index=element_index,
        page_number=page_number,
        section_title=section_title,
        extraction_method=extraction_method,
    )


def test_docx_elements_are_grouped_by_heading() -> None:
    extracted = [
        _element("Restart", "heading", 0, extension=".docx", section_title="Restart"),
        _element("Stop safely.", "paragraph", 1, extension=".docx", section_title="Restart"),
        _element("Verify", "heading", 2, extension=".docx", section_title="Verify"),
        _element("Check health.", "paragraph", 3, extension=".docx", section_title="Verify"),
    ]

    chunks = DocumentSplitterService().split_extracted_documents(extracted)

    assert len(chunks) == 2
    assert "# Restart" in chunks[0].page_content
    assert "Stop safely." in chunks[0].page_content
    assert chunks[0].metadata["_element_start_index"] == 0
    assert chunks[0].metadata["_element_end_index"] == 1
    assert chunks[1].metadata["_section_title"] == "Verify"


def test_pdf_pages_remain_separate_and_keep_provenance() -> None:
    extracted = [
        _element("Page one procedure.", "page", 0, extension=".pdf", page_number=1),
        _element(
            "Page two procedure.",
            "page",
            1,
            extension=".pdf",
            page_number=2,
            extraction_method="ocr",
        ),
    ]

    chunks = DocumentSplitterService().split_extracted_documents(extracted)

    assert len(chunks) == 2
    assert [chunk.metadata["_page_number"] for chunk in chunks] == [1, 2]
    assert chunks[1].metadata["_extraction_method"] == "ocr"


def test_markdown_keeps_existing_heading_splitter() -> None:
    extracted = [
        _element("# Alert\nInvestigate CPU usage.", "document", 0, extension=".md")
    ]

    chunks = DocumentSplitterService().split_extracted_documents(extracted)

    assert chunks
    assert chunks[0].metadata["_extension"] == ".md"
    assert "Investigate CPU usage." in chunks[0].page_content
