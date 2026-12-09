#!/usr/bin/env python3
r"""生产总体结果分布只读聚合（任务卡 A0a）。

**只读**：只执行 SELECT，不写库、不建表、不调用模型。
**不按结果过滤**：聚合窗口内全部 turn / run / message，因此可用于观察
成功、澄清、降级、拒绝、转人工以及“无 run 终态”的沉默失败。

用法：

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://<readonly>:<password>@<host>:5432/<db>"
.\.venv\Scripts\python.exe datasets\scripts\aggregate_production_outcomes.py `
  --since 2026-11-25T00:00:00Z --until 2026-12-09T00:00:00Z
```

输出默认写入 ``datasets/expected/last_outcome_distribution.json``。
没有生产只读权限时脚本以退出码 2 失败；**不得**用本机/测试数据生成该报告。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "expected" / "last_outcome_distribution.json"

DEFAULT_NEXT_TURN_MINUTES = 30
_CHUNK = 500
_TERMINAL_TURN_STATUSES = {"SUPERSEDED", "CANCELLED"}
_RUN_SUCCESS = "SUCCEEDED"


class AggregationError(RuntimeError):
    """输入或数据库不可用；不包含连接串或凭据。"""


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _share(count: int, total: int) -> float:
    return round(count / total, 4) if total else 0.0


def _counts_with_share(counter: Counter[str]) -> dict[str, dict[str, float | int]]:
    total = sum(counter.values())
    return {
        key: {"count": value, "share": _share(value, total)}
        for key, value in sorted(counter.items())
    }


def aggregate_outcomes(
    *,
    turns: Sequence[dict[str, Any]],
    runs: Sequence[dict[str, Any]],
    messages: Sequence[dict[str, Any]],
    since: datetime,
    until: datetime,
    follow_up_minutes: int = DEFAULT_NEXT_TURN_MINUTES,
) -> dict[str, Any]:
    """对给定的假数据或数据库行做聚合；不按结果过滤。

    ``turns`` 需要包含窗口内全部 turn，以及窗口结束后的 ``follow_up_minutes``
    内 turn（用于追问率）；``runs``/``messages`` 只需窗口内数据。
    """
    if follow_up_minutes < 0:
        raise ValueError("follow_up_minutes 不能为负数")
    since = _naive_utc(since)
    until = _naive_utc(until)
    assert since is not None and until is not None
    if since > until:
        raise ValueError("since 不能晚于 until")
    follow_cutoff = until + timedelta(minutes=follow_up_minutes)

    base_turns = [
        item
        for item in turns
        if (created := _naive_utc(item.get("created_at"))) is not None
        and since <= created <= until
    ]
    follow_turns = [
        item
        for item in turns
        if (created := _naive_utc(item.get("created_at"))) is not None
        and since <= created <= follow_cutoff
    ]

    turn_status = Counter(str(item.get("status") or "NULL") for item in base_turns)
    succeeded_turn_ids = {
        str(item.get("turn_id"))
        for item in runs
        if item.get("turn_id") and str(item.get("status")) == _RUN_SUCCESS
    }
    no_succeeded = {
        str(item.get("id")) for item in base_turns if str(item.get("id")) not in succeeded_turn_ids
    }
    superseded_or_cancelled = {
        str(item.get("id"))
        for item in base_turns
        if str(item.get("status")) in _TERMINAL_TURN_STATUSES
    }
    no_terminal_union = no_succeeded | superseded_or_cancelled

    outcome_counter: Counter[str] = Counter()
    error_counter: Counter[str] = Counter()
    for run in runs:
        outcome_counter[str(run.get("outcome_type") or "NULL")] += 1
        diagnostics = run.get("diagnostics")
        error_code = None
        if isinstance(diagnostics, dict):
            value = diagnostics.get("error_code")
            if isinstance(value, str) and value.strip():
                error_code = value.strip()
        error_counter[error_code or "UNKNOWN"] += 1

    feedback_down = sum(
        1 for item in messages if str(item.get("feedback") or "").upper() == "DOWN"
    )

    by_conversation: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in follow_turns:
        by_conversation[str(item.get("conversation_id") or "")].append(item)
    followed = 0
    for items in by_conversation.values():
        ordered = sorted(items, key=lambda row: _naive_utc(row.get("created_at")) or since)
        for index, item in enumerate(ordered[:-1]):
            created = _naive_utc(item.get("created_at"))
            if created is None or not (since <= created <= until):
                continue
            next_created = _naive_utc(ordered[index + 1].get("created_at"))
            if next_created is None:
                continue
            if timedelta(0) < next_created - created <= timedelta(minutes=follow_up_minutes):
                followed += 1

    total_base = len(base_turns)
    total_runs = len(runs)
    total_messages = len(messages)
    return {
        "schema_version": "outcome-distribution-v1",
        "window": {
            "since": since.isoformat(),
            "until": until.isoformat(),
            "follow_up_minutes": follow_up_minutes,
        },
        "totals": {
            "turns": total_base,
            "runs": total_runs,
            "messages": total_messages,
        },
        "turns": {
            "status": _counts_with_share(turn_status),
            "superseded_or_cancelled": {
                "count": len(superseded_or_cancelled),
                "share": _share(len(superseded_or_cancelled), total_base),
            },
            "no_succeeded_run": {
                "count": len(no_succeeded),
                "share": _share(len(no_succeeded), total_base),
            },
            "no_terminal_outcome_union": {
                "count": len(no_terminal_union),
                "share": _share(len(no_terminal_union), total_base),
            },
        },
        "runs": {
            "outcome_type": _counts_with_share(outcome_counter),
            "error_code": _counts_with_share(error_counter),
        },
        "messages": {
            "feedback_down": {
                "count": feedback_down,
                "share": _share(feedback_down, total_messages),
            }
        },
        "follow_up": {
            "turns_with_next_within_minutes": followed,
            "rate": _share(followed, total_base),
        },
        "notes": [
            "runs.outcome_type 与 runs.error_code 按 run 计数；同一 turn 多次 attempt 会计多次。",
            "no_succeeded_run 与 superseded_or_cancelled 的并集见 no_terminal_outcome_union。",
            "追问率使用窗口结束后 follow_up_minutes 内的 turn；分母为窗口内全部 turn。",
            "本报告不含成功/失败过滤，不是失败导出器。",
        ],
    }


def _chunks(values: Sequence[str], size: int = _CHUNK) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


async def load_window(
    database_url: str,
    *,
    since: datetime,
    until: datetime,
    follow_up_minutes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """只读加载窗口数据；任何异常只返回类别，不泄露连接串。"""
    if not database_url.strip():
        raise AggregationError("未配置 DATABASE_URL；请提供生产只读连接")
    try:
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import create_async_engine

        from feature_assistant.models.models import Message, Run, Turn
    except Exception as exc:  # noqa: BLE001 - 导入失败按配置错误处理
        raise AggregationError(f"加载数据库模型失败：{type(exc).__name__}") from exc

    follow_cutoff = until + timedelta(minutes=follow_up_minutes)
    engine = create_async_engine(database_url, echo=False)
    try:
        async with engine.connect() as connection:
            turn_rows = (
                await connection.execute(
                    select(
                        Turn.id,
                        Turn.conversation_id,
                        Turn.status,
                        Turn.created_at,
                    ).where(Turn.created_at >= since, Turn.created_at <= follow_cutoff)
                )
            ).mappings()
            turns = [dict(row) for row in turn_rows]
            turn_ids = [str(item["id"]) for item in turns if item.get("id")]
            runs: list[dict[str, Any]] = []
            for chunk in _chunks(turn_ids):
                if not chunk:
                    continue
                rows = (
                    await connection.execute(
                        select(
                            Run.turn_id,
                            Run.status,
                            Run.outcome_type,
                            Run.diagnostics,
                            Run.created_at,
                        ).where(Run.turn_id.in_(chunk))
                    )
                ).mappings()
                runs.extend(dict(row) for row in rows)
            message_rows = (
                await connection.execute(
                    select(Message.feedback, Message.created_at).where(
                        Message.created_at >= since, Message.created_at <= until
                    )
                )
            ).mappings()
            messages = [dict(row) for row in message_rows]
        return turns, runs, messages
    except AggregationError:
        raise
    except Exception as exc:  # noqa: BLE001 - 数据库不可用/无权限统一为输入错误
        raise AggregationError(f"只读聚合失败：{type(exc).__name__}") from exc
    finally:
        await engine.dispose()


def _parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise AggregationError(f"无效 ISO 8601 时间：{value!r}") from exc
    return _naive_utc(parsed)


def _database_url(value: str | None) -> str:
    if value and value.strip():
        return value.strip()
    return os.environ.get("DATABASE_URL", "").strip()


def _backend_name(database_url: str) -> str:
    try:
        from sqlalchemy.engine import make_url

        return make_url(database_url).get_backend_name()
    except Exception:  # noqa: BLE001 - 只暴露后端类型，不回显连接串
        return "unknown"


async def _run(args: argparse.Namespace) -> int:
    database_url = _database_url(args.database_url)
    if not database_url:
        raise AggregationError("未配置 DATABASE_URL；没有生产只读权限时不得生成本报告")
    until = _parse_datetime(args.until) or datetime.now(timezone.utc).replace(tzinfo=None)
    since = _parse_datetime(args.since) or (until - timedelta(days=14))
    turns, runs, messages = await load_window(
        database_url,
        since=since,
        until=until,
        follow_up_minutes=args.next_turn_minutes,
    )
    report = aggregate_outcomes(
        turns=turns,
        runs=runs,
        messages=messages,
        since=since,
        until=until,
        follow_up_minutes=args.next_turn_minutes,
    )
    report["database"] = {"dialect": _backend_name(database_url)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "turns": report["totals"]["turns"],
        "runs": report["totals"]["runs"],
        "messages": report["totals"]["messages"],
        "outcome_type": report["runs"]["outcome_type"],
        "no_terminal_outcome_union": report["turns"]["no_terminal_outcome_union"],
        "feedback_down": report["messages"]["feedback_down"],
        "follow_up_rate": report["follow_up"]["rate"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"报告：{args.output}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        help="生产只读 PostgreSQL 连接串；缺省读 DATABASE_URL，不打印该值",
    )
    parser.add_argument("--since", help="窗口起点 ISO 8601，缺省为 until 前 14 天")
    parser.add_argument("--until", help="窗口终点 ISO 8601，缺省为当前 UTC")
    parser.add_argument(
        "--next-turn-minutes",
        type=int,
        default=DEFAULT_NEXT_TURN_MINUTES,
        help="追问率判定窗口（分钟），默认 30",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except AggregationError as exc:
        print(f"聚合失败：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 不打印异常正文中的连接信息
        print(f"聚合失败：{type(exc).__name__}（详见服务端错误日志）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
