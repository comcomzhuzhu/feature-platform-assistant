"""预算与超时默认值及单调关系（任务卡 F T1）。"""

from ai_service.settings import AIServiceSettings
from feature_assistant.common.settings import Settings

# 卡 C 实测：理解 shadow P95 = 1029ms。
UNDERSTAND_P95_SECONDS = 1.029


def test_default_budget_and_timeout_values() -> None:
    ai = AIServiceSettings()
    session = Settings()

    assert ai.agent_run_budget_seconds == 24.0
    assert ai.rag_retrieval_timeout_seconds == 5.0
    assert ai.ai_model_timeout_seconds == 12.0
    assert ai.agent_understand_timeout_seconds == 3.0
    assert session.agent_run_budget_seconds == 24.0
    assert session.ai_service_request_timeout_seconds == 30.0


def test_timeout_monotonic_relation() -> None:
    ai = AIServiceSettings()
    session = Settings()
    single_max = max(
        ai.rag_retrieval_timeout_seconds,
        ai.ai_model_timeout_seconds,
        ai.agent_understand_timeout_seconds,
    )

    assert single_max < ai.agent_run_budget_seconds
    assert ai.agent_run_budget_seconds < session.ai_service_request_timeout_seconds
    assert session.ai_service_request_timeout_seconds < (
        session.effective_run_lease_seconds
    )


def test_budget_covers_switch_off_and_on_scenarios() -> None:
    ai = AIServiceSettings()
    budget = ai.agent_run_budget_seconds
    off_sum = ai.rag_retrieval_timeout_seconds + ai.ai_model_timeout_seconds
    on_full = (
        ai.agent_understand_timeout_seconds
        + ai.rag_retrieval_timeout_seconds
        + ai.ai_model_timeout_seconds
    )
    on_p95 = (
        UNDERSTAND_P95_SECONDS
        + ai.rag_retrieval_timeout_seconds
        + ai.ai_model_timeout_seconds
    )

    assert off_sum <= budget
    assert on_full <= budget
    assert on_p95 <= budget
    # 推荐口径：P95 叠加 + 20% 余量；浮点比较留 1e-9 容差。
    assert budget + 1e-9 >= 1.2 * on_full


def test_effective_lease_covers_budget_and_http_timeout() -> None:
    session = Settings()

    assert session.effective_run_lease_seconds == max(
        session.run_lease_seconds,
        int(session.agent_run_budget_seconds) + 30,
    )
    assert session.ai_service_request_timeout_seconds < (
        session.effective_run_lease_seconds
    )
