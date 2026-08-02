"""Unit tests for embedding, search, and vector-store adapters."""

from types import SimpleNamespace

import pytest
from langchain_core.documents import Document

from app.services import (
    vector_search_service as search_module,
    vector_store_manager as store_module,
)
from app.services.vector_embedding_service import DashScopeEmbeddings
from app.services.vector_search_service import VectorSearchService
from app.services.vector_store_manager import VectorStoreManager


class FakeEmbeddingsEndpoint:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=vector) for vector in self.vectors]
        )


def test_embedding_documents_and_query_use_configured_dimensions() -> None:
    service = DashScopeEmbeddings("test-key", model="embedding-test", dimensions=3)
    endpoint = FakeEmbeddingsEndpoint([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    service.client = SimpleNamespace(embeddings=endpoint)

    document_vectors = service.embed_documents(["one", "two"])

    assert document_vectors == [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert endpoint.calls[0]["input"] == ["one", "two"]
    assert endpoint.calls[0]["dimensions"] == 3

    endpoint.vectors = [[0.0, 0.0, 1.0]]
    assert service.embed_query("query") == [0.0, 0.0, 1.0]


def test_embedding_rejects_empty_query() -> None:
    service = DashScopeEmbeddings("test-key")

    with pytest.raises(ValueError, match="cannot be empty"):
        service.embed_query("  ")


def test_embedding_wraps_provider_failure() -> None:
    service = DashScopeEmbeddings("test-key")

    def fail(**_kwargs):
        raise ConnectionError("provider unavailable")

    service.client = SimpleNamespace(embeddings=SimpleNamespace(create=fail))

    with pytest.raises(RuntimeError, match="Batch embedding failed"):
        service.embed_documents(["document"])


def test_vector_search_builds_cosine_query_and_parses_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class FakeCollection:
        def search(self, **kwargs):
            captured.update(kwargs)
            hit = SimpleNamespace(
                distance=0.91,
                entity=SimpleNamespace(
                    get=lambda key, default=None: {
                        "id": "chunk-1",
                        "content": "Restart checkout-api",
                        "metadata": {"_file_name": "runbook.pdf"},
                    }.get(key, default)
                ),
            )
            return [[hit]]

    monkeypatch.setattr(search_module.vector_embedding_service, "embed_query", lambda _: [0.1, 0.2])
    monkeypatch.setattr(search_module.milvus_manager, "get_collection", FakeCollection)

    results = VectorSearchService().search_similar_documents("checkout failure", top_k=5)

    assert len(results) == 1
    assert results[0].id == "chunk-1"
    assert results[0].score == 0.91
    assert captured["data"] == [[0.1, 0.2]]
    assert captured["limit"] == 5
    assert captured["param"]["metric_type"] == "COSINE"


def test_vector_search_wraps_database_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search_module.vector_embedding_service, "embed_query", lambda _: [0.1])

    def fail_collection():
        raise ConnectionError("Milvus unavailable")

    monkeypatch.setattr(search_module.milvus_manager, "get_collection", fail_collection)

    with pytest.raises(RuntimeError, match="Search failed"):
        VectorSearchService().search_similar_documents("query")


def test_vector_store_adds_documents_with_generated_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class FakeStore:
        def add_documents(self, documents, ids):
            captured["documents"] = documents
            captured["ids"] = ids
            return ids

    manager = VectorStoreManager()
    monkeypatch.setattr(manager, "get_vector_store", FakeStore)
    documents = [Document(page_content="one"), Document(page_content="two")]

    result = manager.add_documents(documents)

    assert captured["documents"] == documents
    assert len(captured["ids"]) == 2
    assert len(set(captured["ids"])) == 2
    assert result == captured["ids"]


def test_vector_store_delete_by_source(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    class FakeCollection:
        def delete(self, expression):
            captured["expression"] = expression
            return SimpleNamespace(delete_count=3)

    monkeypatch.setattr(store_module.milvus_manager, "get_collection", FakeCollection)

    deleted = VectorStoreManager().delete_by_source("/uploads/runbook.pdf")

    assert deleted == 3
    assert captured["expression"] == 'metadata["_source"] == "/uploads/runbook.pdf"'

