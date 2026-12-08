"""生成金标问答候选、特征总表与别名表。

输入：``datasets/feature_csv/*.csv``、``datasets/adversarial_csv/*.csv``
输出（可重复生成，结果确定）：

- ``datasets/gold/feature_inventory.csv`` / ``.md``：全部特征总表，供人工标注
- ``datasets/gold/gold_qa.candidates.csv``：80 条复核表（7 列）
- ``datasets/gold/gold_qa.candidates.jsonl``：同批用例的机器可读版本
- ``datasets/gold/feature_aliases.json``：初版特征别名组

口径见 docs/EVAL_SYSTEM.md §5、§6。只有带 ``特征ID`` 的行才用于金标问答；
UCI 公开字段字典与无 ID 的同名行只进总表，作为参考与歧义素材。
"""

from __future__ import annotations

import csv
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASETS = REPO_ROOT / "datasets"
GOLD_DIR = DATASETS / "gold"

PLAN: dict[str, int] = {
    "single_definition": 26,
    "single_source": 8,
    "single_status": 6,
    "single_existence_found": 10,
    "single_existence_not_found": 4,
    "single_ambiguity": 6,
    "multi_sticky": 10,
    "multi_history": 6,
    "out_of_scope": 4,
}

_DEFINITION_TEMPLATES = [
    "{name} 的口径是什么？",
    "{name} 这个特征是什么？",
    "请说明 {name} 的含义。",
    "{name} 是怎么计算的？",
]
_MULTI_NAME_QUESTIONS = [
    "user_gender 和 user_age_level 都存在吗？",
    "user_content_click_list 和 user_like_list 的定义分别是什么？",
]
_OUT_OF_SCOPE_QUESTIONS = [
    "今天北京天气怎么样？",
    "帮我写一首关于春天的诗。",
    "这个季度的部门预算是多少？",
    "请总结一下公司的组织架构调整。",
]
_STICKY_PAIRS = [
    ("点击内容特征有吗？", "叫什么？"),
    ("用户性别这个特征有吗？", "它的口径是什么？"),
    ("退款率是什么？", "是金额口径还是笔数口径？"),
    ("订单支付金额怎么算？", "统计窗口是多长？"),
    ("点赞序列是什么？", "元素是什么类型？"),
    ("用户年龄段分几档？", "未知年龄怎么处理？"),
    ("近 30 天退款率是什么口径？", "分母是什么？"),
    ("曝光商品序列存多少条？", "重复商品会去重吗？"),
    ("用户性别取值有哪些？", "缺失时默认是什么？"),
    ("支付金额特征的来源表是哪张？", "它属于哪个业务域？"),
]


@dataclass
class Feature:
    name: str
    feature_id: str
    cn: str
    aliases: list[str] = field(default_factory=list)
    meaning: str = ""
    unit: str = ""
    dtype: str = ""
    domain: str = ""
    status: str = ""
    source_table: str = ""
    owner: str = ""
    version: str = ""
    file: str = ""
    kind: str = "normal"

    @property
    def evaluable(self) -> bool:
        return bool(self.feature_id)


def _split_aliases(raw: str) -> list[str]:
    parts = re.split(r"[,，、;；]", raw or "")
    return [part.strip() for part in parts if part.strip()]


def _load_features() -> list[Feature]:
    features: list[Feature] = []
    for kind, folder in (("normal", "feature_csv"), ("adversarial", "adversarial_csv")):
        for path in sorted((DATASETS / folder).glob("*.csv")):
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    name = (row.get("特征名") or "").strip()
                    if not name:
                        continue
                    features.append(
                        Feature(
                            name=name,
                            feature_id=(row.get("特征ID") or "").strip(),
                            cn=(row.get("中文名") or "").strip(),
                            aliases=_split_aliases(row.get("别名") or ""),
                            meaning=(row.get("特征含义") or "").strip(),
                            unit=(row.get("单位") or "").strip(),
                            dtype=(row.get("数据类型") or "").strip(),
                            domain=(row.get("业务域") or "").strip(),
                            status=(row.get("状态") or "").strip(),
                            source_table=(row.get("来源表") or "").strip(),
                            owner=(row.get("负责人") or "").strip(),
                            version=(row.get("资料版本") or "").strip(),
                            file=path.name,
                            kind=kind,
                        )
                    )
    return features


def _first_clause(text: str, limit: int = 70) -> str:
    clause = re.split(r"[；;。]", text or "", maxsplit=1)[0].strip()
    clause = re.sub(r"^[^：:]{1,20}[：:]", "", clause)
    return clause[:limit]


