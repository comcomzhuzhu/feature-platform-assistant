"""评测候选 JSONL 导出命令。

用法示例::

    python -m feature_assistant.cli.export_eval_candidates \
        --output ./eval-candidates.jsonl --since 2026-12-01T00:00:00Z --limit 500

数据库连接和 HMAC 密钥均来自 ``DATABASE_URL`` / ``INTERNAL_SERVICE_TOKEN``
（或既有 ``Settings`` 的等价环境变量）。conversation 过滤参数只用于查询。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from feature_assistant.common.settings import get_settings
from feature_assistant.services.eval_candidate_export import (
    ExportConfigurationError,
    ensure_output_available,
    export_candidates,
    resolve_hmac_key,
    write_jsonl,
)


def _parse_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"无效 ISO 8601 时间：{value!r}，示例：2026-12-01T00:00:00Z"
        ) from exc
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="只读导出 DEGRADED/CLARIFY/HANDOFF/DOWN 失败轨迹为脱敏待标注 JSONL。"
    )
    parser.add_argument("--output", required=True, help="输出 JSONL 路径；已存在时拒绝覆盖")
    parser.add_argument("--since", type=_parse_datetime, help="run 创建时间下界（含），ISO 8601")
    parser.add_argument("--until", type=_parse_datetime, help="run 创建时间上界（含），ISO 8601")
    parser.add_argument("--limit", type=int, default=100, help="最多导出条数，默认 100；0 为空")
    parser.add_argument(
        "--conversation-id",
        help="仅查询指定会话；该值不会写入输出。不要在共享 shell 历史中使用敏感标识。",
    )
    parser.add_argument(
        "--no-text",
        action="store_true",
        help="不导出问题、回答、claim 正文和自由文本错误，仅保留结构化元数据",
    )
    return parser


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    # 先 fail closed，避免密钥为空时仍连接数据库或生成未假名化关联码。
    resolve_hmac_key(settings=settings)
    if args.limit < 0:
        raise ValueError("--limit 不能为负数")
    if args.since is not None and args.until is not None and args.since > args.until:
        raise ValueError("--since 不能晚于 --until")
    ensure_output_available(args.output)

    engine = create_async_engine(settings.database_url, echo=False)
    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            records = await export_candidates(
                session,
                since=args.since,
                until=args.until,
                limit=args.limit,
                conversation_id=args.conversation_id,
                include_text=not args.no_text,
                settings=settings,
            )
        path = write_jsonl(records, args.output)
    finally:
        await engine.dispose()
    print(f"已导出 {len(records)} 条评测候选（待人工标注）：{path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (ExportConfigurationError, FileExistsError, ValueError) as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        # 不打印数据库连接串或异常中的数据明细，避免凭据/标识进入终端日志。
        print(f"导出失败：{exc.__class__.__name__}（详见服务端错误日志）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
