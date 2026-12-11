"""供特征平台助手调用的只读检索 HTTP 路由。"""

from __future__ import annotations

import hmac
import json
import logging
import time

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from com.shizhuang.kb.config.config import FeatureKnowledgeConfig
from com.shizhuang.kb.feature_knowledge.retrieval import (
    RetrievalUpstreamError,
    RetrieveRequest,
    RetrieveResponse,
    retrieve,
)
from com.shizhuang.kb.feature_knowledge.storage import FeatureCollectionNotConfigured

logger = logging.getLogger(__name__)
router = APIRouter(tags=["feature-knowledge"])


def require_retrieval_token(request: Request) -> None:
    """生产必须配置 token；开发未配置时仅允许来自本机的请求。"""
    expected = FeatureKnowledgeConfig.retrieval_token
    authorization = request.headers.get("authorization", "")
    if expected:
        scheme, _, credentials = authorization.partition(" ")
        presented = credentials.strip() if scheme.lower() == "bearer" else ""
        if not hmac.compare_digest(presented, expected):
            raise HTTPException(
                status_code=401,
                detail={"error_code": "UNAUTHORIZED"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    if FeatureKnowledgeConfig.env == "production":
        raise HTTPException(
            status_code=503,
            detail={"error_code": "RAG_RETRIEVAL_TOKEN_REQUIRED"},
        )
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=403, detail={"error_code": "LOCAL_ONLY"})


@router.post("/retrieve", response_model=RetrieveResponse)
async def retrieve_endpoint(
    request: Request,
    _: None = Depends(require_retrieval_token),
) -> RetrieveResponse:
    """只读检索；请求体有上限，检索在线程池执行以免阻塞事件循环。"""
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > FeatureKnowledgeConfig.retrieve_max_body_bytes:
        raise HTTPException(status_code=413, detail={"error_code": "REQUEST_TOO_LARGE"})
    body = await request.body()
    if len(body) > FeatureKnowledgeConfig.retrieve_max_body_bytes:
        raise HTTPException(status_code=413, detail={"error_code": "REQUEST_TOO_LARGE"})
    try:
        payload = json.loads(body)
        query = RetrieveRequest.model_validate(payload)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=422,
            detail={"error_code": "INVALID_REQUEST", "message": str(exc)[:1000]},
        ) from exc
    started = time.monotonic()
    logger.info(
        "retrieve_start trace=%s run=%s attempt=%s query_chars=%s top_k=%s "
        "feature_ref=%r feature_key=%r domains=%s resources=%s as_of=%s",
        request.headers.get("x-trace-id"),
        request.headers.get("x-run-id"),
        request.headers.get("x-attempt-no"),
        len(query.query),
        query.top_k,
        query.feature_ref,
        query.feature_key,
        query.feature_domains,
        query.resource_ids,
        query.as_of.isoformat() if query.as_of else None,
    )
    try:
        with anyio.fail_after(FeatureKnowledgeConfig.retrieve_timeout_seconds):
            response = await run_in_threadpool(retrieve, query)
        logger.info(
            "retrieve_done trace=%s run=%s hits=%s state=%s candidates=%s "
            "duration_ms=%s top_keys=%s",
            request.headers.get("x-trace-id"),
            request.headers.get("x-run-id"),
            len(response.hits),
            response.feature_resolution.state,
            len(response.feature_resolution.candidates),
            int((time.monotonic() - started) * 1000),
            [hit.feature_key or hit.title for hit in response.hits[:3]],
        )
        return response
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail={"error_code": "RETRIEVE_TIMEOUT", "retryable": True},
        ) from exc
    except FeatureCollectionNotConfigured as exc:
        raise HTTPException(
            status_code=503,
            detail={"error_code": "COLLECTION_NOT_CONFIGURED", "message": str(exc)},
        ) from exc
    except RetrievalUpstreamError as exc:
        logger.warning("特征检索上游失败：%s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail={"error_code": "UPSTREAM_UNAVAILABLE", "retryable": True},
        ) from exc
