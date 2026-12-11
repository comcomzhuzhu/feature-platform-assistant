"""把导出的表格、代码/SQL 与工单记录转换为特征知识切片。

只做本地、确定性的解析，不执行 SQL、不访问生产系统、不调用 LLM。
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

from com.shizhuang.kb.feature_knowledge.schemas import (
    FeatureKnowledgeRecord,
    ImportFailure,
    clean_text,
    content_hash,
    normalize_name,
)

# canonical field -> 常见导出列名；匹配时忽略空格、下划线、括号与大小写。
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "feature_name": ("feature_name", "feature", "name", "特征名", "特征名称", "字段名", "指标名"),
    "feature_id": ("feature_id", "feature_key_id", "特征ID", "特征id", "特征唯一标识"),
    "display_name": ("display_name", "chinese_name", "中文名", "中文名称", "特征中文名"),
    "aliases": ("aliases", "alias", "别名", "特征别名", "英文名"),
    "definition": ("definition", "description", "meaning", "口径", "特征口径", "含义", "特征含义", "定义", "特征描述"),
    "unit": ("unit", "单位", "量纲"),
    "data_type": ("data_type", "type", "数据类型", "字段类型"),
    "grain": ("grain", "granularity", "粒度", "统计粒度"),
    "window": ("window", "time_window", "窗口", "统计窗口"),
    "source_table": ("source_table", "table", "上游表", "来源表", "源表", "数据表"),
    "source_field": ("source_field", "field", "上游字段", "来源字段", "源字段"),
    "processing_logic": ("processing_logic", "logic", "sql", "加工逻辑", "计算逻辑", "加工代码", "口径SQL", "特征SQL"),
    "owner": ("owner", "负责人", "特征负责人", "维护人"),
    "feature_domain": ("feature_domain", "domain", "业务域", "所属域", "特征域"),
    "resource_id": ("resource_id", "资源ID", "特征集", "所属特征表"),
    "doc_url": ("doc_url", "url", "链接", "文档链接", "详情链接"),
    "updated_at": ("updated_at", "update_time", "更新时间", "修改时间"),
    "version": ("version", "版本", "资料版本"),
    "trust": ("trust", "可信等级", "确认状态"),
    "visibility": ("visibility", "可见范围", "权限级别"),
    "status": ("status", "状态"),
}

_REQUIRED_COLUMNS = ("feature_name", "definition")
_IGNORED_METADATA = {
    "feature_name", "feature_id", "display_name", "aliases", "definition", "unit", "data_type", "grain", "window",
    "source_table", "source_field", "processing_logic", "owner", "feature_domain",
    "resource_id", "doc_url", "updated_at", "version", "trust", "visibility", "status",
}
_FEATURE_LIST_SPLIT = re.compile(r"[,，;；|、\n]+")
_CODE_NAME_DECLARATION = re.compile(
    r"(?:feature(?:_name|s)?|特征名(?:称)?)\s*[:=]\s*([A-Za-z_][A-Za-z0-9_]*(?:\s*[,，;；]\s*[A-Za-z_][A-Za-z0-9_]*)*)",
    re.IGNORECASE,
)
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "dist", "build"}
_MAX_CODE_FILE_BYTES = 2 * 1024 * 1024
_MAX_CODE_CHARS = 6000
_CODE_CHUNK_OVERLAP_LINES = 3


class TableMappingError(ValueError):
    """表格缺少必要列或映射不合法。"""


def _norm_header(value: Any) -> str:
    return re.sub(r"[\s_\-()（）\[\]【】./:：]+", "", clean_text(value)).lower()


def resolve_column_mapping(
    headers: Iterable[str], explicit: dict[str, str] | None = None
) -> dict[str, str]:
    """返回 canonical 字段到真实列名的映射。

    explicit 的值是真实表头，不是 canonical 别名；未提供的字段才走自动别名。
    """
    actual = {_norm_header(header): header for header in headers}
    mapping: dict[str, str] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        candidates = [explicit[canonical]] if explicit and canonical in explicit else list(aliases)
        for candidate in candidates:
            key = _norm_header(candidate)
            if key in actual:
                mapping[canonical] = actual[key]
                break
    missing = [field for field in _REQUIRED_COLUMNS if field not in mapping]
    if missing:
        raise TableMappingError(
            f"缺少必要列 {missing}；实际表头={list(headers)}；请通过 column_map 显式指定"
        )
    return mapping


def read_table(path: str | Path, *, sheet_name: str | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    """读取 CSV 或 XLSX 第一张/指定工作表，保留原始列名。"""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise TableMappingError("CSV 没有表头")
            return list(reader.fieldnames), [dict(row) for row in reader]
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - 依赖声明后由正常环境覆盖
            raise TableMappingError("读取 XLSX 需要 openpyxl") from exc
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            worksheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
            rows = worksheet.iter_rows(values_only=True)
            headers = [clean_text(value) for value in next(rows)]
            if not any(headers):
                raise TableMappingError("XLSX 没有表头")
            records = [
                {headers[index]: value for index, value in enumerate(values) if index < len(headers)}
                for values in rows
                if any(value is not None for value in values)
            ]
            return headers, records
        finally:
            workbook.close()
    raise TableMappingError(f"不支持的表格类型：{path.suffix}")


def _split_names(value: Any) -> list[str]:
    return [item.strip() for item in _FEATURE_LIST_SPLIT.split(clean_text(value)) if item.strip()]


def _row_trust(row: dict[str, Any], mapping: dict[str, str]) -> str:
    status = clean_text(row.get(mapping.get("status", ""))) if "status" in mapping else ""
    if any(word in status for word in ("待确认", "草稿", "draft")):
        return "unverified"
    explicit = clean_text(row.get(mapping.get("trust", ""))) if "trust" in mapping else ""
    if explicit.lower() in {"authoritative", "trusted", "unverified"}:
        return explicit.lower()
    return "trusted"


def table_records(
    path: str | Path,
    *,
    column_map: dict[str, str] | None = None,
    default_domain: str = "",
    default_visibility: str = "INTERNAL",
    source_version: str | None = None,
    sheet_name: str | None = None,
    source_root: str | Path | None = None,
) -> tuple[list[FeatureKnowledgeRecord], list[ImportFailure]]:
    """将一张特征元数据表转换为“一特征一档案”的记录。"""
    path = Path(path)
    headers, rows = read_table(path, sheet_name=sheet_name)
    mapping = resolve_column_mapping(headers, column_map)
    version = source_version or hashlib.sha256(path.read_bytes()).hexdigest()
    relative_name = _relative_path(path, Path(source_root) if source_root else None)
    records: list[FeatureKnowledgeRecord] = []
    failures: list[ImportFailure] = []
    seen_sources: dict[str, int] = {}

    for row_number, row in enumerate(rows, start=2):
        try:
            def get(field: str, current_row: dict[str, Any] = row) -> str:
                return clean_text(current_row.get(mapping[field])) if field in mapping else ""

            names = _split_names(get("feature_name"))
            if not names:
                failures.append(ImportFailure(row=row_number, source=path.name, error="特征名为空"))
                continue
            definition = get("definition")
            if not definition:
                failures.append(ImportFailure(row=row_number, source=path.name, error="特征含义为空"))
                continue
            primary_name = names[0]
            source_key = f"TABLE:{relative_name}:{normalize_name(primary_name)}"
            if source_key in seen_sources:
                failures.append(
                    ImportFailure(
                        row=row_number,
                        source=path.name,
                        error=f"特征名重复，首次出现在第 {seen_sources[source_key]} 行",
                    )
                )
                continue
            seen_sources[source_key] = row_number
            aliases = _split_names(get("aliases")) + names[1:]
            known_values = {field: get(field) for field in mapping}
            lines = [f"特征名：{primary_name}", f"特征含义：{definition}"]
            labels = {
                "unit": "单位", "data_type": "数据类型", "grain": "统计粒度",
                "window": "统计窗口", "source_table": "来源表", "source_field": "来源字段",
                "feature_id": "特征ID", "display_name": "中文名",
                "processing_logic": "加工逻辑/代码", "owner": "负责人",
                "updated_at": "更新时间", "version": "资料版本", "status": "状态",
            }
            for field, label in labels.items():
                if known_values.get(field):
                    lines.append(f"{label}：{known_values[field]}")
            mapped_actual = set(mapping.values())
            extras = {
                header: value
                for header, value in row.items()
                if header not in mapped_actual and clean_text(value)
            }
            if extras:
                lines.append("其他原始资料：" + json.dumps(extras, ensure_ascii=False, default=str))
            domain = get("feature_domain") or default_domain
            resource_id = get("resource_id") or get("source_table") or f"TABLE:{path.stem}"
            record = FeatureKnowledgeRecord(
                source_type="MANUAL",
                source_id=source_key,
                source_version=version,
                title=primary_name,
                content="\n".join(lines),
                chunk_id="profile",
                feature_id=get("feature_id"),
                display_name=get("display_name"),
                status=get("status") or "UNKNOWN",
                feature_names=names,
                aliases=aliases,
                feature_domain=domain,
                resource_id=resource_id,
                owner=get("owner"),
                doc_url=get("doc_url"),
                trust=_row_trust(row, mapping),  # type: ignore[arg-type]
                visibility=get("visibility") or default_visibility,  # type: ignore[arg-type]
                updated_at=get("updated_at") or version,
                metadata={
                    "file_name": path.name,
                    "relative_path": relative_name,
                    "row_number": row_number,
                    "column_map": mapping,
                    "extra": extras,
                },
            )
            records.append(record)
        except Exception as exc:  # noqa: BLE001 - 单行失败必须汇入导入报告
            failures.append(ImportFailure(row=row_number, source=path.name, error=str(exc)[:500]))
    return records, failures


def _relative_path(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return path.name


def _code_chunks(text: str) -> list[tuple[int, int, str]]:
    """按行打包，尽量不跨行截断；每片保留起止行号。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    chunks: list[tuple[int, int, str]] = []
    start = 0
    while start < len(lines):
        end = start
        size = 0
        while end < len(lines):
            next_size = size + len(lines[end]) + 1
            if end > start and next_size > _MAX_CODE_CHARS:
                break
            size = next_size
            end += 1
        if end == start:  # 单行超长也要切，避免死循环
            end = start + 1
        chunk_lines = lines[start:end]
        chunks.append((start + 1, end, "\n".join(chunk_lines)))
        if end >= len(lines):
            break
        start = max(start + 1, end - _CODE_CHUNK_OVERLAP_LINES)
    return chunks


