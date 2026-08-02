
"""Document splitting service module based on LangChain document splitting"""

from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from loguru import logger

from app.config import config
from app.services.file_extractor_service import ExtractedDocument


class DocumentSplitterService:
    """Document splitting service using LangChain splitters"""

    def __init__(self):
        """Initialize document splitting service"""
        self.chunk_size = config.chunk_max_size
        self.chunk_overlap = config.chunk_overlap

        # Markdown header splitter, using only level 1 and 2 headings to reduce chunk count
        self.markdown_splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=[
                ("#", "h1"),
                ("##", "h2"),
                # Do not split by level 3 headings to avoid excessive fragmentation
            ],
            strip_headers=False,  # Keep headers in content
        )

        # Recursive character splitter for secondary splitting with a larger chunk_size
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size * 2,  # Double chunk_size to reduce chunk count
            chunk_overlap=self.chunk_overlap, # Number of characters repeated between neighboring chunks to avoid losing context at boundary
            length_function=len, # Function used to measure chunk length --> count Python character
            is_separator_regex=False, # Seperator treated as plain strings, not regex patterns
        )

        logger.info(
            f"Document splitting service initialized, chunk_size={self.chunk_size}, "
            f"secondary_chunk_size={self.chunk_size * 2}, "
            f"overlap={self.chunk_overlap}"
        )

    def split_markdown(self, content: str, file_path: str = "") -> list[Document]:
        """
        Split Markdown documents using two-stage splitting and small-chunk merging

        Args:
            content: Markdown content
            file_path: File path used for metadata

        Returns:
            List[Document]: Document chunk list
        """
        if not content or not content.strip():
            logger.warning(f"Markdown document content is empty: {file_path}")
            return []

        try:
            # Stage 1: split by headings
            md_docs = self.markdown_splitter.split_text(content)

            # Stage 2: split further by size
            docs_after_split = self.text_splitter.split_documents(md_docs)

            # Stage 3: merge chunks smaller than 300 characters
            final_docs = self._merge_small_chunks(docs_after_split, min_size=300)

            # Add file path metadata
            for doc in final_docs:
                doc.metadata["_source"] = file_path
                doc.metadata["_extension"] = ".md"
                # Convert the file_path into Path object and get the name attribute [name]
                doc.metadata["_file_name"] = Path(file_path).name

            logger.info(f"Markdown splitting completed: {file_path} -> {len(final_docs)} chunks")
            return final_docs

        except Exception as e:
            logger.error(f"Markdown splitting failed: {file_path}, error: {e}")
            raise

    def split_text(self, content: str, file_path: str = "") -> list[Document]:
        """
        Split plain text documents

        Args:
            content: Text content
            file_path: File path used for metadata

        Returns:
            List[Document]: Document chunk list
        """
        if not content or not content.strip():
            logger.warning(f"Text document content is empty: {file_path}")
            return []

        try:
            # Use recursive character splitter directly
            docs = self.text_splitter.create_documents(
                texts=[content],
                metadatas=[
                    {
                        "_source": file_path,
                        "_extension": Path(file_path).suffix,
                        "_file_name": Path(file_path).name,
                    }
                ],
            )

            logger.info(f"Text splitting completed: {file_path} -> {len(docs)} chunks")
            return docs

        except Exception as e:
            logger.error(f"Text splitting failed: {file_path}, error: {e}")
            raise

    def split_document(self, content: str, file_path: str = "") -> list[Document]:
        """
        Smart document splitting based on file type

        Args:
            content: Document content
            file_path: File path

        Returns:
            List[Document]: Document chunk list
        """
        if file_path.endswith(".md"):
            return self.split_markdown(content, file_path)
        else:
            return self.split_text(content, file_path)

    def split_extracted_documents(
        self, extracted_documents: list[ExtractedDocument]
    ) -> list[Document]:
        """Group related extracted elements, then split them by source file type."""
        if not extracted_documents:
            return []

        extension = extracted_documents[0].extension.lower()
        if any(document.extension.lower() != extension for document in extracted_documents):
            raise ValueError("Extracted elements from different file types cannot be split together")

        if extension == ".docx":
            return self._split_docx_elements(extracted_documents)

        chunks: list[Document] = []
        for extracted_document in extracted_documents:
            if extension == ".md":
                element_chunks = self.split_markdown(
                    extracted_document.content,
                    extracted_document.source,
                )
            else:
                # TXT, individual PDF pages, and image OCR all use text splitting.
                element_chunks = self.split_text(
                    extracted_document.content,
                    extracted_document.source,
                )

            self._apply_element_metadata(element_chunks, extracted_document)
            chunks.extend(element_chunks)

        logger.info(
            f"Extracted document splitting completed: "
            f"{extracted_documents[0].source} -> {len(chunks)} chunks"
        )
        return chunks

    def _split_docx_elements(
        self, extracted_documents: list[ExtractedDocument]
    ) -> list[Document]:
        """Group each DOCX heading with its following paragraphs and tables."""
        groups: list[list[ExtractedDocument]] = []
        current_group: list[ExtractedDocument] = []

        for element in extracted_documents:
            if element.element_type == "heading" and current_group:
                groups.append(current_group)
                current_group = []
            current_group.append(element)

        if current_group:
            groups.append(current_group)

        chunks: list[Document] = []
        for group in groups:
            content_parts = []
            for element in group:
                if element.element_type == "heading":
                    content_parts.append(f"# {element.content}")
                else:
                    content_parts.append(element.content)

            group_content = "\n\n".join(content_parts)
            group_chunks = self.split_markdown(group_content, group[0].source)
            section_title = next(
                (
                    element.content
                    for element in group
                    if element.element_type == "heading"
                ),
                group[0].section_title,
            )

            for chunk in group_chunks:
                chunk.metadata["_source"] = group[0].source
                chunk.metadata["_file_name"] = group[0].file_name
                chunk.metadata["_extension"] = group[0].extension
                chunk.metadata["_element_type"] = "section"
                chunk.metadata["_element_start_index"] = group[0].element_index
                chunk.metadata["_element_end_index"] = group[-1].element_index
                chunk.metadata["_extraction_method"] = group[0].extraction_method
                if section_title is not None:
                    chunk.metadata["_section_title"] = section_title

            chunks.extend(group_chunks)

        logger.info(
            f"DOCX grouping and splitting completed: {extracted_documents[0].source} -> "
            f"{len(groups)} groups, {len(chunks)} chunks"
        )
        return chunks

    def _apply_element_metadata(
        self,
        chunks: list[Document],
        extracted_document: ExtractedDocument,
    ) -> None:
        """Copy extraction provenance to every chunk derived from an element."""
        for chunk in chunks:
            chunk.metadata["_source"] = extracted_document.source
            chunk.metadata["_file_name"] = extracted_document.file_name
            chunk.metadata["_extension"] = extracted_document.extension
            chunk.metadata["_element_type"] = extracted_document.element_type
            chunk.metadata["_element_index"] = extracted_document.element_index
            chunk.metadata["_extraction_method"] = extracted_document.extraction_method
            if extracted_document.page_number is not None:
                chunk.metadata["_page_number"] = extracted_document.page_number
            if extracted_document.section_title is not None:
                chunk.metadata["_section_title"] = extracted_document.section_title

    def _merge_small_chunks(
        self, documents: list[Document], min_size: int = 300
    ) -> list[Document]:
        """
        Merge chunks that are too small

        Args:
            documents: Document list
            min_size: Minimum chunk size in characters

        Returns:
            List[Document]: Merged document list
        """
        if not documents:
            return []

        merged_docs = []
        current_doc = None

        for doc in documents:
            doc_size = len(doc.page_content)

            if current_doc is None:
                # First document
                current_doc = doc
            elif doc_size < min_size and len(current_doc.page_content) < self.chunk_size * 2:
                # Merge if the current document is too small and the merged document will not be too large
                current_doc.page_content += "\n\n" + doc.page_content
                # Keep metadata from the primary document
            else:
                # Save current document and start a new one
                merged_docs.append(current_doc)
                current_doc = doc

        # Add the final document
        if current_doc is not None:
            merged_docs.append(current_doc)

        return merged_docs


# Global singleton
document_splitter_service = DocumentSplitterService()
