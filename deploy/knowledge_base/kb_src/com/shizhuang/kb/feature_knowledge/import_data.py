"""特征知识批量导入 CLI。

示例：
  python -m com.shizhuang.kb.feature_knowledge.import_data table features.csv \
    --domain user_profile --column-map-json '{"feature_name":"特征名"}'
  python -m ...import_data sql ./sql_dir --root ./sql_dir --commit abc123
  python -m ...import_data ticket tickets.json --domain platform
"""

from __future__ import annotations

import argparse
import json
import sys

from com.shizhuang.kb.feature_knowledge.converters import (
    code_records,
    table_records,
    ticket_records,
)
from com.shizhuang.kb.feature_knowledge.schemas import ImportReport
from com.shizhuang.kb.feature_knowledge.storage import (
    feature_collection_name,
    import_records,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="导入特征口径资料到独立 Milvus 集合")
    parser.add_argument("--collection", default=None, help="覆盖 FEATURE_CHUNKS_COLLECTION")
    parser.add_argument("--dry-run", action="store_true", help="只解析和输出报告，不调用向量模型/Milvus")
    sub = parser.add_subparsers(dest="kind", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS, help="只解析，不写入 Milvus"
    )
    common.add_argument(
        "--collection", default=argparse.SUPPRESS, help="覆盖 FEATURE_CHUNKS_COLLECTION"
    )

    table = sub.add_parser("table", parents=[common], help="CSV/XLSX 特征元数据")
    table.add_argument("path")
    table.add_argument("--domain", default="")
    table.add_argument("--visibility", default="INTERNAL")
    table.add_argument("--source-version", default=None)
    table.add_argument("--sheet", default=None)
    table.add_argument("--root", default=None, help="来源 ID 使用相对于该目录的文件路径")
    table.add_argument("--column-map-json", default=None, help='例如 {"feature_name":"特征名"}')

    code = sub.add_parser("code", parents=[common], help="代码/SQL 文件或目录")
    code.add_argument("paths", nargs="+")
    code.add_argument("--root", default=None)
    code.add_argument("--type", choices=["CODE", "SQL"], default="SQL")
    code.add_argument("--commit", default=None)
    code.add_argument("--domain", default="")
    code.add_argument("--feature-name", action="append", default=[])

    ticket = sub.add_parser("ticket", parents=[common], help="JSON/JSONL 工单或值班解释")
    ticket.add_argument("path")
    ticket.add_argument("--domain", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    dry_run = bool(args.dry_run)
    collection = args.collection or (None if dry_run else feature_collection_name())
    report = ImportReport(collection=collection or "(dry-run)")
    try:
        if args.kind == "table":
            explicit_map = json.loads(args.column_map_json) if args.column_map_json else None
            records, failures = table_records(
                args.path,
                column_map=explicit_map,
                default_domain=args.domain,
                default_visibility=args.visibility,
                source_version=args.source_version,
                sheet_name=args.sheet,
                source_root=args.root,
            )
        elif args.kind == "code":
            records, failures = code_records(
                args.paths,
                root=args.root,
                source_type=args.type,
                commit=args.commit,
                default_domain=args.domain,
                feature_names=args.feature_name,
            )
        else:
            records, failures = ticket_records(args.path, default_domain=args.domain)
    except Exception as exc:  # noqa: BLE001 - CLI 输出结构化 fatal 后返回非零状态
        print(json.dumps({"fatal": type(exc).__name__, "message": str(exc)}, ensure_ascii=False))
        return 2

    report.total = len(records) + len(failures)
    report.failed = len(failures)
    report.failures.extend(failures)
    if dry_run:
        report.skipped = len(records)
        report.chunks = sum(
            1 for _ in records
        )  # dry-run 中每条记录就是一个待导入 chunk，不代表已写入
    else:
        report.chunks = import_records(records, collection_name=collection)
        report.imported = len({record.source_id for record in records})

    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2, default=str))
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
