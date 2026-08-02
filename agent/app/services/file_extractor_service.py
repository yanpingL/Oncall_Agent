"""File-type-aware content extraction service."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger


@dataclass(frozen=True)
class ExtractedDocument:
    """A source element produced by extraction, before RAG chunking."""

    content: str
    source: str
    file_name: str
    extension: str
    element_type: str
    element_index: int
    page_number: int | None = None
    section_title: str | None = None
    extraction_method: str = "native"


class FileExtractorService:
    """Select an extractor based on file type and return normalized text elements."""

    TEXT_EXTENSIONS = {".txt", ".md"}
    DOCX_EXTENSIONS = {".docx"}
    PDF_EXTENSIONS = {".pdf"}
    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
    SUPPORTED_EXTENSIONS = (
        TEXT_EXTENSIONS | DOCX_EXTENSIONS | PDF_EXTENSIONS | IMAGE_EXTENSIONS
    )

    # A page containing only a page number or a few stray characters is treated as scanned.
    PDF_NATIVE_TEXT_MIN_LENGTH = 20
    PDF_RENDER_SCALE = 2

    def __init__(self) -> None:
        self._ocr_engine: Any | None = None

    def extract(self, file_path: str | Path) -> list[ExtractedDocument]:
        """Extract a file into ordered source elements without creating RAG chunks."""
        path = Path(file_path).resolve()

        if not path.exists() or not path.is_file():
            raise ValueError(f"File does not exist: {file_path}")

        extension = path.suffix.lower()
        if extension not in self.SUPPORTED_EXTENSIONS:
            supported = ", ".join(sorted(self.SUPPORTED_EXTENSIONS))
            raise ValueError(
                f"Unsupported file format '{extension or '<none>'}'; supported: {supported}"
            )

        try:
            if extension in self.TEXT_EXTENSIONS:
                return self._extract_text_file(path)
            if extension in self.DOCX_EXTENSIONS:
                return self._extract_docx(path)
            if extension in self.PDF_EXTENSIONS:
                return self._extract_pdf(path)
            return self._extract_image(path)
        except (ValueError, RuntimeError):
            raise
        except Exception as exc:
            raise RuntimeError(f"Failed to extract file '{path.name}': {exc}") from exc

    def _extract_text_file(self, path: Path) -> list[ExtractedDocument]:
        """Extract a TXT or Markdown file as one source element."""
        content = path.read_text(encoding="utf-8")
        logger.info(f"Extracted text file: {path}, content length: {len(content)} characters")

        if not content.strip():
            logger.warning(f"Text file contains no extractable content: {path}")
            return []

        return [
            self._build_element(
                path=path,
                content=content,
                element_type="document",
                element_index=0,
            )
        ]

    def _extract_docx(self, path: Path) -> list[ExtractedDocument]:
        """Extract DOCX headings, paragraphs, and tables in document order."""
        try:
            from docx import Document as DocxDocument
            from docx.table import Table
            from docx.text.paragraph import Paragraph
        except ImportError as exc:
            raise RuntimeError("DOCX extraction requires the 'python-docx' package") from exc

        document = DocxDocument(path)
        extracted: list[ExtractedDocument] = []
        current_section: str | None = None

        for item in document.iter_inner_content():
            content = ""
            element_type = "paragraph"

            if isinstance(item, Paragraph):
                content = item.text.strip()
                style_name = item.style.name if item.style is not None else ""
                if style_name.lower().startswith("heading"):
                    element_type = "heading"
                    if content:
                        current_section = content
            elif isinstance(item, Table):
                content = self._table_to_markdown(item)
                element_type = "table"

            if not content:
                continue

            extracted.append(
                self._build_element(
                    path=path,
                    content=content,
                    element_type=element_type,
                    element_index=len(extracted),
                    section_title=current_section,
                )
            )

        if not extracted:
            logger.warning(f"DOCX file contains no extractable content: {path}")
        else:
            logger.info(f"Extracted DOCX file: {path} -> {len(extracted)} elements")
        return extracted

    def _extract_pdf(self, path: Path) -> list[ExtractedDocument]:
        """Extract PDF pages, using OCR only when native page text is insufficient."""
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("PDF extraction requires the 'pypdf' package") from exc

        reader = PdfReader(path)
        extracted: list[ExtractedDocument] = []
        pdfium_document: Any | None = None

        try:
            for page_index, page in enumerate(reader.pages):
                page_number = page_index + 1
                try:
                    native_text = (page.extract_text() or "").strip()
                    extraction_method = "native"
                    content = native_text

                    if len(native_text) < self.PDF_NATIVE_TEXT_MIN_LENGTH:
                        if pdfium_document is None:
                            pdfium_document = self._open_pdf_renderer(path)
                        content = self._ocr_pdf_page(pdfium_document, page_index)
                        extraction_method = "ocr"

                    if not content.strip():
                        logger.warning(
                            f"PDF page contains no extractable text after OCR: {path}, "
                            f"page={page_number}"
                        )
                        continue

                    extracted.append(
                        self._build_element(
                            path=path,
                            content=content,
                            element_type="page",
                            element_index=page_index,
                            page_number=page_number,
                            extraction_method=extraction_method,
                        )
                    )
                except Exception as exc:
                    logger.warning(
                        f"Skipping PDF page after extraction failure: {path}, "
                        f"page={page_number}, error={exc}"
                    )
        finally:
            if pdfium_document is not None:
                pdfium_document.close()

        if not extracted:
            raise RuntimeError(f"PDF contains no extractable content: {path}")

        logger.info(f"Extracted PDF file: {path} -> {len(extracted)} pages")
        return extracted

    def _extract_image(self, path: Path) -> list[ExtractedDocument]:
        """Extract visible text from an image using local OCR."""
        content = self._run_ocr(path)
        if not content.strip():
            logger.warning(f"Image contains no detectable text: {path}")
            return []

        logger.info(f"Extracted image with OCR: {path}, content length: {len(content)} characters")
        return [
            self._build_element(
                path=path,
                content=content,
                element_type="image",
                element_index=0,
                extraction_method="ocr",
            )
        ]

    def _open_pdf_renderer(self, path: Path) -> Any:
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:
            raise RuntimeError("Scanned PDF extraction requires the 'pypdfium2' package") from exc
        return pdfium.PdfDocument(path)

    def _ocr_pdf_page(self, pdfium_document: Any, page_index: int) -> str:
        page = pdfium_document[page_index]
        try:
            bitmap = page.render(scale=self.PDF_RENDER_SCALE)
            try:
                return self._run_ocr(bitmap.to_numpy())
            finally:
                bitmap.close()
        finally:
            page.close()

    def _run_ocr(self, image: Any) -> str:
        result = self._get_ocr_engine()(image)
        texts = result.txts or ()
        return "\n".join(text.strip() for text in texts if text and text.strip())

    def _get_ocr_engine(self) -> Any:
        if self._ocr_engine is None:
            try:
                from rapidocr import RapidOCR
            except ImportError as exc:
                raise RuntimeError("Image OCR requires the 'rapidocr' package") from exc
            self._ocr_engine = RapidOCR()
            logger.info("Initialized local RapidOCR engine")
        return self._ocr_engine

    def _build_element(
        self,
        *,
        path: Path,
        content: str,
        element_type: str,
        element_index: int,
        page_number: int | None = None,
        section_title: str | None = None,
        extraction_method: str = "native",
    ) -> ExtractedDocument:
        return ExtractedDocument(
            content=content,
            source=path.as_posix(),
            file_name=path.name,
            extension=path.suffix.lower(),
            element_type=element_type,
            element_index=element_index,
            page_number=page_number,
            section_title=section_title,
            extraction_method=extraction_method,
        )

    def _table_to_markdown(self, table: Any) -> str:
        rows = [
            [self._escape_markdown_cell(cell.text.strip()) for cell in row.cells]
            for row in table.rows
        ]
        if not rows:
            return ""

        column_count = max(len(row) for row in rows)
        normalized_rows = [row + [""] * (column_count - len(row)) for row in rows]
        header = normalized_rows[0]
        separator = ["---"] * column_count
        markdown_rows = [header, separator, *normalized_rows[1:]]
        return "\n".join(f"| {' | '.join(row)} |" for row in markdown_rows)

    def _escape_markdown_cell(self, value: str) -> str:
        return value.replace("|", "\\|").replace("\n", "<br>")


# Global singleton
file_extractor_service = FileExtractorService()
