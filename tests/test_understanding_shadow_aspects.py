"""shadow 对照报告：aspects 精确率与多标分布（任务卡 C T2）。"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_understanding_shadow.py"


def _module():
    spec = importlib.util.spec_from_file_location("eval_understanding_shadow_t2", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Value:
    def __init__(self, value: str) -> None:
        self.value = value


class _Classifier:
    def classify(self, question: str):
        return SimpleNamespace(
            task_intent=_Value("feature_consultation"),
            aspects=[_Value("lookup")],
            feature_ref=None,
            needs_clarification=False,
            feature_route=None,
        )


class _Understanding:
    def __init__(self, aspects: list[str]) -> None:
        self.task_intent = _Value("feature_consultation")
        self.aspects = [_Value(item) for item in aspects]
        self.feature_mentions: list = []
        self.needs_clarification = False
        self.out_of_scope = False


class _Shadow:
    def __init__(self, outputs: dict[str, list[str]]) -> None:
        self._outputs = outputs

    async def understand(self, question: str, history=()):
        return SimpleNamespace(
            understanding=_Understanding(self._outputs[question]),
            latency_ms=10,
            prompt_tokens=2,
            completion_tokens=1,
            fallback_reason=None,
        )


def test_aspects_precision_and_overlabel_distribution_are_consistent() -> None:
    module = _module()
    rows = [
        {"id": "1", "question": "q1", "expected": {"aspects": ["lookup"]}},
        {"id": "2", "question": "q2", "expected": {"aspects": ["lookup"]}},
        {"id": "3", "question": "q3", "expected": {"aspects": []}},
    ]
    shadow = _Shadow(
        {
            "q1": ["lookup"],
            "q2": ["definition", "lookup"],
            "q3": ["definition"],
        }
    )
    report = asyncio.run(module.evaluate(rows, _Classifier(), shadow))

    assert report["aspects_precision"] == 0.5
    assert report["aspects_overlabel"] == {"definition": 2}
    evaluation = report["aspects_evaluation"]
    assert evaluation["llm_instances"] == 4
    assert evaluation["matched_instances"] == 2
    assert evaluation["overlabel_instances"] == 2
    assert (
        sum(report["aspects_overlabel"].values())
        == evaluation["overlabel_instances"]
    )
    assert evaluation["overlabel_rows"] == 2
    assert evaluation["overlabel_row_rate"] == 0.6667
    assert evaluation["overlabel_instance_rate"] == 0.5
    assert evaluation["threshold_status"] == "EXCEEDS_THRESHOLD"


def test_all_fallback_report_has_no_aspects_precision() -> None:
    module = _module()

    class _Failing:
        async def understand(self, question: str, history=()):
            return SimpleNamespace(
                understanding=None,
                latency_ms=5,
                prompt_tokens=None,
                completion_tokens=None,
                fallback_reason=SimpleNamespace(value="TIMEOUT"),
            )

    rows = [{"id": "1", "question": "q1", "expected": {"aspects": ["lookup"]}}]
    report = asyncio.run(module.evaluate(rows, _Classifier(), _Failing()))
    assert report["aspects_precision"] is None
    assert report["aspects_overlabel"] == {}
    assert report["aspects_evaluation"]["llm_instances"] == 0
    assert report["aspects_evaluation"]["threshold_status"] == "ACCEPTABLE"