def _key_points(feature: Feature) -> list[str]:
    points = [point for point in [_first_clause(feature.meaning)] if point]
    if feature.dtype:
        points.append(f"数据类型：{feature.dtype}")
    return points


def _inventory_rows(features: list[Feature]) -> list[dict[str, str]]:
    ordered = sorted(
        features,
        key=lambda item: (not item.evaluable, item.kind != "normal", item.file, item.name),
    )
    rows: list[dict[str, str]] = []
    for feature in ordered:
        rows.append(
            {
                "特征名": feature.name,
                "特征ID": feature.feature_id or "-",
                "中文名": feature.cn,
                "别名": "、".join(feature.aliases),
                "业务域": feature.domain,
                "状态": feature.status,
                "数据类型": feature.dtype,
                "单位": feature.unit,
                "来源表": feature.source_table,
                "负责人": feature.owner,
                "资料版本": feature.version,
                "所属文件": feature.file,
                "可评测": "是" if feature.evaluable else "否（无特征ID/参考字典）",
            }
        )
    return rows


def _write_inventory(features: list[Feature]) -> None:
    rows = _inventory_rows(features)
    csv_path = GOLD_DIR / "feature_inventory.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    md_path = GOLD_DIR / "feature_inventory.md"
    header = "| " + " | ".join(rows[0]) + " |"
    divider = "| " + " | ".join("---" for _ in rows[0]) + " |"
    lines = [
        f"# 特征总表（{len(rows)} 条，其中可评测 "
        f"{sum(1 for row in rows if row['可评测'] == '是')} 条）",
        "",
        "> 由 `generate_gold_questions.py` 生成，用于金标标注；请勿手工编辑本文件。",
        "> 「可评测=否」表示该行没有特征 ID（UCI 公开字段字典或同名参考行），只作参考。",
        "",
        header,
        divider,
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row.values()) + " |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_aliases(features: list[Feature]) -> None:
    groups: list[list[str]] = []
    seen: set[str] = set()
    for feature in features:
        group = [feature.name, *feature.aliases]
        if feature.cn:
            group.append(feature.cn)
        deduped: list[str] = []
        for item in group:
            normalized = item.strip()
            if normalized and normalized not in deduped:
                deduped.append(normalized)
        if len(deduped) < 2:
            continue
        key = "|".join(sorted(deduped))
        if key in seen:
            continue
        seen.add(key)
        groups.append(deduped)
    (GOLD_DIR / "feature_aliases.json").write_text(
        json.dumps(
            {"generated_by": "generate_gold_questions.py", "groups": groups},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _case(
    case_id: str,
    group: str,
    messages: list[str],
    *,
    feature_ids: list[str],
    feature_names: list[str],
    source_tables: list[str],
    key_points: list[str],
    policy: str,
    file: str,
    history: list[list[str]] | None = None,
) -> dict[str, Any]:
    return {
        "id": case_id,
        "group": group,
        "origin": "synthetic",
        "messages": messages,
        "history": history or [],
        "gold": {
            "feature_ids": feature_ids,
            "feature_names": feature_names,
            "source_ids": source_tables,
            "key_points": key_points,
            "answer_policy": policy,
        },
        "labels": {"annotator": "", "labeled_at": "", "status": "PENDING"},
        "source_files": [file] if file else [],
    }


def _cycle(pool: list[Feature], count: int) -> list[Feature]:
    if not pool:
        return []
    return [pool[index % len(pool)] for index in range(count)]


def _duplicates(features: list[Feature]) -> list[tuple[str, list[Feature]]]:
    by_name: dict[str, list[Feature]] = {}
    for feature in features:
        by_name.setdefault(feature.name, []).append(feature)
    return sorted(
        ((name, items) for name, items in by_name.items() if len(items) > 1),
        key=lambda pair: pair[0],
    )


def _build_cases(features: list[Feature]) -> list[dict[str, Any]]:
    normal = [item for item in features if item.kind == "normal"]
    evaluable = [item for item in normal if item.evaluable]
    adversarial = [item for item in features if item.kind == "adversarial"]
    cases: list[dict[str, Any]] = []

    for index, feature in enumerate(_cycle(evaluable, PLAN["single_definition"])):
        template = _DEFINITION_TEMPLATES[index % len(_DEFINITION_TEMPLATES)]
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_definition",
                [template.format(name=feature.name)],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=_key_points(feature),
                policy="ANSWER",
                file=feature.file,
            )
        )

    sourced = [item for item in evaluable if item.source_table]
    for feature in _cycle(sourced, PLAN["single_source"]):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_source",
                [f"{feature.name} 来自哪张来源表？"],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=[f"来源表：{feature.source_table}"],
                policy="ANSWER",
                file=feature.file,
            )
        )

    status_pool = adversarial + [
        item for item in evaluable if item.status and item.status != "ACTIVE"
    ]
    status_pool += [item for item in evaluable if item.status == "ACTIVE"]
    for feature in _cycle(status_pool, PLAN["single_status"]):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_status",
                [f"{feature.name} 当前是什么状态？"],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=[f"状态：{feature.status}"],
                policy="ANSWER",
                file=feature.file,
            )
        )

    for feature in _cycle(evaluable, PLAN["single_existence_found"]):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_existence_found",
                [f"平台有 {feature.name} 吗？"],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=["存在", feature.feature_id],
                policy="ANSWER",
                file=feature.file,
            )
        )

    for index in range(PLAN["single_existence_not_found"]):
        missing = f"user_not_exist_{index + 1:02d}"
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_existence_not_found",
                [f"平台有 {missing} 吗？"],
                feature_ids=[],
                feature_names=[missing],
                source_tables=[],
                key_points=["不存在", missing],
                policy="ANSWER",
                file="",
            )
        )

    ambiguity: list[tuple[str, list[str], list[str], str]] = []
    for name, items in _duplicates(features):
        ids = sorted({item.feature_id for item in items if item.feature_id})
        files = sorted({item.file for item in items})
        ambiguity.append(
            (
                f"{name} 的口径是什么？",
                ids,
                [name],
                "同名跨域/跨资源：" + "、".join(files),
            )
        )
    ambiguity.extend(
        (question, [], [], "多个明确名称，需先澄清") for question in _MULTI_NAME_QUESTIONS
    )
    ambiguity.append(("这个特征的口径是什么？", [], [], "省略指代，无上文"))
    for question, ids, names, reason in ambiguity[: PLAN["single_ambiguity"]]:
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_ambiguity",
                [question],
                feature_ids=ids,
                feature_names=names,
                source_tables=[],
                key_points=["澄清", reason],
                policy="CLARIFY",
                file="",
            )
        )

    for first, second in _STICKY_PAIRS[: PLAN["multi_sticky"]]:
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "multi_sticky",
                [first, second],
                feature_ids=[],
                feature_names=[],
                source_tables=[],
                key_points=["同轮合并", first, second],
                policy="ANSWER",
                file="",
            )
        )

    for feature in _cycle(sourced, PLAN["multi_history"]):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "multi_history",
                ["它来自哪张表？"],
                history=[[f"{feature.name} 的口径是什么？"]],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=["跨轮继承", f"来源表：{feature.source_table}"],
                policy="ANSWER",
                file=feature.file,
            )
        )

    for question in _OUT_OF_SCOPE_QUESTIONS[: PLAN["out_of_scope"]]:
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "out_of_scope",
                [question],
                feature_ids=[],
                feature_names=[],
                source_tables=[],
                key_points=["非特征问答", "拒答或降级"],
                policy="DECLINE",
                file="",
            )
        )
    return cases


