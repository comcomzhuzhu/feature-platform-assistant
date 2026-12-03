"""模型 provider 装配：placeholder 与 OpenAI 兼容。"""

import pytest

from feature_assistant.common.settings import get_settings
from feature_assistant.services.answer_service import build_answer_service


def test_openai_provider_requires_api_key() -> None:
    settings = get_settings().model_copy(
        update={"model_provider": "openai_compatible", "model_api_key": None}
    )
    with pytest.raises(ValueError, match="MODEL_API_KEY"):
        build_answer_service(settings)


def test_openai_provider_builds_service() -> None:
    settings = get_settings().model_copy(
        update={
            "model_provider": "openai_compatible",
            "model_api_key": "sk-test",
            "model_base_url": "http://127.0.0.1:9/v1",
            "model_name": "test-model",
        }
    )
    service = build_answer_service(settings)
    assert service is not None


def test_placeholder_provider_builds_service() -> None:
    assert build_answer_service(get_settings()) is not None
