"""Tests for knowledge formatting, retrieval behavior, and configuration parsing."""

from types import SimpleNamespace

import pytest
from langchain_core.documents import Document

from app.config import Settings
from app.tools import knowledge_tool


def test_format_docs_includes_source_and_heading_hierarchy() -> None:
    docs = [
        Document(
            page_content="Restart the service.",
            metadata={"_file_name": "runbook.md", "h1": "Recovery", "h2": "Restart"},
        )
    ]

    formatted = knowledge_tool.format_docs(docs)

    assert "【Reference 1】" in formatted
    assert "Title: Recovery > Restart" in formatted
    assert "Source: runbook.md" in formatted
    assert "Restart the service." in formatted


def test_retrieve_knowledge_returns_context_and_artifacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs = [Document(page_content="Use the recovery runbook.", metadata={})]
    retriever = SimpleNamespace(invoke=lambda query: docs if query == "recover" else [])
    vector_store = SimpleNamespace(as_retriever=lambda **_kwargs: retriever)
    monkeypatch.setattr(
        knowledge_tool.vector_store_manager,
        "get_vector_store",
        lambda: vector_store,
    )

    context, artifacts = knowledge_tool.retrieve_knowledge.func("recover")

    assert "Use the recovery runbook." in context
    assert artifacts == docs


def test_retrieve_knowledge_handles_empty_and_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_store = SimpleNamespace(
        as_retriever=lambda **_kwargs: SimpleNamespace(invoke=lambda _query: [])
    )
    monkeypatch.setattr(
        knowledge_tool.vector_store_manager,
        "get_vector_store",
        lambda: empty_store,
    )
    assert knowledge_tool.retrieve_knowledge.func("missing") == (
        "No relevant information found.",
        [],
    )

    def fail_store():
        raise ConnectionError("Milvus unavailable")

    monkeypatch.setattr(knowledge_tool.vector_store_manager, "get_vector_store", fail_store)
    context, artifacts = knowledge_tool.retrieve_knowledge.func("failure")
    assert "Milvus unavailable" in context
    assert artifacts == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [("production", False), ("release", False), ("development", True), ("dev", True)],
)
def test_settings_parse_named_debug_modes(value: str, expected: bool) -> None:
    settings = Settings(debug=value, _env_file=None)

    assert settings.debug is expected