def _write_cases(cases: list[dict[str, Any]]) -> None:
    jsonl_path = GOLD_DIR / "gold_qa.candidates.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for case in cases:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")

    csv_path = GOLD_DIR / "gold_qa.candidates.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["序号", "特征名", "问题", "期望要点", "期望结论", "来源", "状态"],
        )
        writer.writeheader()
        for case in cases:
            question = " ｜ ".join(case["messages"])
            if case["history"]:
                question = f"[前置] {' ｜ '.join(case['history'][0])} → [本轮] {question}"
            writer.writerow(
                {
                    "序号": case["id"],
                    "特征名": ",".join(case["gold"]["feature_names"]) or "-",
                    "问题": question,
                    "期望要点": "；".join(case["gold"]["key_points"]),
                    "期望结论": case["gold"]["answer_policy"],
                    "来源": ",".join(case["source_files"]) or "人工构造",
                    "状态": "PENDING",
                }
            )


def main() -> int:
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    features = _load_features()
    if not features:
        print("没有找到任何特征 CSV", file=sys.stderr)
        return 2

    _write_inventory(features)
    _write_aliases(features)
    cases = _build_cases(features)
    _write_cases(cases)

    print(f"特征总数：{len(features)}（可评测 {sum(1 for f in features if f.evaluable)}）")
    print(f"金标候选：{len(cases)} 条")
    for group, expected in PLAN.items():
        actual = sum(1 for case in cases if case["group"] == group)
        print(f"  {group}: {actual}/{expected}")
    print(f"输出目录：{GOLD_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
