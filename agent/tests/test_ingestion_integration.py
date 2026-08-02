"""Integration tests for extraction, splitting, and indexing orchestration."""

from pathlib import Path

from docx import Document
from langchain_core.documents import Document as LangChainDocument

from app.services.document_splitter_service import DocumentSplitterService
from app.services.file_extractor_service import FileExtractorService
from app.services.vector_index_service import VectorIndexService


def test_docx_extraction_to_chunks(tmp_path: Path) -> None:
    path = tmp_path / "runbook.docx"
    document = Document()
    document.add_heading("Database recovery", level=1)
    document.add_paragraph("Restart the primary database after checking replicas.")
    document.add_heading("Verification", level=1)
    document.add_paragraph("Confirm replication lag returns below five seconds.")
    document.save(path)

    extracted = FileExtractorService().extract(path)
    chunks = DocumentSplitterService().split_extracted_documents(extracted)

    assert len(chunks) == 2
    assert all(isinstance(chunk, LangChainDocument) for chunk in chunks)
    assert chunks[0].metadata["_source"] == path.resolve().as_posix()
    assert chunks[0].metadata["_section_title"] == "Database recovery"
    assert "Restart the primary database" in chunks[0].page_content


def test_index_service_passes_chunks_to_vector_store(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "logs.png"
    path.write_bytes(b"mock image")

    from app.services import vector_index_service as index_module

    monkeypatch.setattr(
        index_module.file_extractor_service,
        "_run_ocr",
        lambda _: "ERROR checkout-api database connection timeout",
    )
    deleted_sources: list[str] = []
    stored_documents: list[LangChainDocument] = []
    monkeypatch.setattr(
        index_module.vector_store_manager,
        "delete_by_source",
        lambda source: deleted_sources.append(source) or 0,
    )
    monkeypatch.setattr(
        index_module.vector_store_manager,
        "add_documents",
        lambda documents: stored_documents.extend(documents) or ["chunk-id"],
    )

    VectorIndexService().index_single_file(str(path))

    assert deleted_sources == [path.resolve().as_posix()]
    assert len(stored_documents) == 1
    assert "checkout-api" in stored_documents[0].page_content
    assert stored_documents[0].metadata["_element_type"] == "image"
    assert stored_documents[0].metadata["_extraction_method"] == "ocr"
