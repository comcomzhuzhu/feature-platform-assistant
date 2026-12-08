"""逐条调用 knowledge_base ``POST /retrieve`` 并断言关键字段。

只验证检索层（L1），不经过 Session / AI-Service / 模型。用法::

    .\\.venv\\Scripts\\python.exe datasets\\scripts\\check_retrieval.py `
      --base-url http://127.0.0.1:8009 --token "$env:RAG_RETRIEVAL_TOKEN"

退出码：0 = 全部非 observe_only 用例通过；1 = 有失败；2 = 请求/配置错误。
报告写入 ``datasets/expected/last_retrieval_report.json``（可用 --report 改路径）。
报告带 ``version_lock``：缺 ``collection`` / ``source_version`` 时 ``reproducible=false``，
该报告不得作为回归结论，脚本以退出码 2 失败（见 docs/DESIGN.md §14.3、§14.5）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = ROOT / "expected" / "retrieval_cases.jsonl"
DEFAULT_REPORT = ROOT / "expected" / "last_retrieval_report.json"

# 评测只访问内网 RAG；显式禁用环境变量代理，避免 Clash 等把内网请求
# 转给上游并返回 502。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# L1 只覆盖检索层，不涉及模型与 Agent 契约；显式标注而不是省略字段。
NOT_APPLICABLE = "not_applicable"


def _version_lock(*, collection: str, source_version: str) -> dict[str, Any]:
    """记录评测版本锁；缺失项会让报告不可复现。"""
    lock: dict[str, Any] = {
        "layer": "L1_retrieval",
        "collection": collection,
        "source_version": source_version,
        "model": NOT_APPLICABLE,
        "prompt_version": NOT_APPLICABLE,
        "contract_version": NOT_APPLICABLE,
    }
    missing = [key for key in ("collection", "source_version") if not lock[key].strip()]
    lock["missing"] = missing
    lock["reproducible"] = not missing
    return lock


def _identity(hit: dict[str, Any]) -> tuple[str, str]:
    return (hit.get("feature_key") or "", hit.get("resource_id") or "")


def _status_pair(hit: dict[str, Any]) -> tuple[str, str]:
    return (hit.get("feature_key") or "", (hit.get("status") or "UNKNOWN").upper())


def check_case(case: dict[str, Any], response: dict[str, Any]) -> list[str]:
    """返回失败原因列表；空列表表示通过。"""
    expect = case.get("expect") or {}
    hits = response.get("hits") or []
    failures: list[str] = []

    if "min_hits" in expect and len(hits) < expect["min_hits"]:
        failures.append(f"hits={len(hits)} < min_hits={expect['min_hits']}")
    if "max_hits" in expect and len(hits) > expect["max_hits"]:
        failures.append(f"hits={len(hits)} > max_hits={expect['max_hits']}")
    for text in expect.get("snippet_contains") or []:
        if not any(text in (hit.get("snippet") or "") for hit in hits):
            failures.append(f"没有任何 hit.snippet 包含 {text!r}")

    identities = {_identity(hit) for hit in hits}
    for required in expect.get("identities") or []:
        if tuple(required) not in identities:
            failures.append(f"缺少身份 {required}；实际={sorted(identities)[:8]}")
    for forbidden in expect.get("forbid_identities") or []:
        if tuple(forbidden) in identities:
            failures.append(f"出现禁止身份 {forbidden}")

    statuses = {_status_pair(hit) for hit in hits}
    for required in expect.get("status_present") or []:
        if tuple(required) not in statuses:
            failures.append(f"缺少状态 {required}；实际={sorted(statuses)[:8]}")
    for forbidden in expect.get("forbid_status_present") or []:
        if tuple(forbidden) in statuses:
            failures.append(f"出现禁止状态 {forbidden}")

    keys = {hit.get("feature_key") for hit in hits}
    for key in expect.get("forbid_keys") or []:
        if key in keys:
            failures.append(f"出现禁止 feature_key {key}")

    resources = {hit.get("resource_id") for hit in hits}
    if expect.get("all_resources_in"):
        allowed = set(expect["all_resources_in"])
        bad = sorted(resource for resource in resources if resource not in allowed)
        if bad:
            failures.append(f"越界 resource={bad}")
    domains = {hit.get("domain") for hit in hits}
    if expect.get("all_domains_in"):
        allowed = set(expect["all_domains_in"])
        bad = sorted(domain for domain in domains if domain not in allowed)
        if bad:
            failures.append(f"越界 domain={bad}")

    resolution = response.get("feature_resolution") or {}
    if expect.get("candidate_status"):
        actual = {
            (item.get("feature_key"), item.get("resource_id"), item.get("status"))
            for item in resolution.get("candidates") or []
        }
        for required in expect["candidate_status"]:
            if tuple(required) not in actual:
                failures.append(f"候选状态缺少 {required}；实际={sorted(actual)[:8]}")
    if expect.get("resolution_states"):
        state = resolution.get("state")
        if state not in expect["resolution_states"]:
            failures.append(f"resolution.state={state} 不在 {expect['resolution_states']}")

    if expect.get("observed_key"):
        observed = any(
            hit.get("feature_key") == expect["observed_key"] for hit in hits
        )
        # observe_only 用例不产生失败，只在报告里记录是否观察到。
        case["_observed"] = {"expected_key_present": observed}
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 /retrieve 检索结果")
    parser.add_argument("--base-url", default="http://127.0.0.1:8009")
    parser.add_argument(
        "--dataset",
        choices=("normal", "adversarial", "all"),
        default="normal",
        help="normal=仅正常证据集合（默认）；adversarial=仅 08/09 冲突构造；all=两者",
    )
    parser.add_argument("--token", default="", help="RAG_RETRIEVAL_TOKEN；未配置时仅允许本机")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument(
        "--collection",
        default=os.getenv("FEATURE_CHUNKS_COLLECTION", "").strip(),
        help="被测集合名；也可用 FEATURE_CHUNKS_COLLECTION。缺失则报告不可复现",
    )
    parser.add_argument(
        "--source-version",
        default=os.getenv("FEATURE_SOURCE_VERSION", "").strip(),
        help="被测集合的资料版本；也可用 FEATURE_SOURCE_VERSION。缺失则报告不可复现",
    )
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()

    all_cases = [
        json.loads(line)
        for line in CASES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases = [
        case
        for case in all_cases
        if args.dataset == "all"
        or (case.get("dataset", "normal") == args.dataset)
    ]
    headers = {"Content-Type": "application/json"}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"

    report = {
        "base_url": args.base_url,
        "dataset": args.dataset,
        "version_lock": _version_lock(
            collection=args.collection, source_version=args.source_version
        ),
        "cases": [],
    }
    failed = 0
    errored = 0
    for case in cases:
        request = urllib.request.Request(
            f"{args.base_url.rstrip('/')}/retrieve",
            data=json.dumps(case["request"], ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        entry = {"id": case["id"], "scenario": case["scenario"]}
        try:
            with _OPENER.open(request, timeout=args.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            entry["status"] = "ERROR"
            entry["error"] = f"HTTP {exc.code}: {detail}"
            errored += 1
        except Exception as exc:  # noqa: BLE001 - CLI 需要汇总所有连接错误
            entry["status"] = "ERROR"
            entry["error"] = f"{type(exc).__name__}: {exc}"
            errored += 1
        else:
            failures = check_case(case, payload)
            entry["status"] = (
                "OBSERVE"
                if case.get("expect", {}).get("observe_only")
                else ("PASS" if not failures else "FAIL")
            )
            entry["failures"] = failures
            entry["hit_count"] = len(payload.get("hits") or [])
            entry["resolution"] = payload.get("feature_resolution")
            if case.get("_observed"):
                entry["observed"] = case["_observed"]
            if failures:
                failed += 1
        report["cases"].append(entry)
        print(f"{entry['status']:7} {case['id']} {case['scenario']}")
        for message in entry.get("failures") or []:
            print(f"        - {message}")
        if entry.get("error"):
            print(f"        - {entry['error']}")

    report["summary"] = {
        "total": len(cases),
        "failed": failed,
        "errored": errored,
        "passed": sum(item["status"] == "PASS" for item in report["cases"]),
        "observed": sum(item["status"] == "OBSERVE" for item in report["cases"]),
    }
    Path(args.report).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    lock = report["version_lock"]
    if not lock["reproducible"]:
        print(
            f"[配置错误] 版本锁缺失 {lock['missing']}，本报告不可复现，不得作为回归结论。",
            file=sys.stderr,
        )
        print(f"报告：{args.report}")
        return 2
    print(f"报告：{args.report}")
    return 1 if failed or errored else 0


if __name__ == "__main__":
    sys.exit(main())
