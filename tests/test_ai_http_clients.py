"""AI-Service 共享 HTTP client 的注入与生命周期。"""

from __future__ import annotations

from tests.support.legacy_app import build_driver, build_event_sink, build_lease_checker
from ai_service.http_clients import SharedHttpClients
from ai_service.settings import AIServiceSettings


def _settings(**updates) -> AIServiceSettings:
    base = {"model_api_key": "test-key", "internal_service_token": "internal-token"}
    base.update(updates)
    return AIServiceSettings(**base)


def test_shared_clients_use_expected_proxy_boundaries() -> None:
    clients = SharedHttpClients(
        _settings(
            ai_model_trust_env_proxy=False,
            rag_trust_env_proxy=True,
            catalog_trust_env_proxy=False,
        )
    )
    assert clients.model._trust_env is False
    assert clients.rag._trust_env is True
    assert clients.catalog._trust_env is False
    assert clients.internal._trust_env is True


async def test_builders_reuse_request_state_clients() -> None:
    settings = _settings(
        agent_search_knowledge_enabled=True, rag_base_url="http://rag.invalid/v1"
    )
    clients = SharedHttpClients(settings)

    class _State:
        http_clients = clients

    class _Request:
        app = type("App", (), {"state": _State()})()

    request = _Request()
    try:
        sink = build_event_sink(settings=settings, request=request)
        checker = build_lease_checker(settings=settings, request=request)
        driver = build_driver(settings=settings, request=request)

        assert sink._client is clients.internal
        assert checker._client is clients.internal
        assert driver._draft_builder._client is clients.model
        search = driver._tools.get("search_knowledge")
        assert search._retrieval._client is clients.rag
    finally:
        await clients.close()

    assert clients.model.is_closed
    assert clients.rag.is_closed
    assert clients.catalog.is_closed
    assert clients.internal.is_closed


def test_builders_without_request_keep_short_lived_client_behavior() -> None:
    settings = _settings()
    sink = build_event_sink(settings=settings)
    checker = build_lease_checker(settings=settings)
    driver = build_driver(settings=settings)

    assert sink._client is None
    assert checker._client is None
    assert driver._draft_builder._client is None