def code_records(
    paths: Iterable[str | Path],
    *,
    root: str | Path | None = None,
    source_type: str = "SQL",
    commit: str | None = None,
    default_domain: str = "",
    feature_names: list[str] | None = None,
) -> tuple[list[FeatureKnowledgeRecord], list[ImportFailure]]:
    """读取代码/SQL 文件并保留路径、行号和版本；不执行文件内容。"""
    if source_type not in {"CODE", "SQL"}:
        raise ValueError("source_type 只能是 CODE 或 SQL")
    root_path = Path(root) if root else None
    files: list[Path] = []
    failures: list[ImportFailure] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(
                item for item in path.rglob("*")
                if item.is_file() and not any(part in _SKIP_DIRS for part in item.parts)
            )
        elif path.is_file():
            files.append(path)
        else:
            failures.append(ImportFailure(row="-", source=str(raw), error="路径不存在"))

    if feature_names and len(set(files)) != 1:
        raise ValueError("--feature-name 仅允许用于单个代码/SQL 文件；目录请在各文件内声明特征名，或逐文件导入")

    records: list[FeatureKnowledgeRecord] = []
    for path in sorted(set(files)):
        if path.stat().st_size > _MAX_CODE_FILE_BYTES:
            failures.append(ImportFailure(row="-", source=str(path), error="文件超过 2MB 限制"))
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            relative = _relative_path(path, root_path)
            version = commit or content_hash(text)
            # 注释或配置中的 feature_name 声明用于增强精确召回。
            names = list(feature_names or [])
            for match in _CODE_NAME_DECLARATION.finditer(text):
                names.extend(_split_names(match.group(1)))
            for start, end, chunk in _code_chunks(text):
                records.append(
                    FeatureKnowledgeRecord(
                        source_type=source_type,  # type: ignore[arg-type]
                        source_id=f"{source_type}:{relative}",
                        source_version=version,
                        title=relative,
                        content=f"文件：{relative}\n行号：{start}-{end}\n```{source_type.lower()}\n{chunk}\n```",
                        chunk_id=f"L{start}-{end}",
                        feature_names=names,
                        feature_domain=default_domain,
                        resource_id=relative,
                        trust="trusted",
                        metadata={"path": relative, "line_start": start, "line_end": end, "commit": commit or ""},
                    )
                )
        except Exception as exc:  # noqa: BLE001 - 单文件失败必须汇入导入报告
            # 单个文件解析/契约失败不应中断整批资料；调用方根据报告处理。
            failures.append(
                ImportFailure(row="-", source=str(path), error=f"{type(exc).__name__}: {str(exc)[:400]}")
            )
    return records, failures


