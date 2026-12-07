r"""单机直连 Milvus 的召回冒烟测试（不启动 HTTP、不经过 Session/模型）。

直接调用 knowledge_base 的 ``retrieve()``，验证：
- 集合存在且可检索；
- 每条自然语言问题能否召回预期 feature_key；
- 跨资源/跨域歧义是否同时出现；
- 打印 Top N 的名称、状态、resource、score 与命中片段，便于人工判断。

用法（在本仓库根目录）：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\smoke_retrieval.py `
  --collection kb_feature_chunks_evidence_20261205
```

也可只跑某一组/某一条：

```powershell
... --only Q01
... --group 序列
... --question "用户点赞序列最多多少条？"
```

环境：需要 knowledge_base 的依赖与 `.env`（MILVUS_URL、BGE_M3_PATH）。
脚本会优先使用 ``D:\\pyproject\\knowledge_base\\.venv`` 的 Python；若当前解释器
没有 pymilvus，请用该 Python 执行，或通过 --kb-python 指定。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_PATH = ROOT / "expected" / "smoke_questions.jsonl"
DEFAULT_REPORT = ROOT / "expected" / "last_smoke_report.json"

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
    missing = [key for key in ("collection", "source_version") if not lock[key]]
    lock["missing"] = missing
    lock["reproducible"] = not missing
    return lock


def _bootstrap_kb(kb_root: Path) -> None:
    """把 knowledge_base 加入 sys.path；兼容仓库布局与部署包的 kb_src 布局。"""
    package_root = kb_root / "kb_src" if (kb_root / "kb_src").is_dir() else kb_root
    if str(package_root) not in sys.path:
        sys.path.insert(0, str(package_root))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Milvus 特征召回单机冒烟测试")
    parser.add_argument(
        "--collection",
        default=os.getenv("FEATURE_CHUNKS_COLLECTION", "").strip(),
        help="目标集合；也可用 FEATURE_CHUNKS_COLLECTION",
    )
    parser.add_argument(
        "--kb-root",
        default=str(Path(__file__).resolve().parents[3] / "knowledge_base"),
        help="knowledge_base 仓库根目录",
    )
    parser.add_argument(
        "--milvus-uri",
        default=None,
        help="覆盖 .env 的 MILVUS_URL，例如 http://127.0.0.1:19530",
    )
    parser.add_argument("--only", default=None, help="只运行 ID 包含该字符串的用例")
    parser.add_argument("--group", default=None, help="只运行 group 包含该字符串的用例")
    parser.add_argument("--question", default=None, help="只运行这一条临时问题")
    parser.add_argument("--top-k", type=int, default=None, help="覆盖用例的 top_k")
    parser.add_argument("--show", type=int, default=3, help="每条打印前 N 个命中，默认 3")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument(
        "--source-version",
        default=os.getenv("FEATURE_SOURCE_VERSION", "").strip(),
        help="被测集合的资料版本；也可用 FEATURE_SOURCE_VERSION。缺失则报告不可复现",
    )
    parser.add_argument(
        "--allow-missing-expect",
        action="store_true",
        help="没有 expect_any_key/all_keys 的用例也参与通过判定（默认 observe_only 只观察）",
    )
    return parser.parse_args()


def _key(hit: Any) -> str:
    return hit.feature_key or ""


def _check(case: dict[str, Any], hits: list[Any]) -> list[str]:
    failures: list[str] = []
    keys = {_key(hit) for hit in hits}
    if case.get("expect_any_key") and case["expect_any_key"] not in keys:
        failures.append(f"缺少期望 key={case['expect_any_key']}")
    for expected in case.get("expect_all_keys") or []:
        if expected not in keys:
            failures.append(f"缺少期望 key={expected}")
    if case.get("min_distinct_resources"):
        resources = {hit.resource_id for hit in hits if hit.feature_key}
        if len(resources) < case["min_distinct_resources"]:
            failures.append(
                f"resource 数={len(resources)} < {case['min_distinct_resources']}"
            )
    return failures


def _hit_line(index: int, hit: Any) -> str:
    snippet = " ".join((hit.snippet or "").split())
    if len(snippet) > 110:
        snippet = snippet[:110] + "…"
    return (
        f"    {index}. {hit.feature_key or '-'} | {hit.status} | "
        f"resource={hit.resource_id or '-'} | score={hit.score} | {hit.title}\n"
        f"       {snippet}"
    )


def main() -> int:
    args = _parse_args()
    if not args.collection:
        print(
            "[配置错误] 请用 --collection 指定已导入集合，"
            "或设置 FEATURE_CHUNKS_COLLECTION。",
            file=sys.stderr,
        )
        return 2
    kb_root = Path(args.kb_root).expanduser().resolve()
    if not kb_root.is_dir():
        print(f"[配置错误] knowledge_base 不存在：{kb_root}", file=sys.stderr)
        return 2
    _bootstrap_kb(kb_root)
    if args.milvus_uri:
        # config.py 使用 load_dotenv(override=True)，必须在导入 config 后显式覆盖类属性。
        from com.shizhuang.kb.config.config import MilvusConfig

        MilvusConfig.milvus_url = args.milvus_uri

    try:
        from com.shizhuang.kb.feature_knowledge.retrieval import (
            RetrieveRequest,
            retrieve,
        )
        from com.shizhuang.kb.tool.milvus_client import get_milvus_client
    except Exception as exc:  # noqa: BLE001
        print(
            f"[环境错误] 无法导入 knowledge_base 依赖：{type(exc).__name__}: {exc}\n"
            "请用 D:\\pyproject\\knowledge_base\\.venv\\Scripts\\python.exe 运行。",
            file=sys.stderr,
        )
        return 2

    try:
        client = get_milvus_client()
        exists = client.has_collection(args.collection)
        stats = client.get_collection_stats(args.collection) if exists else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[Milvus 连接失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"集合：{args.collection} | exists={exists} | stats={stats}")
    if not exists:
        return 2

    if args.question:
        cases = [
            {
                "id": "TEMP",
                "group": "临时问题",
                "question": args.question,
                "top_k": args.top_k or 10,
                "observe_only": True,
            }
        ]
    else:
        cases = [
            json.loads(line)
            for line in QUESTIONS_PATH.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if args.only:
            cases = [case for case in cases if args.only in case["id"]]
        if args.group:
            cases = [case for case in cases if args.group in case.get("group", "")]
    if not cases:
        print("没有匹配的用例。", file=sys.stderr)
        return 2

    results: list[dict[str, Any]] = []
    failed = 0
    errored = 0
    observed = 0
    for case in cases:
        payload = {
            "query": case["question"],
            "top_k": args.top_k or case.get("top_k", 10),
        }
        for field in (
            "feature_ref",
            "feature_id",
            "feature_key",
            "feature_domains",
            "resource_ids",
        ):
            if case.get(field):
                payload[field] = case[field]
        entry: dict[str, Any] = {"id": case["id"], "question": case["question"]}
        print(f"\n[{case['id']}] {case['question']}")
        try:
            response = retrieve(
                RetrieveRequest.model_validate(payload),
                collection_name=args.collection,
            )
        except Exception as exc:  # noqa: BLE001
            errored += 1
            entry["status"] = "ERROR"
            entry["error"] = f"{type(exc).__name__}: {exc}"
            print(f"    ERROR {entry['error']}")
            results.append(entry)
            continue

        hits = response.hits
        for index, hit in enumerate(hits[: args.show], start=1):
            print(_hit_line(index, hit))
        resolution = response.feature_resolution
        candidates = [
            (item.feature_key, item.resource_id, item.status)
            for item in resolution.candidates
        ]
        print(
            f"    hits={len(hits)} resolution={resolution.state} "
            f"candidates={candidates}"
        )

        failures = _check(case, hits)
        observe = bool(case.get("observe_only")) and not args.allow_missing_expect
        if failures:
            failed += 1
            status = "FAIL"
        elif observe:
            observed += 1
            status = "OBSERVE"
        else:
            status = "PASS"
        entry.update(
            {
                "status": status,
                "failures": failures,
                "hit_count": len(hits),
                "hits": [
                    {
                        "feature_key": hit.feature_key,
                        "feature_id": hit.feature_id,
                        "resource_id": hit.resource_id,
                        "status": hit.status,
                        "trust": hit.trust,
                        "score": hit.score,
                        "title": hit.title,
                    }
                    for hit in hits
                ],
                "resolution": resolution.model_dump(mode="json"),
            }
        )
        print(f"    => {status}" + (f" {failures}" if failures else ""))
        results.append(entry)

    summary = {
        "total": len(cases),
        "passed": sum(item["status"] == "PASS" for item in results),
        "failed": failed,
        "errored": errored,
        "observed": observed,
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    version_lock = _version_lock(
        collection=args.collection, source_version=args.source_version
    )
    report_path.write_text(
        json.dumps(
            {
                "collection": args.collection,
                "version_lock": version_lock,
                "summary": summary,
                "cases": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n汇总：" + json.dumps(summary, ensure_ascii=False))
    if not version_lock["reproducible"]:
        print(
            f"[警告] 版本锁缺失 {version_lock['missing']}，"
            "本报告不可复现，不得作为回归结论。",
            file=sys.stderr,
        )
    print(f"报告：{report_path}")
    return 1 if failed or errored else 0


if __name__ == "__main__":
    sys.exit(main())
