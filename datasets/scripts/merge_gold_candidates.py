"""把人工复核后的金标 CSV 合并为可执行金标集。

流程：

1. ``generate_gold_questions.py`` 生成候选用例（``gold_qa.candidates.*``）；
2. 人工复核 ``gold_qa.candidates.csv``，把确认过的行状态改为 ``LABELED`` / ``VERIFIED``；
3. 本脚本读取复核后的 CSV，回填 feature_ids / source_ids，输出 ``gold_qa.jsonl``。

未标注（``PENDING``）的行不会进入 ``gold_qa.jsonl``，因此不会进入评测分母。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = REPO_ROOT / "datasets" / "gold"
DEFAULT_CANDIDATES = GOLD_DIR / "gold_qa.candidates.jsonl"
DEFAULT_INVENTORY = GOLD_DIR / "feature_inventory.csv"
DEFAULT_REVIEWED = GOLD_DIR / "gold_qa.candidates.csv"
DEFAULT_OUTPUT = GOLD_DIR / "gold_qa.jsonl"

VALID_STATUS = {"LABELED", "VERIFIED"}


def _load_features(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return {
            (row.get("特征名") or "").strip(): row for row in csv.DictReader(handle)
        }


def _load_catalog_ids(path: Path) -> dict[str, str]:
    """占位目录响应里的 feature_name → feature_id，用于变体候选回填。"""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for response in (data.get("responses") or {}).values():
        for record in response.get("resolved") or []:
            name = (record.get("feature_name") or "").strip()
            feature_id = (record.get("feature_id") or "").strip()
            if name and feature_id:
                mapping[name] = feature_id
    return mapping


def _split(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合并人工复核后的金标候选")
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    parser.add_argument("--inventory", default=str(DEFAULT_INVENTORY))
    parser.add_argument("--reviewed", default=str(DEFAULT_REVIEWED))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)

    candidates_path = Path(args.candidates)
    reviewed_path = Path(args.reviewed)
    if not candidates_path.exists():
        print(f"[配置错误] 候选集不存在：{candidates_path}", file=sys.stderr)
        return 2
    if not reviewed_path.exists():
        print(f"[配置错误] 复核表不存在：{reviewed_path}", file=sys.stderr)
        return 2

    candidates = {}
    for line in candidates_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            case = json.loads(line)
            candidates[case["id"]] = case

    features = _load_features(Path(args.inventory))
    catalog_ids = _load_catalog_ids(
        REPO_ROOT / "datasets" / "expected" / "catalog_resolve_responses.json"
    )
    merged: list[dict[str, Any]] = []
    skipped = 0

    with reviewed_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            case_id = (row.get("序号") or "").strip()
            status = (row.get("状态") or "").strip().upper()
            if case_id not in candidates or status not in VALID_STATUS:
                skipped += 1
                continue

            case = candidates[case_id]
            names = _split(row.get("特征名") or "")
            feature_ids: list[str] = []
            source_ids: list[str] = []
            for name in names:
                feature = features.get(name)
                if feature is None:
                    catalog_id = catalog_ids.get(name)
                    if catalog_id:
                        feature_ids.append(catalog_id)
                    continue
                if feature.get("特征ID") and feature["特征ID"] != "-":
                    feature_ids.append(feature["特征ID"])
                if feature.get("来源表"):
                    source_ids.append(feature["来源表"])

            key_points = [
                item.strip()
                for item in (row.get("期望要点") or "").split("；")
                if item.strip()
            ]
            policy = (row.get("期望结论") or "ANSWER").strip().upper()

            merged.append(
                {
                    **candidates[case_id],
                    "gold": {
                        **case["gold"],
                        "feature_ids": feature_ids,
                        "feature_names": names,
                        "source_ids": source_ids,
                        "key_points": key_points,
                        "answer_policy": policy,
                    },
                    "labels": {
                        **case["labels"],
                        "status": status,
                    },
                }
            )

    output_path = Path(args.output)
    with output_path.open("w", encoding="utf-8") as handle:
        for case in merged:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")

    print(f"复核表行数：{len(merged) + skipped}")
    print(f"已标注并入集：{len(merged)}")
    print(f"跳过（未标注/未知 id）：{skipped}")
    print(f"输出：{output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