def ticket_records(
    path: str | Path,
    *,
    default_domain: str = "",
) -> tuple[list[FeatureKnowledgeRecord], list[ImportFailure]]:
    """读取 JSON 数组/JSONL 工单；只有明确解决或 confirmed 的结论可 trusted。"""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    try:
        payload = json.loads(text)
        items = payload if isinstance(payload, list) else payload.get("tickets", [])
    except json.JSONDecodeError:
        items = [json.loads(line) for line in text.splitlines() if line.strip()]

    records: list[FeatureKnowledgeRecord] = []
    failures: list[ImportFailure] = []
    for index, item in enumerate(items, start=1):
        try:
            ticket_id = clean_text(item.get("ticket_id") or item.get("id") or item.get("conversation_id"))
            if not ticket_id:
                raise ValueError("缺少 ticket_id/id/conversation_id")
            question = clean_text(item.get("question") or item.get("title") or item.get("summary"))
            detail = clean_text(item.get("detail") or item.get("context") or "")
            human_resolution = clean_text(
                item.get("resolution") or item.get("human_resolution") or item.get("值班结论")
            )
            raw_answer = clean_text(item.get("answer") or "")
            explicit_confirmation = item.get("confirmed")
            explicit_true = explicit_confirmation is True or str(explicit_confirmation).lower() in {
                "true", "1", "yes", "是", "已确认",
            }
            explicit_false = explicit_confirmation is False or str(explicit_confirmation).lower() in {
                "false", "0", "no", "否", "未确认",
            }
            status = clean_text(item.get("status"))
            resolved = status.upper() in {"RESOLVED", "CLOSED", "SOLVED", "已解决", "已关闭"}
            confirmed = not explicit_false and (
                explicit_true or (bool(human_resolution) and resolved)
            )
            resolution = human_resolution or (raw_answer if explicit_true else "")
            discussion = raw_answer if not resolution else ""
            if not resolution and not detail and not question and not discussion:
                raise ValueError("问题、上下文和结论均为空")
            version = clean_text(item.get("version") or item.get("resolved_at")) or content_hash(
                json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
            )
            content = [f"问题：{question}"]
            if detail:
                content.append(f"上下文：{detail}")
            if resolution:
                content.append(f"值班结论：{resolution}")
            if discussion:
                content.append(f"待确认回答/讨论：{discussion}")
            if not confirmed:
                content.append("注意：以下为未确认讨论，不能作为正式特征口径。")
            records.append(
                FeatureKnowledgeRecord(
                    source_type="TICKET",
                    source_id=f"TICKET:{ticket_id}",
                    source_version=version,
                    title=question[:200] or f"工单 {ticket_id}",
                    content="\n".join(content),
                    chunk_id="resolution" if confirmed else "discussion",
                    feature_names=_split_names(item.get("feature_names", "")),
                    aliases=_split_names(item.get("aliases", "")),
                    feature_domain=clean_text(item.get("feature_domain")) or default_domain,
                    resource_id=clean_text(item.get("resource_id")) or ticket_id,
                    owner=clean_text(item.get("assignee_ref") or item.get("owner")),
                    doc_url=clean_text(item.get("url")),
                    trust="trusted" if confirmed else "unverified",
                    visibility="INTERNAL",
                    updated_at=clean_text(item.get("resolved_at") or item.get("updated_at")) or version,
                    metadata={"ticket_id": ticket_id, "status": status, "confirmed": confirmed},
                )
            )
        except Exception as exc:  # noqa: BLE001 - 单条工单失败必须汇入导入报告
            failures.append(ImportFailure(row=index, source=path.name, error=str(exc)[:500]))
    return records, failures
