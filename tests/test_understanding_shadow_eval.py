"""B4 规则 vs LLM shadow 对照：五类差异、fallback、存在性高危。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from ai_service.runtime.understanding import (
    ConversationUnderstanding,
    ShadowFallbackReason,
    ShadowResult,
)
from feature_assistant.schemas.agent_runtime import IntentResult

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_understanding_shadow.py"


def _module():
    spec = importlib.util.spec_from_file_location("eval_understanding_shadow", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _understanding(**updates) -> ConversationUnderstanding:
    payload = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的口径是什么？",
        "confidence": 0.9,
        "provenance": "llm",
    }
    payload.update(updates)
    return ConversationUnderstanding.model_validate(payload)


class _Rule:
    def classify(self, question: str) -> IntentResult:
        if "是否" in question:
            return IntentResult(
                task_intent="feature_consultation",
                feature_route="existing",
                aspects=["existence"],
                feature_ref="user_gender",
                confidence=0.9,
                provenance="rule",
            )
        return IntentResult(
            task_intent="feature_consultation",
            feature_route="existing",
            aspects=["definition"],
            feature_ref="user_gender",
            confidence=0.9,
            provenance="rule",
        )


class _Shadow:
    def __init__(self, mapping):
        self.mapping = mapping

    async def understand(self, question, history=()):
        return self.mapping[question]


def _ok(understanding):
    return ShadowResult(
        understanding=understanding,
        fallback_reason=None,
        latency_ms=10,
        prompt_tokens=5,
        completion_tokens=2,
        model="test-model",
    )


def _fallback(reason):
    return ShadowResult(
        understanding=None,
        fallback_reason=reason,
        latency_ms=3,
        prompt_tokens=None,
        completion_tokens=None,
        model="test-model",
    )


async def test_evaluate_reports_consistency_fallback_and_existence_risk() -> None:
    module = _module()
    rows = [
        {"id": "p1", "question": "user_gender 的口径是什么？", "history": []},
        {"id": "p2", "question": "user_gender 的单位是什么？", "history": []},
        {"id": "p3", "question": "user_gender 是否存在？", "history": []},
        {"id": "p4", "question": "user_gender 的口径是什么？", "history": []},
    ]
    shadow = _Shadow(
        {
            "user_gender 的口径是什么？": _ok(_understanding()),
            "user_gender 的单位是什么？": _ok(_understanding(aspects=["unit"])),
            "user_gender 是否存在？": _ok(_understanding(aspects=["definition"])),
        }
    )
    # 第 4 条缺失，用 fallback 覆盖
    shadow.mapping["user_gender 的口径是什么？"] = _ok(_understanding())

    class _ShadowWithFallback:
        async def understand(self, question, history=()):
            if question == "user_gender 的口径是什么？" and getattr(self, "seen", False):
                return _fallback(ShadowFallbackReason.SCHEMA_INVALID)
            self.seen = True
            return await shadow.understand(question, history)

    report = await module.evaluate(rows, _Rule(), _ShadowWithFallback())

    assert report["total"] == 4
    assert report["compared"] == 3
    assert report["shadow"]["fallback"] == 1
    assert report["shadow"]["schema_failure_rate"] == 0.25
    assert report["consistency"]["task_intent"] == 1.0
    assert report["consistency"]["aspects"] == 0.3333
    assert report["existence_high_risk"]["count"] == 1
    assert report["existence_high_risk"]["ids"] == ["p3"]
    assert report["source_note"].startswith("该窗口 70 条普查")
    assert report["latency_ms"]["p50"] > 0
    assert report["tokens"] == {"prompt": 15, "completion": 6}


def test_percentile_and_missing_input(tmp_path: Path) -> None:
    module = _module()
    assert module._percentile([], 0.95) == 0
    assert module._percentile([1, 2, 3, 4, 5], 0.5) == 3
    assert module._percentile([1, 2, 3, 4, 5], 0.95) == 5
    with pytest.raises(module.ShadowEvalError, match="不存在"):
        module._load_cases(tmp_path / "missing.jsonl")
