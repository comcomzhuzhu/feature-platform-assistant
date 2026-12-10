"""契约真源与跨服务导入边界。

边界不能只靠字符串扫描：``import ai_service`` 的传递依赖同样必须成立。
因此这里在子进程里真实导入全部 ``ai_service`` 模块，再检查 ``sys.modules``
中不存在任何 ``feature_assistant`` 包；同时保留静态扫描，防止新增模块绕过。
"""

import json
import subprocess
import sys
from pathlib import Path

from ai_service.contracts import common as canonical
from ai_service.contracts.outcome import Outcome
from ai_service.contracts.request import Request
from feature_assistant.schemas import agent_runtime as session_contracts

ROOT = Path(__file__).resolve().parents[1]

_IMPORT_PROBE = """
import importlib
import json
import pkgutil
import sys

import ai_service

failures = []
for module in pkgutil.walk_packages(ai_service.__path__, prefix="ai_service."):
    try:
        importlib.import_module(module.name)
    except Exception as exc:  # noqa: BLE001 - 子进程内汇总全部导入故障
        failures.append(f"{module.name}: {type(exc).__name__}: {exc}")

loaded = sorted(
    name
    for name in sys.modules
    if name == "feature_assistant" or name.startswith("feature_assistant.")
)
print(json.dumps({"feature_assistant_modules": loaded, "failures": failures}))
"""


def _probe_ai_service_imports() -> dict[str, list[str]]:
    result = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_contract_is_single_source() -> None:
    assert session_contracts.AgentRequest is Request
    assert session_contracts.AgentOutcome is Outcome
    assert session_contracts.ExecutionFailure.__module__ == "ai_service.contracts.response"
    assert canonical.CONTRACT_VERSION


def test_outcome_type_is_the_only_success_field_name() -> None:
    assert "outcome_type" in Outcome.model_fields
    assert "reply_type" not in Outcome.model_fields
    assert "OutcomeType" in dir(session_contracts)


def test_ai_service_imports_without_feature_assistant() -> None:
    """真实导入全部 AI-Service 模块后，不得加载任何 Session 包（含传递依赖）。"""
    probe = _probe_ai_service_imports()
    assert probe["failures"] == []
    assert probe["feature_assistant_modules"] == []


def test_ai_service_source_has_no_feature_assistant_reference() -> None:
    """静态兜底：AI-Service 源码不得出现 feature_assistant 字样。"""
    for path in (ROOT / "ai_service").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "feature_assistant" not in source, f"{path} 引用了 Session 包"


def test_worker_does_not_import_legacy_runtime() -> None:
    source = (ROOT / "feature_assistant/worker/run_worker.py").read_text(encoding="utf-8")
    assert "AgentDriver" not in source
    assert "feature_assistant.agent.driver" not in source
    assert "RunEventService" not in source
    assert "DbRunEventSink" not in source


def test_legacy_ai_service_modules_are_removed() -> None:
    removed = [
        "ai_service/runtime/driver.py",
        "ai_service/runtime/intent.py",
        "ai_service/runtime/model_builder.py",
        "ai_service/contracts/agent.py",
        "ai_service/contracts/claims.py",
        "ai_service/event_sink.py",
        "ai_service/telemetry.py",
        "ai_service/retrieval.py",
        "ai_service/catalog.py",
    ]
    for relative in removed:
        assert not (ROOT / relative).exists(), f"旧模块仍然存在：{relative}"


def test_session_settlement_does_not_reverify_or_render() -> None:
    source = (ROOT / "feature_assistant/services/run_service.py").read_text(
        encoding="utf-8"
    )
    assert "verify_outcome" not in source
    assert "render_outcome" not in source
    assert "ai_service.runtime" not in source
    assert "from ai_service.contracts.response import" in source
