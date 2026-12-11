"""Mock 权威目录 FastAPI 服务（仅联调）。

端点与 ``ai_service/tools/catalog.py`` 契约一致：

- ``POST /api/v1/catalog/features/resolve``
- ``GET /health``

``feature_set`` / ``qps`` 为确定性伪造字段，响应中通过 ``synthetic_fields``
与 ``synthetic_notice`` 明确标注；其余权威字段来自 ``datasets/feature_csv``。
"""

from __future__ import annotations

import asyncio
import hmac
import os
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from datasets.mock_catalog.data import (
    MOCK_SNAPSHOT_VERSION,
    CatalogEntry,
    load_entries,
    match_entries,
)

SYNTHETIC_NOTICE = (
    "feature_set 与 qps 为确定性伪造字段，仅用于联调；"
    "状态/存储/负责人等权威字段来自 datasets/feature_csv。"
)


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    refs: list[str] = Field(default_factory=list, max_length=20)
    query: str | None = Field(default=None, max_length=2000)
    resource_id: str | None = Field(default=None, max_length=255)
    resource_ids: list[str] = Field(default_factory=list, max_length=100)
    feature_domains: list[str] = Field(default_factory=list, max_length=50)
    include_similar: bool = False
    top_k: int = Field(default=5, ge=1, le=20)
    as_of: str | None = Field(default=None, max_length=64)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_app(
    entries: list[CatalogEntry] | None = None,
    *,
    snapshot_version: str = MOCK_SNAPSHOT_VERSION,
    complete: bool = True,
    missing_partitions: tuple[str, ...] = (),
    token: str | None = None,
    delay_seconds: float = 0.0,
) -> FastAPI:
    """构造 mock 应用；测试可注入条目、覆盖状态与鉴权/延迟场景。"""

    records = load_entries() if entries is None else list(entries)
    expected_token = (
        token if token is not None else os.getenv("MOCK_CATALOG_TOKEN", "")
    ).strip()
    application = FastAPI(title="mock-feature-catalog", version="0.1.0")
    application.state.records = records
    application.state.request_count = 0

    @application.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "record_count": len(application.state.records),
            "snapshot_version": snapshot_version,
            "synthetic_notice": SYNTHETIC_NOTICE,
        }

    @application.post("/api/v1/catalog/features/resolve")
    async def resolve(payload: ResolveRequest, request: Request) -> dict[str, object]:
        application.state.request_count += 1
        if expected_token:
            authorization = request.headers.get("authorization", "")
            if not hmac.compare_digest(
                authorization, f"Bearer {expected_token}"
            ):
                raise HTTPException(
                    status_code=401, detail={"error_code": "UNAUTHORIZED"}
                )
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

        refs = [item for item in payload.refs if item and item.strip()]
        if not refs and payload.query:
            refs = [payload.query]
        resource_ids = tuple(
            {
                item.strip()
                for item in (
                    list(payload.resource_ids)
                    + ([payload.resource_id] if payload.resource_id else [])
                )
                if item and item.strip()
            }
        )
        feature_domains = tuple(
            item.strip()
            for item in payload.feature_domains
            if item and item.strip()
        )
        matched = match_entries(
            application.state.records,
            refs,
            resource_ids=resource_ids,
            feature_domains=feature_domains,
            limit=payload.top_k,
            exact_only=not payload.include_similar,
        )
        scopes = ["feature_catalog", *resource_ids, *feature_domains]
        return {
            "resolved": [entry.to_response() for entry in matched],
            "coverage": {
                "complete": complete,
                "queried_scopes": scopes,
                "missing_partitions": list(missing_partitions),
                "snapshot_version": snapshot_version or None,
                "as_of": payload.as_of or _now_iso(),
            },
            "synthetic_notice": SYNTHETIC_NOTICE,
        }

    return application


app = create_app()
