#!/usr/bin/env python3
r"""生产总体 turn 抽样（任务卡 A0b）。

**只读**：只执行 SELECT，不写库。抽样框是时间窗内**全部入站 turn**，不按结果过滤；
稀有层（存在性、域外、多名称、跨轮省略）可定向过采样，但必须带 ``oversampled=true``，
且不得并入总体率。

用法：

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://<readonly>:<password>@<host>:5432/<db>"
.\.venv\Scripts\python.exe datasets\scripts\sample_production_turns.py `
  --since 2026-11-25T00:00:00Z --until 2026-12-09T00:00:00Z --n 81 --seed 20261208 `
  --output qoder/population_sample.jsonl
```

默认输出到 ignored 的 ``qoder/``；人工脱敏与标注后，再整理为
``datasets/intent/intent_cases_population.jsonl``。脚本会打印抽样前总体计数，
用于加权与偏差检查。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import random
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
DEFAULT_OUTPUT = REPO_ROOT / "qoder" / "population_sample.jsonl"
DEFAULT_SEED = 20261208
DEFAULT_N = 81
_CHUNK = 500
_MERGE_CONNECTOR_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_.]*)\s*(?:和|及|与|、)\s*(?:[A-Za-z_][A-Za-z0-9_.]*)"
)
_NAME_MENTION_RE = re.compile(r"@[^\s，。！？,.、]{1,20}")
_API_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{6,}\b")


class SamplingError(RuntimeError):
    """输入或数据库不可用；不回显连接串或凭据。"""


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return _naive_utc(
            datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        )
    except ValueError as exc:
        raise SamplingError(f"无效 ISO 8601 时间：{value!r}") from exc


def _pseudonym(key: bytes, purpose: str, raw_id: str) -> str:
    return hmac.new(
        key, f"eval-population-v1:{purpose}:{raw_id}".encode("utf-8"), hashlib.sha256
    ).hexdigest()[:20]


def _redact_text(value: Any, *, max_chars: int = 2000) -> str | None:
    """复用导出器的脱敏规则，并额外遮盖 @姓名 形式。"""
    try:
        from feature_assistant.services.eval_candidate_export import redact_text
    except Exception:  # pragma: no cover - 正常运行环境一定可导入
        return str(value)[:max_chars] if value is not None else None
    text = redact_text(value, max_chars=max_chars)
    if text is None:
        return None
    text = _NAME_MENTION_RE.sub("@[REDACTED_NAME]", text)
    return _API_KEY_RE.sub("[REDACTED_API_KEY]", text)


def classify_stratum(question: str) -> str | None:
    """启发式稀有层标签；仅用于过采样，不作为路由或质量结论。"""
    text = question.strip()
    if not text:
        return None
    if any(word in text for word in ("天气", "写诗", "诗", "预算", "组织架构")):
        return "out_of_scope"
    if any(word in text for word in ("它", "这个特征", "刚才", "该特征", "上述特征")):
        return "cross_turn"
    if _MERGE_CONNECTOR_RE.search(text) or (
        "特征" in text and any(connector in text for connector in ("和", "及", "与"))
    ):
        return "multi_name"
    if any(
        word in text
        for word in (
            "有吗",
            "有没有",
            "是否存在",
            "在不在",
            "收录",
            "登记",
            "找到",
            "查到",
            "还在",
        )
    ):
        return "existence"
    return None


def _latest_run(runs: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    if not runs:
        return None
    return max(
        runs,
        key=lambda item: (
            int(item.get("attempt_no") or 0),
            _naive_utc(item.get("created_at")) or datetime.min,
        ),
    )


def _error_code(run: dict[str, Any] | None) -> str | None:
    if not run:
        return None
    diagnostics = run.get("diagnostics")
    if isinstance(diagnostics, dict):
        value = diagnostics.get("error_code")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def compute_follow_up(
    turns: Sequence[dict[str, Any]],
    *,
    since: datetime,
    until: datetime,
    minutes: int,
) -> set[str]:
    """返回窗口内存在“N 分钟内后续 turn”的 turn id 集合。"""
    by_conversation: dict[str, list[dict[str, Any]]] = {}
    for item in turns:
        by_conversation.setdefault(str(item.get("conversation_id") or ""), []).append(item)
    followed: set[str] = set()
    for items in by_conversation.values():
        ordered = sorted(items, key=lambda row: _naive_utc(row.get("created_at")) or since)
        for index, item in enumerate(ordered[:-1]):
            created = _naive_utc(item.get("created_at"))
            if created is None or not (since <= created <= until):
                continue
            next_created = _naive_utc(ordered[index + 1].get("created_at"))
            if next_created is None:
                continue
            if timedelta(0) < next_created - created <= timedelta(minutes=minutes):
                followed.add(str(item.get("id")))
    return followed


def build_population(
    *,
    turns: Sequence[dict[str, Any]],
    runs: Sequence[dict[str, Any]],
    inputs: dict[str, list[str]],
    followed: set[str],
    key: bytes,
    since: datetime,
    until: datetime,
) -> list[dict[str, Any]]:
    """把全部窗口 turn 转为待抽样记录；不按结果过滤。"""
    runs_by_turn: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        runs_by_turn.setdefault(str(run.get("turn_id") or ""), []).append(run)

    records: list[dict[str, Any]] = []
    for turn in turns:
        created = _naive_utc(turn.get("created_at"))
        if created is None or not (since <= created <= until):
            continue
        turn_id = str(turn.get("id") or "")
        latest = _latest_run(runs_by_turn.get(turn_id, []))
        question = _redact_text(turn.get("merged_question"))
        snapshot = [
            item
            for item in (_redact_text(value, max_chars=2000) for value in inputs.get(turn_id, []))
            if item
        ]
        records.append(
            {
                "turn_id": _pseudonym(key, "turn", turn_id),
                "merged_question": question,
                "inputs": snapshot[:20],
                "turn_status": str(turn.get("status") or "UNKNOWN"),
                "outcome_type": (latest or {}).get("outcome_type"),
                "error_code": _error_code(latest),
                "has_run": latest is not None,
                "has_next_turn_within_minutes": turn_id in followed,
                "stratum": classify_stratum(question or ""),
                "oversampled": False,
            }
        )
    return sorted(records, key=lambda item: item["turn_id"])


def assign_oversampled(records: Sequence[dict[str, Any]], stratum: str | None) -> None:
    for item in records:
        item["oversampled"] = bool(stratum) and item.get("stratum") == stratum


def sample_records(
    records: Sequence[dict[str, Any]],
    *,
    n: int,
    seed: int,
    stratum: str | None = None,
) -> list[dict[str, Any]]:
    """简单随机抽样；stratum 非空时只抽该层并标记 oversampled。"""
    if n < 0:
        raise ValueError("--n 不能为负数")
    candidates = [
        item for item in records if not stratum or item.get("stratum") == stratum
    ]
    ordered = sorted(candidates, key=lambda item: item["turn_id"])
    size = min(n, len(ordered))
    sample = random.Random(seed).sample(ordered, size) if size else []
    assign_oversampled(sample, stratum)
    return sorted(sample, key=lambda item: item["turn_id"])


def population_summary(
    records: Sequence[dict[str, Any]], *, stratum: str | None
) -> dict[str, Any]:
    outcome_counts = Counter(str(item.get("outcome_type") or "NO_RUN") for item in records)
    has_run_counts = Counter("RUN" if item.get("has_run") else "NO_RUN" for item in records)
    stratum_counts = Counter(item.get("stratum") or "none" for item in records)
    return {
        "population_total": len(records),
        "outcome_type": dict(sorted(outcome_counts.items())),
        "has_run": dict(sorted(has_run_counts.items())),
        "stratum": dict(sorted(stratum_counts.items())),
        "stratum_filter": stratum or "none",
    }


async def load_population(
    database_url: str,
    *,
    since: datetime,
    until: datetime,
    follow_up_minutes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, list[str]]]:
    """只读加载 turn、run 与输入快照；不按结果过滤。"""
    if not database_url.strip():
        raise SamplingError("未配置 DATABASE_URL；请提供生产只读连接")
    try:
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import create_async_engine

        from feature_assistant.models.models import Run, Turn, TurnMessage
    except Exception as exc:  # noqa: BLE001
        raise SamplingError(f"加载数据库模型失败：{type(exc).__name__}") from exc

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
                        Turn.merged_question,
                        Turn.created_at,
                    ).where(Turn.created_at >= since, Turn.created_at <= follow_cutoff)
                )
            ).mappings()
            turns = [dict(row) for row in turn_rows]
            turn_ids = [str(item["id"]) for item in turns if item.get("id")]
            runs: list[dict[str, Any]] = []
            inputs: dict[str, list[str]] = {}
            for start in range(0, len(turn_ids), _CHUNK):
                chunk = turn_ids[start : start + _CHUNK]
                if not chunk:
                    continue
                run_rows = (
                    await connection.execute(
                        select(
                            Run.turn_id,
                            Run.attempt_no,
                            Run.status,
                            Run.outcome_type,
                            Run.diagnostics,
                            Run.created_at,
                        ).where(Run.turn_id.in_(chunk))
                    )
                ).mappings()
                runs.extend(dict(row) for row in run_rows)
                message_rows = (
                    await connection.execute(
                        select(
                            TurnMessage.turn_id,
                            TurnMessage.excerpt,
                            TurnMessage.position,
                        )
                        .where(TurnMessage.turn_id.in_(chunk))
                        .order_by(TurnMessage.turn_id, TurnMessage.position)
                    )
                ).mappings()
                for row in message_rows:
                    if row.get("excerpt"):
                        inputs.setdefault(str(row["turn_id"]), []).append(str(row["excerpt"]))
        return turns, runs, inputs
    except SamplingError:
        raise
    except Exception as exc:  # noqa: BLE001 - 数据库不可用/无权限统一为输入错误
        raise SamplingError(f"只读抽样失败：{type(exc).__name__}") from exc
    finally:
        await engine.dispose()


def _database_url(value: str | None) -> str:
    if value and value.strip():
        return value.strip()
    return os.environ.get("DATABASE_URL", "").strip()


def _hmac_key() -> bytes:
    try:
        from feature_assistant.services.eval_candidate_export import resolve_hmac_key

        return resolve_hmac_key()
    except Exception as exc:  # noqa: BLE001 - 不回显密钥
        raise SamplingError(
            "抽样需要真实 INTERNAL_SERVICE_TOKEN 作为假名密钥："
            f"{type(exc).__name__}"
        ) from exc


def _write_jsonl(rows: Sequence[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(payload, encoding="utf-8")


async def _run(args: argparse.Namespace) -> int:
    database_url = _database_url(args.database_url)
    if not database_url:
        raise SamplingError("未配置 DATABASE_URL；没有生产只读权限时不得生成样本")
    until = _parse_datetime(args.until) or datetime.now(timezone.utc).replace(tzinfo=None)
    since = _parse_datetime(args.since) or (until - timedelta(days=14))
    if since > until:
        raise SamplingError("--since 不能晚于 --until")
    key = _hmac_key()
    turns, runs, inputs = await load_population(
        database_url,
        since=since,
        until=until,
        follow_up_minutes=args.next_turn_minutes,
    )
    followed = compute_follow_up(
        turns, since=since, until=until, minutes=args.next_turn_minutes
    )
    population = build_population(
        turns=turns,
        runs=runs,
        inputs=inputs,
        followed=followed,
        key=key,
        since=since,
        until=until,
    )
    sample = sample_records(
        population, n=args.n, seed=args.seed, stratum=args.stratum
    )
    sampled_at = datetime.now(timezone.utc).isoformat()
    for item in sample:
        item["sampled_at"] = sampled_at
    _write_jsonl(sample, args.output)
    summary = {
        "window": {"since": since.isoformat(), "until": until.isoformat()},
        "seed": args.seed,
        "n_requested": args.n,
        "sample_size": len(sample),
        "population": population_summary(population, stratum=args.stratum),
        "sample_outcome_type": dict(
            sorted(Counter(str(item.get("outcome_type") or "NO_RUN") for item in sample).items())
        ),
        "output": str(args.output),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="生产只读连接串；缺省读 DATABASE_URL")
    parser.add_argument("--since", help="窗口起点 ISO 8601，缺省为 until 前 14 天")
    parser.add_argument("--until", help="窗口终点 ISO 8601，缺省为当前 UTC")
    parser.add_argument("--n", type=int, default=DEFAULT_N, help="主样本条数，默认 81（±10%）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子，默认 20261208")
    parser.add_argument(
        "--stratum",
        choices=("existence", "out_of_scope", "multi_name", "cross_turn"),
        help="只抽指定稀有层；输出带 oversampled=true，不得并入总体率",
    )
    parser.add_argument(
        "--next-turn-minutes", type=int, default=30, help="追问判定窗口（分钟）"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except SamplingError as exc:
        print(f"抽样失败：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 不打印异常正文中的连接信息
        print(f"抽样失败：{type(exc).__name__}（详见服务端错误日志）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
