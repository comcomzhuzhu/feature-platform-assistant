"""按规格矩阵批量生成 L3 回放用例。

期望值取自设计口径（``docs/agent-runtime-selection.md`` §6–§8 与
``discuss/20261211-dual-evidence-catalog-section.md``），不取自实现输出：
生成后必须跑 ``check_agent_replay``，失败即口径与实现分叉，需人工判定。

用法::

    .\\.venv\\Scripts\\python.exe -m datasets.scripts.build_l3_replay_cases
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "l3" / "agent_replay_cases.jsonl"

# 与 .env.production 的 AGENT_ALLOWED_SOURCE_TYPES 保持一致。
PRODUCTION_SCOPE = [
    "FEISHU_DOC",
    "TICKET",
    "CODE",
    "SQL",
    "MANUAL",
    "SOP",
    "PLATFORM_API",
]
NO_PLATFORM_API_SCOPE = [item for item in PRODUCTION_SCOPE if item != "PLATFORM_API"]
NO_SOP_SCOPE = [item for item in PRODUCTION_SCOPE if item != "SOP"]

HIT_RECORD = {
    "feature_id": "F_USER_GENDER",
    "feature_name": "user_gender",
    "display_name": "用户性别",
    "status": "ACTIVE",
    "version": "v3",
}
COMPLETE_COVERAGE = {
    "complete": True,
    "queried_scopes": ["feature_catalog"],
    "missing_partitions": [],
    "snapshot_version": "snap_1",
}
INCOMPLETE_COVERAGE = {
    "complete": False,
    "queried_scopes": ["feature_catalog"],
    "missing_partitions": ["legacy_partition"],
    "snapshot_version": "snap_1",
}

# 目录工具态 → 「目录核验」段的期望文案与诊断值。
CATALOG_EXPECT: dict[str, dict[str, str]] = {
    "hit": {"check": "hit", "text": "【目录核验】权威目录命中（快照 snap_1）"},
    "not_found": {
        "check": "not_found",
        "text": "【目录核验】本次完整查询范围内未收录（快照 snap_1）",
    },
    "insufficient_coverage": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录覆盖不完整或查询失败）",
    },
    "not_configured": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录未配置）",
    },
    "timeout": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录查询超时）",
    },
    "denied": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录范围未授权）",
    },
    "failed": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录覆盖不完整或查询失败）",
    },
    "invalid_input": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录查询参数不合法）",
    },
    "response_too_large": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录响应过大）",
    },
    "missing_snapshot": {
        "check": "unverifiable",
        "text": "【目录核验】无法核验（目录覆盖不完整或查询失败）",
    },
}

# RAG 工具态 → 咨询模板的期望结算错误码。
RAG_DEGRADED_CODE: dict[str, str] = {
    "empty": "NO_EVIDENCE",
    "coverage_not_reported": "COVERAGE_NOT_REPORTED",
    "incomplete": "INSUFFICIENT_COVERAGE",
    "timeout": "RAG_TIMEOUT",
    "denied": "RAG_DENIED",
    "failed": "RAG_UPSTREAM_UNAVAILABLE",
    "not_configured": "TOOL_NOT_CONFIGURED",
}

RAG_HIT = [
    {
        "evidence_id": "ev1",
        "source_id": "doc_1",
        "source_version": "v1",
        "title": "特征文档",
        "snippet": "user_gender 表示用户性别，取值男/女/未知。",
    }
]
GOOD_DRAFT = {
    "claims": [
        {
            "claim_id": "c1",
            "kind": "definition",
            "text": "user_gender 表示用户性别。",
            "evidence_ids": ["ev1"],
        }
    ]
}


def _understanding(
    *,
    task_intent: str = "feature_consultation",
    aspects: tuple[str, ...] = ("definition",),
    ref: str | None = "user_gender",
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task_intent": task_intent,
        "aspects": list(aspects),
        "feature_mentions": (
            [{"text": ref, "resolved_name": ref, "source": "current"}]
            if ref
            else []
        ),
        "resolved_query": "user_gender 的定义",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return payload


def _catalog(mode: str) -> dict[str, Any]:
    if mode == "hit":
        return {"mode": "hit", "resolved": [HIT_RECORD], "coverage": COMPLETE_COVERAGE}
    if mode == "not_found":
        return {"mode": "not_found", "resolved": [], "coverage": COMPLETE_COVERAGE}
    if mode == "insufficient_coverage":
        return {
            "mode": "insufficient_coverage",
            "resolved": [],
            "coverage": INCOMPLETE_COVERAGE,
        }
    return {"mode": mode}


def _rag(mode: str) -> Any:
    if mode == "ok":
        return RAG_HIT
    return {"mode": mode, "hits": []}


def _case(
    case_id: str,
    question: str,
    *,
    understanding: dict[str, Any],
    expect: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    rag: Any = None,
    draft: dict[str, Any] | None = None,
    principal: dict[str, Any] | None = None,
    signals: dict[str, Any] | None = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": case_id,
        "question": question,
        "understanding": understanding,
        "principal": principal or {"allowed_source_types": PRODUCTION_SCOPE},
        "expect": expect,
    }
    if catalog is not None:
        payload["catalog"] = catalog
    if rag is not None:
        payload["rag"] = rag
    if draft is not None:
        payload["draft"] = draft
    if signals is not None:
        payload["signals"] = signals
    if history is not None:
        payload["history"] = history
    return payload


def _consultation_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    question = "user_gender 这个特征的定义是什么？"
    index = 0

    # A1：目录 10 态 × RAG 正常 → 回答照常返回，目录段按态输出。
    for mode, expected in CATALOG_EXPECT.items():
        index += 1
        cases.append(
            _case(
                f"C{index:02d}-catalog-{mode}",
                question,
                understanding=_understanding(),
                catalog=_catalog(mode),
                rag=_rag("ok"),
                draft=GOOD_DRAFT,
                expect={
                    "outcome": "ANSWER",
                    "template": "CONSULTATION",
                    "claim_kinds": ["definition"],
                    "evidence_kinds": ["RAG_CHUNK"],
                    "rag_calls": 1,
                    "catalog_calls": 0 if mode == "not_configured" else 1,
                    "catalog_check": expected["check"],
                    "answer_contains": ["user_gender 表示用户性别。", expected["text"]],
                    "answer_excludes": ["不存在"],
                    "citations_max": 6,
                },
            )
        )

    # A2：目录命中 × RAG 7 种异常态 → 降级但目录段仍输出。
    for mode, error_code in RAG_DEGRADED_CODE.items():
        index += 1
        expected = CATALOG_EXPECT["hit"]
        cases.append(
            _case(
                f"C{index:02d}-rag-{mode}",
                question,
                understanding=_understanding(),
                catalog=_catalog("hit"),
                rag=_rag(mode),
                draft=GOOD_DRAFT,
                expect={
                    "outcome": "DEGRADED",
                    "template": "CONSULTATION",
                    "rag_calls": 0 if mode == "not_configured" else 1,
                    "catalog_calls": 1,
                    "catalog_check": expected["check"],
                    "answer_contains": [expected["text"]],
                    "answer_excludes": ["不存在"],
                },
            )
        )

    # A3：目录未收录 × RAG 异常 → 降级文案仍不得写「不存在」。
    for mode in ("empty", "timeout"):
        index += 1
        expected = CATALOG_EXPECT["not_found"]
        cases.append(
            _case(
                f"C{index:02d}-notfound-rag-{mode}",
                question,
                understanding=_understanding(),
                catalog=_catalog("not_found"),
                rag=_rag(mode),
                draft=GOOD_DRAFT,
                expect={
                    "outcome": "DEGRADED",
                    "template": "CONSULTATION",
                    "rag_calls": 1,
                    "catalog_calls": 1,
                    "catalog_check": expected["check"],
                    "answer_contains": [expected["text"]],
                    "answer_excludes": ["不存在"],
                },
            )
        )

    # B1：没有 feature_ref 且不触发澄清 → 不探测目录，也没有目录核验段。
    index += 1
    cases.append(
        _case(
            f"C{index:02d}-no-feature-ref",
            "特征平台的口径文档一般放在哪里？",
            understanding=_understanding(
                task_intent="knowledge_qa", aspects=(), ref=None
            ),
            catalog=_catalog("hit"),
            rag=_rag("ok"),
            draft=GOOD_DRAFT,
            expect={
                "outcome": "ANSWER",
                "template": "CONSULTATION",
                "rag_calls": 1,
                "catalog_calls": 0,
                "catalog_check": "not_applicable",
                "answer_excludes": ["不存在", "【目录核验】"],
            },
        )
    )

    # B1b：咨询有 aspects 但没有特征名 → 固定澄清，不探测目录。
    index += 1
    cases.append(
        _case(
            f"C{index:02d}-clarify-missing-subject",
            "这个特征的定义是什么？",
            understanding=_understanding(ref=None),
            catalog=_catalog("hit"),
            rag=_rag("ok"),
            draft=GOOD_DRAFT,
            expect={
                "outcome": "CLARIFY",
                "template": "CLARIFY",
                "rag_calls": 0,
                "catalog_calls": 0,
                "answer_contains": ["请提供要查询的特征名或字段名"],
            },
        )
    )

    # B2：principal 不含 PLATFORM_API → 目录拒绝，RAG 回答照常。
    index += 1
    cases.append(
        _case(
            f"C{index:02d}-catalog-scope-denied",
            question,
            understanding=_understanding(),
            principal={"allowed_source_types": NO_PLATFORM_API_SCOPE},
            catalog=_catalog("hit"),
            rag=_rag("ok"),
            draft=GOOD_DRAFT,
            expect={
                "outcome": "ANSWER",
                "template": "CONSULTATION",
                "rag_calls": 1,
                "catalog_calls": 1,
                "catalog_check": "unverifiable",
                "answer_contains": ["【目录核验】无法核验（目录范围未授权）"],
                "answer_excludes": ["不存在"],
            },
        )
    )

    # B3–B6：生成层禁止项 → 整轮降级，但目录段仍输出。
    forbidden_drafts = {
        "existence-wording": {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": "user_gender 在平台中不存在。",
                    "evidence_ids": ["ev1"],
                }
            ]
        },
        "citation-marker": {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": "user_gender 表示用户性别 [S1]。",
                    "evidence_ids": ["ev1"],
                }
            ]
        },
        "markdown": {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": "## 口径\n- user_gender 表示用户性别",
                    "evidence_ids": ["ev1"],
                }
            ]
        },
        "unknown-evidence": {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": "user_gender 表示用户性别。",
                    "evidence_ids": ["ev_missing"],
                }
            ]
        },
        "existence-claim-kind": {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "existence",
                    "text": "user_gender 已收录。",
                    "evidence_ids": ["ev1"],
                }
            ]
        },
    }
    for name, draft in forbidden_drafts.items():
        index += 1
        cases.append(
            _case(
                f"C{index:02d}-forbidden-{name}",
                question,
                understanding=_understanding(),
                catalog=_catalog("hit"),
                rag=_rag("ok"),
                draft=draft,
                expect={
                    "outcome": "DEGRADED",
                    "template": "CONSULTATION",
                    "rag_calls": 1,
                    "catalog_calls": 1,
                    "catalog_check": "hit",
                    "answer_contains": ["【目录核验】权威目录命中（快照 snap_1）"],
                    "answer_excludes": ["不存在"],
                },
            )
        )

    # B7：多 aspects 仍只探测一次目录。
    index += 1
    cases.append(
        _case(
            f"C{index:02d}-multi-aspect",
            "user_gender 的定义、单位和来源分别是什么？",
            understanding=_understanding(aspects=("definition", "unit", "source")),
            catalog=_catalog("hit"),
            rag=_rag("ok"),
            draft=GOOD_DRAFT,
            expect={
                "outcome": "ANSWER",
                "template": "CONSULTATION",
                "rag_calls": 1,
                "catalog_calls": 1,
                "catalog_check": "hit",
                "answer_excludes": ["不存在"],
            },
        )
    )
    return cases


def _existence_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    question = "平台有 user_gender 这个特征吗？"
    index = 0
    understanding = _understanding(aspects=("existence",))

    existence_expect: dict[str, dict[str, Any]] = {
        "hit": {
            "outcome": "ANSWER",
            "claim_kinds": ["existence"],
            "evidence_kinds": ["CATALOG_RECORD", "CATALOG_COVERAGE"],
            "answer_contains": ["【存在性核验】user_gender", "快照版本：snap_1"],
        },
        "not_found": {
            "outcome": "ANSWER",
            "claim_kinds": ["existence"],
            "evidence_kinds": ["CATALOG_COVERAGE"],
            "answer_contains": ["不在权威特征目录的本次完整查询范围内"],
        },
        "insufficient_coverage": {
            "outcome": "DEGRADED",
            "answer_contains": ["权威目录覆盖不完整"],
        },
        "not_configured": {"outcome": "DEGRADED", "answer_contains": ["所需工具未配置"]},
        "timeout": {"outcome": "DEGRADED", "answer_contains": ["权威目录查询超时"]},
        "denied": {"outcome": "DEGRADED", "answer_contains": ["权威目录拒绝了本次访问"]},
        "failed": {"outcome": "DEGRADED", "answer_contains": ["权威目录暂不可用"]},
        "invalid_input": {
            "outcome": "DEGRADED",
            "answer_contains": ["目录查询参数无效"],
        },
        "response_too_large": {
            "outcome": "DEGRADED",
            "answer_contains": ["权威目录响应超出限制"],
        },
        "missing_snapshot": {
            "outcome": "DEGRADED",
            "answer_contains": ["权威目录未返回快照版本"],
        },
    }
    for mode, expected in existence_expect.items():
        index += 1
        expect = {
            "template": "EXISTENCE",
            "rag_calls": 0,
            "catalog_calls": 0 if mode == "not_configured" else 1,
            "claim_kinds": expected.get("claim_kinds", []),
            "evidence_kinds": expected.get("evidence_kinds", []),
            "outcome": expected["outcome"],
            "answer_contains": expected["answer_contains"],
            "answer_excludes": ["不存在"],
        }
        cases.append(
            _case(
                f"E{index:02d}-{mode}",
                question,
                understanding=understanding,
                catalog=_catalog(mode),
                expect=expect,
            )
        )

    # 范围不含 PLATFORM_API → 策略层直接拒答，不发起目录调用。
    index += 1
    cases.append(
        _case(
            f"E{index:02d}-scope-denied",
            question,
            understanding=understanding,
            principal={"allowed_source_types": NO_PLATFORM_API_SCOPE},
            catalog=_catalog("hit"),
            expect={
                "outcome": "DECLINE",
                "template": "DECLINE",
                "rag_calls": 0,
                "catalog_calls": 0,
                "answer_contains": ["没有访问所需知识范围的权限"],
                "answer_excludes": ["不存在"],
            },
        )
    )

    # 存在性问题但没有特征名 → 固定澄清，不查目录。
    index += 1
    cases.append(
        _case(
            f"E{index:02d}-missing-subject",
            "平台有这个特征吗？",
            understanding=_understanding(aspects=("existence",), ref=None),
            catalog=_catalog("hit"),
            expect={
                "outcome": "CLARIFY",
                "template": "CLARIFY",
                "rag_calls": 0,
                "catalog_calls": 0,
                "answer_contains": ["请提供要查询的特征名或字段名"],
            },
        )
    )
    return cases


def _sop_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    index = 0
    scenarios = {
        "register_feature": ("ANSWER", ["【流程说明】", "飞书手册：https://"]),
        "change_definition": ("ANSWER", ["【流程说明】", "飞书手册：https://"]),
        "request_permission": ("ANSWER", ["【流程说明】", "飞书手册：https://"]),
        "oncall": ("DEGRADED", ["暂无流程记录"]),
        "other": ("DEGRADED", ["暂无流程记录"]),
    }
    for scenario, (outcome, contains) in scenarios.items():
        index += 1
        cases.append(
            _case(
                f"S{index:02d}-{scenario}",
                "我要把一张离线表注册成线上特征，流程是什么？",
                understanding=_understanding(
                    task_intent="feature_requirement",
                    aspects=(),
                    ref=None,
                    sop_scenario=scenario,
                ),
                expect={
                    "outcome": outcome,
                    "template": "SOP",
                    "rag_calls": 0,
                    "catalog_calls": 0,
                    "claim_kinds": ["usage"] if outcome == "ANSWER" else [],
                    "evidence_kinds": ["SOP_RECORD"] if outcome == "ANSWER" else [],
                    "answer_contains": contains,
                    "answer_excludes": ["不存在"],
                },
            )
        )

    # 范围不含 SOP → 拒答。
    index += 1
    cases.append(
        _case(
            f"S{index:02d}-scope-denied",
            "我要把一张离线表注册成线上特征，流程是什么？",
            understanding=_understanding(
                task_intent="feature_requirement",
                aspects=(),
                ref=None,
                sop_scenario="register_feature",
            ),
            principal={"allowed_source_types": NO_SOP_SCOPE},
            expect={
                "outcome": "DECLINE",
                "template": "DECLINE",
                "rag_calls": 0,
                "catalog_calls": 0,
                "answer_contains": ["没有访问所需知识范围的权限"],
            },
        )
    )
    return cases


def _decision_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    index = 0

    clarify_reasons = {
        "missing_subject": "请提供要查询的特征名或字段名",
        "multiple_names": "一次请只查询一个特征",
        "mixed_aspects": "一次请只查询一个特征或一个方面",
        "ambiguous_ref": "无法确定你指的是哪个特征",
    }
    for reason, text in clarify_reasons.items():
        index += 1
        cases.append(
            _case(
                f"D{index:02d}-clarify-{reason}",
                "这个特征的口径是什么？",
                understanding=_understanding(
                    ref=None,
                    needs_clarification=True,
                    clarification_reason=reason,
                ),
                expect={
                    "outcome": "CLARIFY",
                    "template": "CLARIFY",
                    "rag_calls": 0,
                    "catalog_calls": 0,
                    "answer_contains": [text],
                },
            )
        )

    # 澄清两次仍失败 → 转人工。
    index += 1
    cases.append(
        _case(
            f"D{index:02d}-clarification-failed",
            "还是没说清楚",
            understanding=_understanding(ref=None),
            signals={"clarification_failures": 2},
            expect={
                "outcome": "HANDOFF",
                "template": "HANDOFF",
                "rag_calls": 0,
                "catalog_calls": 0,
                "answer_contains": ["多次澄清仍未确认问题"],
            },
        )
    )

    decline_cases = {
        "out-of-scope": (
            _understanding(ref=None, out_of_scope=True),
            "不在当前服务范围内",
        ),
        "unsupported": (
            _understanding(task_intent="unsupported", aspects=(), ref=None),
            "超出当前能力范围",
        ),
        "business-query": (
            _understanding(task_intent="business_query", aspects=(), ref=None),
            "暂不支持直接查询数据",
        ),
        "scope-empty": (
            _understanding(),
            "没有可用的知识范围",
        ),
    }
    for name, (understanding, text) in decline_cases.items():
        index += 1
        principal = (
            {"permission_codes": [], "allowed_source_types": []}
            if name == "scope-empty"
            else None
        )
        cases.append(
            _case(
                f"D{index:02d}-decline-{name}",
                "帮我查一下这个数",
                understanding=understanding,
                principal=principal,
                expect={
                    "outcome": "DECLINE",
                    "template": "DECLINE",
                    "rag_calls": 0,
                    "catalog_calls": 0,
                    "answer_contains": [text],
                    "answer_excludes": ["不存在"],
                },
            )
        )

    handoff_cases = {
        "explicit": (
            "这个问题请转人工处理",
            _understanding(),
            None,
            "已为你转接人工",
        ),
        "precondition-blocked": (
            "user_gender 的定义是什么？",
            _understanding(),
            {"precondition_blocked": True},
            "不在自动应答的服务范围内",
        ),
        "high-risk-unavailable": (
            "平台有 user_gender 吗？",
            _understanding(aspects=("existence",)),
            {"catalog_available": False, "retrieval_available": False},
            "已转人工确认",
        ),
    }
    for name, (question, understanding, signals, text) in handoff_cases.items():
        index += 1
        cases.append(
            _case(
                f"D{index:02d}-handoff-{name}",
                question,
                understanding=understanding,
                signals=signals,
                expect={
                    "outcome": "HANDOFF",
                    "template": "HANDOFF",
                    "rag_calls": 0,
                    "catalog_calls": 0,
                    "answer_contains": [text],
                    "answer_excludes": ["不存在"],
                },
            )
        )

    index += 1
    cases.append(
        _case(
            f"D{index:02d}-smalltalk",
            "你好",
            understanding=_understanding(
                task_intent="smalltalk", aspects=(), ref=None
            ),
            expect={
                "outcome": "ANSWER",
                "template": "SMALLTALK",
                "rag_calls": 0,
                "catalog_calls": 0,
                "claim_kinds": ["user_requirement"],
                "evidence_kinds": ["USER_INPUT"],
                "answer_contains": ["我是特征平台助手"],
            },
        )
    )
    return cases


def build_cases() -> list[dict[str, Any]]:
    return [
        *_consultation_cases(),
        *_existence_cases(),
        *_sop_cases(),
        *_decision_cases(),
    ]


def load_legacy_cases(path: Path = DEFAULT_OUTPUT) -> list[dict[str, Any]]:
    """保留手写的 L3-* 基线用例：其 id 被失败归因与历史报告引用。"""

    if not path.exists():
        return []
    legacy: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        if str(case.get("id") or "").startswith("L3-"):
            legacy.append(case)
    return legacy


def main() -> int:
    legacy = load_legacy_cases()
    cases = legacy + build_cases()
    DEFAULT_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUTPUT.write_text(
        "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases),
        encoding="utf-8",
    )
    print(
        f"wrote {len(cases)} cases "
        f"({len(legacy)} legacy + {len(cases) - len(legacy)} matrix) -> {DEFAULT_OUTPUT}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
