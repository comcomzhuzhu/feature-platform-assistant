"""把 SOP 手册导出为 KB 可导入的 chunk（S2；本卡不接真实 KB）。

切片策略：**每个 scenario 一条 chunk**，结构化字段完整保留，避免步骤被拆散。
cb 字段映射：source_type=SOP、source_id=sop:<scenario>、doc_version=source_version、
visibility/trust 沿用数据；正文包含 title + prerequisites + required_fields + steps + entry_url。

用法::

    .\\.venv\\Scripts\\python.exe -m datasets.scripts.import_sop
    .\\.venv\\Scripts\\python.exe -m datasets.scripts.import_sop \\
        --output datasets/sop/sop_chunks_kb.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ai_service.tools.rag import SOP_COLLECTION_PLACEHOLDER

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPO_ROOT / "datasets" / "sop" / "feature_platform_sop.jsonl"


class ImportSopError(RuntimeError):
    """输入缺失或格式非法。"""


def _text(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _text_list(row: dict[str, Any], key: str) -> list[str]:
    value = row.get(key)
    if not isinstance(value, list):
        return []
    return [
        item.strip() for item in value if isinstance(item, str) and item.strip()
    ]


def load_rows(path: Path = DEFAULT_INPUT) -> list[dict[str, Any]]:
    if not path.exists():
        raise ImportSopError(f"SOP 数据不存在：{path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ImportSopError(f"{path}:{line_no} 不是合法 JSON：{exc}") from exc
        if not isinstance(row, dict):
            raise ImportSopError(f"{path}:{line_no} 不是 JSON 对象")
        rows.append(row)
    return rows


def chunk_text(row: dict[str, Any]) -> str:
    """chunk 正文必须能还原流程，不依赖外部字段。"""

    lines = [
        f"标题：{_text(row, 'title')}",
        f"场景：{_text(row, 'scenario')}",
    ]
    prerequisites = _text_list(row, "prerequisites")
    if prerequisites:
        lines.append("前置条件：")
        lines.extend(f"- {item}" for item in prerequisites)
    required_fields = _text_list(row, "required_fields")
    if required_fields:
        lines.append("必填项：")
        lines.extend(f"- {item}" for item in required_fields)
    steps = _text_list(row, "steps")
    if steps:
        lines.append("步骤：")
        lines.extend(
            f"{index}. {item}" for index, item in enumerate(steps, start=1)
        )
    entry_url = _text(row, "entry_url")
    if entry_url:
        lines.append(f"入口链接：{entry_url}")
    owner_role = _text(row, "owner_role")
    if owner_role:
        lines.append(f"负责人角色：{owner_role}")
    note = _text(row, "note")
    if note:
        lines.append(f"备注：{note}")
    return "\n".join(lines)


def build_chunks(
    rows: list[dict[str, Any]],
    *,
    collection: str = SOP_COLLECTION_PLACEHOLDER,
    include_non_active: bool = False,
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for row in rows:
        scenario = _text(row, "scenario")
        title = _text(row, "title")
        source_version = _text(row, "source_version")
        status = _text(row, "status") or "DRAFT"
        if not scenario or not title or not source_version:
            continue
        if not include_non_active and status != "ACTIVE":
            continue
        source_id = f"sop:{scenario}"
        chunks.append(
            {
                "chunk_id": source_id,
                "collection": collection,
                "source_type": "SOP",
                "source_id": source_id,
                "doc_version": source_version,
                "title": title,
                "content": chunk_text(row),
                "visibility": _text(row, "visibility") or "INTERNAL",
                "trust": _text(row, "trust") or "unverified",
                "metadata": {
                    "scenario": scenario,
                    "status": status,
                    "owner_role": _text(row, "owner_role"),
                    "entry_url": _text(row, "entry_url"),
                    "required_fields": _text_list(row, "required_fields"),
                    "steps": _text_list(row, "steps"),
                    "prerequisites": _text_list(row, "prerequisites"),
                },
            }
        )
    return chunks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SOP 手册导出为 KB chunk")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="输出 JSONL；缺省写 stdout",
    )
    parser.add_argument("--collection", default=SOP_COLLECTION_PLACEHOLDER)
    parser.add_argument(
        "--include-non-active",
        action="store_true",
        help="同时导出 DRAFT 等未发布记录（默认只导出 ACTIVE）",
    )
    args = parser.parse_args(argv)

    try:
        rows = load_rows(args.input)
    except ImportSopError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    chunks = build_chunks(
        rows,
        collection=args.collection,
        include_non_active=args.include_non_active,
    )
    body = "\n".join(
        json.dumps(chunk, ensure_ascii=False) for chunk in chunks
    )
    if args.output is None:
        print(body)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body + ("\n" if body else ""), encoding="utf-8")
        print(
            f"已导出 {len(chunks)} 条 chunk 到 {args.output}", file=sys.stderr
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
