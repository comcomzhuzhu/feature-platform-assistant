"""本地 SOP 手册供给（S2）：真实 KB 接入前的唯一 SOP 数据源。

设计依据：``docs/agent-runtime-selection.md`` §7。

- 计划仍是 ``[rag] + source_types=[SOP]``，但执行层对 SOP 步骤不发起外部 RAG；
- 按 ``scenario`` 精确读取 ``datasets/sop/feature_platform_sop.jsonl``；
- 无匹配、非 ACTIVE、unverified 或 RESTRICTED 记录一律返回 EMPTY，不伪造内容；
- 真实 KB 接入后把本模块替换为 RAG 召回。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.policy.sop import (
    SOP_HANDBOOK_SCENARIO_BY_SOP,
    SOP_SCENARIO_BY_QUERY,
)
from ai_service.tools.base import CoverageState, ToolResult, ToolStatus
from ai_service.utils import utcnow

logger = logging.getLogger(__name__)

DEFAULT_SOP_PATH = (
    Path(__file__).resolve().parents[2]
    / "datasets"
    / "sop"
    / "feature_platform_sop.jsonl"
)
SOP_SOURCE_PREFIX = "sop:"


@dataclass(frozen=True)
class SopRecord:
    """一条手册记录；字段与 ``feature_platform_sop.jsonl`` 对齐。"""

    scenario: str
    title: str
    content: str
    owner_role: str
    entry_url: str | None
    required_fields: tuple[str, ...]
    steps: tuple[str, ...]
    prerequisites: tuple[str, ...]
    trust: str
    visibility: str
    source_version: str
    status: str
    note: str

    @property
    def is_servable(self) -> bool:
        """只服务已发布、可引用且非受限的记录。"""

        return (
            self.status == "ACTIVE"
            and self.trust != Trust.UNVERIFIED.value
            and self.visibility != Visibility.RESTRICTED.value
        )


def _text(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _text_list(row: dict[str, Any], key: str) -> tuple[str, ...]:
    value = row.get(key)
    if not isinstance(value, list):
        return ()
    return tuple(
        item.strip() for item in value if isinstance(item, str) and item.strip()
    )


def _record_from_row(row: dict[str, Any]) -> SopRecord | None:
    scenario = _text(row, "scenario")
    title = _text(row, "title")
    source_version = _text(row, "source_version")
    if not scenario or not title or not source_version:
        return None
    entry_url = _text(row, "entry_url") or None
    if entry_url and not entry_url.startswith(("http://", "https://")):
        logger.warning("忽略非法 SOP entry_url：scenario=%s", scenario)
        entry_url = None
    return SopRecord(
        scenario=scenario,
        title=title,
        content=_text(row, "content"),
        owner_role=_text(row, "owner_role"),
        entry_url=entry_url,
        required_fields=_text_list(row, "required_fields"),
        steps=_text_list(row, "steps"),
        prerequisites=_text_list(row, "prerequisites"),
        trust=_text(row, "trust") or Trust.UNVERIFIED.value,
        visibility=_text(row, "visibility") or Visibility.INTERNAL.value,
        source_version=source_version,
        status=_text(row, "status") or "DRAFT",
        note=_text(row, "note"),
    )


def load_sop_records(path: Path | None = None) -> dict[str, SopRecord]:
    """按 scenario 加载手册；文件缺失或坏行不抛异常，避免打断 Agent。"""

    source = path or DEFAULT_SOP_PATH
    if not source.exists():
        logger.warning("SOP 手册不存在：%s", source)
        return {}
    records: dict[str, SopRecord] = {}
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        logger.warning("SOP 手册读取失败：%s", exc)
        return {}
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("SOP 手册第 %s 行不是合法 JSON，已跳过", line_no)
            continue
        if not isinstance(row, dict):
            continue
        record = _record_from_row(row)
        if record is None:
            logger.warning("SOP 手册第 %s 行缺少必要字段，已跳过", line_no)
            continue
        records[record.scenario] = record
    return records


def format_sop_record(record: SopRecord) -> str:
    """把手册记录格式化为确定性证据文本；不添加记录之外的事实。"""

    lines = [f"标题：{record.title}", f"场景：{record.scenario}"]
    if record.prerequisites:
        lines.append("前置条件：")
        lines.extend(f"- {item}" for item in record.prerequisites)
    if record.required_fields:
        lines.append("必填项：")
        lines.extend(f"- {item}" for item in record.required_fields)
    if record.steps:
        lines.append("步骤：")
        lines.extend(f"{index}. {item}" for index, item in enumerate(record.steps, 1))
    if record.entry_url:
        lines.append(f"入口链接：{record.entry_url}")
    if record.owner_role:
        lines.append(f"负责人角色：{record.owner_role}")
    if record.note:
        lines.append(f"备注：{record.note}")
    return "\n".join(lines)[:12000]


class LocalSopSource:
    """按计划里的 SOP 模板查询词定位本地手册记录。"""

    def __init__(
        self,
        path: Path | None = None,
        *,
        records: dict[str, SopRecord] | None = None,
    ) -> None:
        self._path = path or DEFAULT_SOP_PATH
        self._records = records
        self._loaded = records is not None

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._records = load_sop_records(self._path)
        self._loaded = True

    def get_by_query(self, query: str) -> SopRecord | None:
        """模板查询词 → 理解场景 → 手册场景 → 记录；未映射返回 None。"""

        sop_scenario = SOP_SCENARIO_BY_QUERY.get(query.strip())
        if sop_scenario is None:
            return None
        handbook_scenario = SOP_HANDBOOK_SCENARIO_BY_SOP.get(sop_scenario)
        if handbook_scenario is None:
            return None
        self._ensure_loaded()
        record = (self._records or {}).get(handbook_scenario)
        if record is None or not record.is_servable:
            return None
        return record

    def resolve(self, query: str) -> ToolResult:
        """执行层入口：命中返回 SOP_RECORD 证据，未命中返回 EMPTY。"""

        record = self.get_by_query(query)
        if record is None:
            return ToolResult(
                tool="rag",
                status=ToolStatus.EMPTY,
                coverage=CoverageState.COMPLETE,
                diagnostics={"source": "local_sop", "reason": "SOP_NOT_FOUND"},
            )
        return ToolResult(
            tool="rag",
            status=ToolStatus.OK,
            evidence=(self._evidence(record),),
            coverage=CoverageState.COMPLETE,
            diagnostics={
                "source": "local_sop",
                "scenario": record.scenario,
                "source_version": record.source_version,
            },
        )

    @staticmethod
    def _evidence(record: SopRecord) -> Evidence:
        try:
            trust = Trust(record.trust)
        except ValueError:
            trust = Trust.UNVERIFIED
        try:
            visibility = Visibility(record.visibility)
        except ValueError:
            visibility = Visibility.INTERNAL
        return Evidence(
            evidence_id="ev_sop_1",
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            source_id=f"{SOP_SOURCE_PREFIX}{record.scenario}",
            source_version=record.source_version,
            visibility=visibility,
            trust=trust,
            observed_at=utcnow(),
            snippet=format_sop_record(record),
            title=record.title or None,
            sop_scenario=record.scenario,
            owner_role=record.owner_role or None,
            entry_url=record.entry_url,
            required_fields=list(record.required_fields),
            steps=list(record.steps),
            prerequisites=list(record.prerequisites),
            sop_status=record.status or None,
            sop_trust=record.trust or None,
        )
