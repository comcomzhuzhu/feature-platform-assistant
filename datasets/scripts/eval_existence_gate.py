"""存在断言文本门禁的误杀率评测（R5 遗留项）。

用新金标 ``datasets/gold/gold_qa.jsonl`` 的 ``gold.key_points`` 作为
「合法的非存在性事实文本」，统计门禁误判为存在断言的比例。
门禁目标：合法口径/来源/用法文本不得被拒绝。

用法::

    .\\.venv\\Scripts\\python.exe -m datasets.scripts.eval_existence_gate
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from ai_service.verification.existence_gate import (
    has_unverified_existence_assertion,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLD = REPO_ROOT / "datasets" / "gold" / "gold_qa.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_existence_gate.json"


class GateEvalError(RuntimeError):
    """输入缺失。"""


def load_key_points(path: Path = DEFAULT_GOLD) -> list[dict[str, str]]:
    if not path.exists():
        raise GateEvalError(f"金标文件不存在：{path}")
    items: list[dict[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        row_id = str(row.get("id") or "")
        for index, point in enumerate(row.get("gold", {}).get("key_points") or []):
            text = str(point).strip()
            if text:
                items.append(
                    {"id": f"{row_id}#{index}", "question_id": row_id, "text": text}
                )
    return items


def evaluate(
    items: Sequence[dict[str, str]],
    gate=has_unverified_existence_assertion,
) -> dict[str, Any]:
    flagged = [item for item in items if gate(item["text"])]
    total = len(items)
    return {
        "total": total,
        "flagged": len(flagged),
        "false_positive_rate": round(len(flagged) / total, 4) if total else 0.0,
        "flagged_items": flagged,
        "source_note": "合法口径/来源/用法文本（gold_qa.key_points）被门禁拒绝的比例",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="存在断言门禁误杀率")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    report = evaluate(load_key_points(args.gold))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["flagged"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
