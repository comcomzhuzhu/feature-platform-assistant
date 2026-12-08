"""SOP 流程知识的固定模板渲染。

流程答案必须由模板产生：场景、责任角色、入口链接、必填项与步骤全部来自 SOP 记录，
模型不得自由生成流程步骤。渲染结果不携带引用标记，由上层按需附加来源定位。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

SOP_SCENARIOS = (
    "NO_FEATURE",
    "REGISTER_EXISTING",
    "SPEC_CHANGE",
    "ACCESS_APPLY",
)

_DRAFT_HINT = "（草稿，待确认）"


class SopRecord(BaseModel):
    """一条 SOP 记录；字段缺失时保持为空，渲染时如实标注待确认。"""

    model_config = ConfigDict(extra="ignore")

    scenario: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(default="", max_length=12000)
    owner_role: str = Field(default="", max_length=255)
    entry_url: str | None = Field(default=None, max_length=1024)
    required_fields: list[str] = Field(default_factory=list, max_length=50)
    steps: list[str] = Field(default_factory=list, max_length=30)
    prerequisites: list[str] = Field(default_factory=list, max_length=30)
    status: str = Field(default="DRAFT", max_length=32)
    source_id: str = Field(default="", max_length=255)
    source_version: str | None = Field(default=None, max_length=64)


@dataclass
class RenderedSop:
    """模板渲染结果。"""

    scenario: str
    text: str
    is_draft: bool
    missing_fields: list[str] = field(default_factory=list)


def _is_draft(record: SopRecord) -> bool:
    return record.status.upper() != "CONFIRMED"


def _section(title: str, items: list[str], *, numbered: bool) -> list[str]:
    if not items:
        return [f"{title}：待确认"]
    lines = [f"{title}："]
    for index, item in enumerate(items, start=1):
        prefix = f"{index}. " if numbered else "- "
        lines.append(f"{prefix}{item}")
    return lines


def render_sop(record: SopRecord) -> RenderedSop:
    """把一条 SOP 记录渲染为固定结构文本。

    草稿状态会在标题与角色处标注「待确认」，避免把占位内容当作正式流程输出。
    """
    is_draft = _is_draft(record)
    missing: list[str] = []
    if not record.owner_role.strip():
        missing.append("owner_role")
    if not record.entry_url:
        missing.append("entry_url")
    if not record.required_fields:
        missing.append("required_fields")
    if not record.steps:
        missing.append("steps")

    title = record.title + (_DRAFT_HINT if is_draft else "")
    lines = [f"【{record.scenario}】{title}"]
    if is_draft:
        lines.append("以下流程为草稿，角色、入口与必填项尚未确认，请以正式文档为准。")
    lines.append(f"责任角色：{record.owner_role or '待确认'}")
    lines.append(f"入口链接：{record.entry_url or '待确认'}")
    lines.extend(_section("前置条件", record.prerequisites, numbered=False))
    lines.extend(_section("必填项", record.required_fields, numbered=False))
    lines.extend(_section("步骤", record.steps, numbered=True))
    if record.content.strip():
        lines.append("说明：" + record.content.strip())
    return RenderedSop(
        scenario=record.scenario,
        text="\n".join(lines),
        is_draft=is_draft,
        missing_fields=missing,
    )
