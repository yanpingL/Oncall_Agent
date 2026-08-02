"""Tests for file upload validation and health endpoints."""

import io
import json
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile

from app.api import file as file_api, health


@pytest.mark.asyncio
async def test_upload_supported_file_indexes_and_saves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    indexed: list[str] = []
    monkeypatch.setattr(file_api, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(file_api.vector_index_service, "index_single_file", indexed.append)
    upload = UploadFile(filename="incident report.PDF", file=io.BytesIO(b"pdf bytes"))

    response = await file_api.upload_file(upload)
    body = json.loads(response.body)

    saved_path = tmp_path / "incident_report.PDF"
    assert response.status_code == 200
    assert saved_path.read_bytes() == b"pdf bytes"
    assert indexed == [str(saved_path)]
    assert body["data"]["filename"] == "incident_report.PDF"


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_extension() -> None:
    upload = UploadFile(filename="metrics.csv", file=io.BytesIO(b"a,b"))

    with pytest.raises(HTTPException) as exc_info:
        await file_api.upload_file(upload)

    assert exc_info.value.status_code == 400
    assert "Unsupported file format" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(file_api, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(file_api, "MAX_FILE_SIZE", 3)
    upload = UploadFile(filename="logs.txt", file=io.BytesIO(b"four"))

    with pytest.raises(HTTPException) as exc_info:
        await file_api.upload_file(upload)

    assert exc_info.value.status_code == 400
    assert "3 bytes" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_health_reports_connected_milvus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health.milvus_manager, "health_check", lambda: True)

    response = await health.health_check()
    body = json.loads(response.body)

    assert response.status_code == 200
    assert body["data"]["status"] == "healthy"
    assert body["data"]["milvus"]["status"] == "connected"


@pytest.mark.asyncio
async def test_health_reports_milvus_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_health_check() -> bool:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(health.milvus_manager, "health_check", fail_health_check)

    response = await health.health_check()
    body = json.loads(response.body)

    assert response.status_code == 503
    assert body["data"]["status"] == "unhealthy"
    assert body["data"]["milvus"]["status"] == "error"

