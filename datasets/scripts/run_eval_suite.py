"""接口驱动的 L3 金标评测：提交 → 轮询 → 拉诊断 → 计算指标。

口径见 docs/EVAL_SYSTEM.md §7：

- Recall@5：目录/检索候选前 5 是否命中金标特征；
- 引用合法率：每条事实 claim 是否绑定本次证据且 source_id/doc_version 非空；
- 引用正确率：引用是否命中金标特征（名称或 ID）；
- 结构性无依据率：无证据 claim / 全部事实 claim；
- P95 延迟：turn 创建到 answer 落库（服务端时间戳，不含轮询误差）。

只使用内部评测端点与内部诊断端点，不需要飞书凭据；出站消息在评测环境保持 PENDING。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from statistics import quantiles
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLD = REPO_ROOT / "datasets" / "gold" / "gold_qa.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_eval_suite.json"

try:
    from ai_service import CONTRACT_VERSION as _CONTRACT_VERSION
except Exception:  # pragma: no cover - 独立运行时允许缺省
    _CONTRACT_VERSION = "unknown"

try:
    from ai_service.execution.generation import (
        GENERATION_PROMPT_VERSION as _GENERATION_PROMPT_VERSION,
    )
except Exception:  # pragma: no cover
    _GENERATION_PROMPT_VERSION = "generation-claims-v1"

TERMINAL_TURN_STATUS = {"COMPLETED", "FAILED", "CANCELLED"}
FACTUAL_CLAIM_KINDS = {
    "definition",
    "unit",
    "source",
    "version",
    "usage",
    "lineage",
    "quality",
    "lookup",
    "existence",
}


class ConfigError(RuntimeError):
    """配置或连接错误：退出码 2。"""


def _request(
    method: str,
    url: str,
    *,
    token: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    data = None
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    # 评测环境为内网地址，显式禁用环境代理，避免被 HTTP_PROXY 拦截。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise ConfigError(f"{method} {url} -> HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise ConfigError(f"{method} {url} 连接失败：{exc}") from exc


def _load_gold(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise ConfigError(
            f"金标不存在：{path}；先运行 merge_gold_candidates.py 生成"
        )
    cases = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    labeled = [
        case
        for case in cases
        if (case.get("labels") or {}).get("status") in {"LABELED", "VERIFIED"}
    ]
    if not labeled:
        raise ConfigError(f"{path} 中没有 LABELED/VERIFIED 用例")
    return labeled


def _session_id(run_id: str, case_id: str) -> str:
    return f"{run_id}-{case_id}"


def _submit(
    base: str,
    token: str,
    session_id: str,
    question: str,
    client_message_id: str,
) -> dict[str, Any]:
    return _request(
        "POST",
        f"{base}/internal/v1/eval/messages",
        token=token,
        payload={
            "eval_session_id": session_id,
            "question": question,
            "client_message_id": client_message_id,
        },
    )


def _snapshot(base: str, token: str, session_id: str) -> dict[str, Any]:
    return _request(
        "GET",
        f"{base}/internal/v1/eval/sessions/{urllib.parse.quote(session_id)}",
        token=token,
    )


def _wait_turn(
    base: str,
    token: str,
    session_id: str,
    turn_id: str,
    *,
    timeout: float,
    poll: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        snapshot = _snapshot(base, token, session_id)
        for turn in snapshot.get("turns") or []:
            if turn.get("turn_id") == turn_id and turn.get("status") in TERMINAL_TURN_STATUS:
                return turn
        if time.monotonic() >= deadline:
            raise ConfigError(
                f"轮询超时：turn={turn_id} 超过 {timeout}s 未终态"
                "（检查 worker 是否运行、GROUP_COLLECT_SECONDS 是否过小）"
            )
        time.sleep(poll)


def _diagnostics(base: str, token: str, turn_id: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"trace_id": turn_id})
    return _request(
        "GET", f"{base}/internal/v1/agent/diagnostics?{query}", token=token
    )


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _recall_hit(
    candidates: list[dict[str, Any]], gold: dict[str, Any]
) -> bool | None:
    gold_ids = {item.lower() for item in gold.get("feature_ids") or [] if item}
    gold_names = {item.lower() for item in gold.get("feature_names") or [] if item}
    gold_source_ids = {
        item.lower() for item in gold.get("source_ids") or [] if item
    }
    targets = gold_ids | gold_names | gold_source_ids
    if not targets:
        return None
    for candidate in candidates[:5]:
        haystack = " ".join(
            str(candidate.get(key) or "")
            for key in ("feature_id", "feature_name", "source_id", "title")
        ).lower()
        if any(item and item in haystack for item in targets):
            return True
    return False


def _retrieved_evidence(run: dict[str, Any]) -> list[dict[str, Any]]:
    """当前链路不再上报 RAG_RETRIEVAL_FINISHED；从落库 claims 的证据反推前 5 条。"""

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for claim in run.get("claims") or []:
        for evidence in claim.get("evidence") or []:
            key = (
                str(evidence.get("source_id") or ""),
                str(evidence.get("doc_version") or ""),
            )
            if key in seen:
                continue
            seen.add(key)
            items.append(evidence)
    return items


def _citation_supports(evidence: dict[str, Any], gold: dict[str, Any]) -> bool:
    gold_ids = {item.lower() for item in gold.get("feature_ids") or [] if item}
    gold_names = {item.lower() for item in gold.get("feature_names") or [] if item}
    haystack = " ".join(
        str(evidence.get(key) or "") for key in ("source_id", "title")
    ).lower()
    return any(item and item in haystack for item in gold_ids | gold_names)


def _evaluate_case(
    case: dict[str, Any], diagnostics: dict[str, Any], turn: dict[str, Any]
) -> dict[str, Any]:
    runs = diagnostics.get("runs") or []
    latest = runs[-1] if runs else {}
    gold = case.get("gold") or {}

    candidates = _retrieved_evidence(latest)
    recall = _recall_hit(candidates, gold)

    claims = [
        claim
        for claim in latest.get("claims") or []
        if claim.get("kind") in FACTUAL_CLAIM_KINDS
    ]
    total_claims = len(claims)
    unsupported = 0
    legal = True
    correct_flags: list[bool] = []
    for claim in claims:
        evidence = claim.get("evidence") or []
        if not evidence:
            unsupported += 1
            legal = False
            continue
        for item in evidence:
            if not item.get("source_id") or not item.get("doc_version"):
                legal = False
        if gold.get("feature_ids") or gold.get("feature_names"):
            correct_flags.append(
                any(_citation_supports(item, gold) for item in evidence)
            )

    answer = latest.get("answer") or None
    started = _parse_time(turn.get("created_at"))
    finished = _parse_time((answer or {}).get("created_at"))
    latency = (
        (finished - started).total_seconds()
        if started is not None and finished is not None
        else None
    )

    return {
        "id": case["id"],
        "group": case.get("group"),
        "status": latest.get("status") or turn.get("status"),
        "outcome_type": latest.get("outcome_type"),
        "recall_at_5": recall,
        "claims": total_claims,
        "citation_legal": legal if total_claims else None,
        "citation_correct": (
            (sum(correct_flags) / len(correct_flags)) if correct_flags else None
        ),
        "unsupported_structural": (
            round(unsupported / total_claims, 4) if total_claims else None
        ),
        "latency_seconds": latency,
        "error": latest.get("last_error") or turn.get("last_error"),
    }


def _summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    recalls = [
        item.get("recall_at_5")
        for item in records
        if item.get("recall_at_5") is not None
    ]
    legals = [
        item.get("citation_legal")
        for item in records
        if item.get("citation_legal") is not None
    ]
    corrects = [
        item.get("citation_correct")
        for item in records
        if item.get("citation_correct") is not None
    ]
    unsupported = [
        item.get("unsupported_structural")
        for item in records
        if item.get("unsupported_structural") is not None
    ]
    latencies = sorted(
        item["latency_seconds"]
        for item in records
        if isinstance(item.get("latency_seconds"), (int, float))
    )

    def ratio(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 4) if values else None

    p95 = None
    if len(latencies) >= 3:
        p95 = round(quantiles(latencies, n=20)[-1], 3)
    elif latencies:
        p95 = round(max(latencies), 3)

    return {
        "total": len(records),
        "answered": sum(
            1 for item in records if item.get("status") == "SUCCEEDED"
        ),
        "recall_at_5": ratio(recalls),
        "recall_denominator": len(recalls),
        "citation_legal_rate": (
            round(sum(1 for value in legals if value) / len(legals), 4)
            if legals
            else None
        ),
        "citation_correct_rate": ratio(corrects),
        "citation_denominator": len(corrects),
        "unsupported_structural_rate": ratio(unsupported),
        "latency_p50": (
            round(quantiles(latencies, n=2)[0], 3) if len(latencies) >= 2 else None
        ),
        "latency_p95": p95,
        "latency_samples": len(latencies),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="接口驱动的 L3 金标评测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--internal-token", default="")
    parser.add_argument("--gold", default=str(DEFAULT_GOLD))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--poll", type=float, default=1.0)
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，0 表示全部")
    parser.add_argument(
        "--dry-run", action="store_true", help="只解析金标并打印提交计划，不访问服务"
    )
    parser.add_argument("--min-recall", type=float, default=None)
    parser.add_argument("--min-citation-correct", type=float, default=None)
    parser.add_argument("--max-p95", type=float, default=None)
    args = parser.parse_args(argv)

    if not args.internal_token and not args.dry_run:
        print("[配置错误] 需要 --internal-token（INTERNAL_SERVICE_TOKEN）", file=sys.stderr)
        return 2

    base = args.base_url.rstrip("/")
    try:
        cases = _load_gold(Path(args.gold))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    if args.limit:
        cases = cases[: args.limit]

    if args.dry_run:
        groups: dict[str, int] = {}
        for case in cases:
            groups[str(case.get("group"))] = groups.get(str(case.get("group")), 0) + 1
            plan = []
            for history_messages in case.get("history") or []:
                plan.append(f"历史×{len(history_messages)}")
            plan.append(f"本轮×{len(case.get('messages') or [])}")
            print(f"{case['id']} [{case.get('group')}] {' + '.join(plan)}")
        print(json.dumps({"cases": len(cases), "groups": groups}, ensure_ascii=False))
        return 0

    run_id = f"eval{int(time.time())}"
    records: list[dict[str, Any]] = []
    errors = 0

    for case in cases:
        session_id = _session_id(run_id, case["id"])
        try:
            _request(
                "POST",
                f"{base}/internal/v1/eval/sessions",
                token=args.internal_token,
                payload={"eval_session_id": session_id},
            )
            # 前置历史轮次：先跑完再问本轮，用于跨轮继承。
            turn = None
            for index, history_messages in enumerate(case.get("history") or []):
                for seq, question in enumerate(history_messages):
                    asked = _submit(
                        base,
                        args.internal_token,
                        session_id,
                        question,
                        f"{case['id']}-h{index}-{seq}",
                    )
                    _wait_turn(
                        base,
                        args.internal_token,
                        session_id,
                        asked["turn_id"],
                        timeout=args.timeout,
                        poll=args.poll,
                    )
            for seq, question in enumerate(case.get("messages") or []):
                turn = _submit(
                    base,
                    args.internal_token,
                    session_id,
                    question,
                    f"{case['id']}-m{seq}",
                )
            if turn is None:
                raise ConfigError("用例没有 messages")
            closed = _wait_turn(
                base,
                args.internal_token,
                session_id,
                turn["turn_id"],
                timeout=args.timeout,
                poll=args.poll,
            )
            diagnostics = _diagnostics(base, args.internal_token, turn["turn_id"])
            record = _evaluate_case(case, diagnostics, closed)
        except ConfigError as exc:
            errors += 1
            record = {
                "id": case["id"],
                "group": case.get("group"),
                "status": "ERROR",
                "error": str(exc),
            }
        records.append(record)
        print(f"{record.get('status', 'ERROR'):<10} {case['id']} {case.get('group')}")

    summary = _summarize(records)
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "run_id": run_id,
        "base_url": base,
        "version_lock": {
            "collection": "not_applicable",
            "source_version": "not_applicable",
            "model": "agent-runtime",
            "prompt_version": _GENERATION_PROMPT_VERSION,
            "contract_version": _CONTRACT_VERSION,
            "reproducible": True,
        },
        "metric_notes": {
            "recall_at_5_basis": "cited_evidence",
            "recall_at_5_note": (
                "当前链路不再上报 RAG_RETRIEVAL_FINISHED；Recall@5 由落库 claims 的"
                "引用证据前 5 条反推，口径是「引用召回」而非完整检索候选。"
            ),
        },
        "summary": summary,
        "cases": records,
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(summary, ensure_ascii=False))
    print(f"报告：{report_path}")

    if errors:
        return 1
    if (
        args.min_recall is not None
        and (summary["recall_at_5"] or 0) < args.min_recall
    ):
        return 1
    if (
        args.min_citation_correct is not None
        and (summary["citation_correct_rate"] or 0) < args.min_citation_correct
    ):
        return 1
    if args.max_p95 is not None and (summary["latency_p95"] or 0) > args.max_p95:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
