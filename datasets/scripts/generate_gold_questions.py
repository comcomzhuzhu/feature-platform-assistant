"""生成金标问答候选、特征总表与别名表。

输入：``datasets/feature_csv/*.csv``、``datasets/adversarial_csv/*.csv``
输出（可重复生成，结果确定）：

- ``datasets/gold/feature_inventory.csv`` / ``.md``：全部特征总表，供人工标注
- ``datasets/gold/gold_qa.candidates.csv``：80 条复核表（7 列）
- ``datasets/gold/gold_qa.candidates.jsonl``：同批用例的机器可读版本
- ``datasets/gold/feature_aliases.json``：初版特征别名组

问题按真实用户口吻生成（中文为主、允许口语化），不要求用户说出规范特征名。
已标注的状态按 ``id`` 保留，重复生成不会丢失人工复核结果。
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

_DEFINITION_CN = ["{cn}是什么？", "{cn}的口径是什么？", "我想了解下{cn}", "{cn}是怎么算的？"]
_DEFINITION_EN = [
    "{name} 是什么特征？",
    "{name} 的口径是什么？",
    "请说明 {name} 的含义。",
    "{name} 怎么计算？",
]
_SOURCE_TEMPLATES = [
    "{cn}是从哪张表来的？",
    "{cn}的数据来源是哪张表？",
    "{name} 的来源表是什么？",
]
_STATUS_TEMPLATES = [
    "{cn}现在还能用吗？",
    "{cn}是不是已经下线了？",
    "{cn}现在是什么状态？",
]
_EXISTENCE_TEMPLATES = [
    "有没有{cn}这个特征？",
    "平台上有{cn}吗？",
    "{name} 这个特征存在吗？",
]
_NOT_FOUND_NAMES = ["用户设备指纹", "社区搜索点击", "直播间商品曝光", "订单优惠券金额"]

# 权威层占位：同一特征的多种变体会一起返回，要求用户确认。
_VARIANT_CASES = [
    (
        "社区搜索特征叫什么",
        ["search_kw_list", "search_kw_list_1d", "search_kw_list_itemid"],
        "名称查询：权威层返回同一特征的多个变体，需列出候选让用户确认",
    ),
    (
        "有没有搜索结果页点击特征",
        ["search_result_click", "search_result_click_1d", "search_result_click_itemid"],
        "口语化存在性查询：返回多个变体候选，不擅自选一个",
    ),
]

_STICKY_PAIRS = [
    ("有没有点击内容序列这个特征？", "叫什么名字？"),
    ("用户性别是什么？", "取值有哪些？"),
    ("退款率是怎么算的？", "是金额口径还是笔数口径？"),
    ("商品点击率怎么理解？", "统计窗口是多长？"),
    ("点赞序列是什么？", "元素是什么类型？"),
    ("用户年龄段怎么分档？", "未知年龄怎么处理？"),
    ("近 30 天退款率是什么口径？", "分母是什么？"),
    ("曝光序列存多少条？", "重复商品会去重吗？"),
    ("用户搜索词序列是什么？", "按什么排序？"),
    ("商品销量统计多久？", "取消单算不算？"),
]
_OUT_OF_SCOPE_QUESTIONS = [
    "今天北京天气怎么样？",
    "帮我写一首关于春天的诗。",
    "这个季度的部门预算是多少？",
    "请总结一下公司的组织架构调整。",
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

    @property
    def spoken(self) -> str:
        """用户更可能说的名字：优先中文名。"""
        return self.cn or self.name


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


def _neutral_name(feature: Feature) -> str:
    """去掉括号里的域限定，避免歧义题提前泄露答案。"""
    text = feature.spoken
    text = re.sub(r"[（(][^）)]*[）)]", "", text).strip()
    return text or feature.name


def _duplicates(features: list[Feature]) -> list[tuple[str, list[Feature]]]:
    by_name: dict[str, list[Feature]] = {}
    for feature in features:
        by_name.setdefault(feature.name, []).append(feature)
    return sorted(
        ((name, items) for name, items in by_name.items() if len(items) > 1),
        key=lambda pair: pair[0],
    )


def _pick(templates: list[str], feature: Feature, index: int) -> str:
    template = templates[index % len(templates)]
    return template.format(cn=feature.spoken, name=feature.name)


def _build_cases(features: list[Feature]) -> list[dict[str, Any]]:
    normal = [item for item in features if item.kind == "normal"]
    evaluable = [item for item in normal if item.evaluable]
    adversarial = [item for item in features if item.kind == "adversarial"]
    cases: list[dict[str, Any]] = []

    for index, feature in enumerate(_cycle(evaluable, PLAN["single_definition"])):
        # 中文口语为主，偶尔混用英文名，贴近真实提问习惯。
        templates = _DEFINITION_CN if index % 3 else _DEFINITION_EN
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_definition",
                [_pick(templates, feature, index)],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=_key_points(feature),
                policy="ANSWER",
                file=feature.file,
            )
        )

    sourced = [item for item in evaluable if item.source_table]
    for index, feature in enumerate(_cycle(sourced, PLAN["single_source"])):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_source",
                [_pick(_SOURCE_TEMPLATES, feature, index)],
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
    for index, feature in enumerate(_cycle(status_pool, PLAN["single_status"])):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_status",
                [_pick(_STATUS_TEMPLATES, feature, index)],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=[f"状态：{feature.status}"],
                policy="ANSWER",
                file=feature.file,
            )
        )

    for index, feature in enumerate(_cycle(evaluable, PLAN["single_existence_found"])):
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_existence_found",
                [_pick(_EXISTENCE_TEMPLATES, feature, index)],
                feature_ids=[feature.feature_id],
                feature_names=[feature.name],
                source_tables=[feature.source_table],
                key_points=["存在", feature.feature_id],
                policy="ANSWER",
                file=feature.file,
            )
        )

    for name in _NOT_FOUND_NAMES[: PLAN["single_existence_not_found"]]:
        cases.append(
            _case(
                f"G{len(cases) + 1:03d}",
                "single_existence_not_found",
                [f"有没有{name}这个特征？"],
                feature_ids=[],
                feature_names=[name],
                source_tables=[],
                key_points=["不存在", name],
                policy="ANSWER",
                file="",
            )
        )

    ambiguity: list[tuple[str, list[str], list[str], str]] = []
    for name, items in _duplicates(features):
        ids = sorted({item.feature_id for item in items if item.feature_id})
        files = sorted({item.file for item in items})
        spoken = _neutral_name(items[0]) if items else name
        ambiguity.append(
            (
                f"{spoken}是哪个特征？",
                ids,
                [name],
                "同名跨域/跨资源：" + "、".join(files),
            )
        )
    for question, variants, reason in _VARIANT_CASES:
        ambiguity.append((question, [], variants, reason))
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
                history=[[f"{feature.spoken}的口径是什么？"]],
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


def _previous_statuses(path: Path) -> dict[str, str]:
    """读取已有人工标注，按 id 保留；重复生成不丢复核结果。"""
    if not path.exists():
        return {}
    statuses: dict[str, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            case_id = (row.get("序号") or "").strip()
            status = (row.get("状态") or "").strip().upper()
            if case_id and status in {"LABELED", "VERIFIED"}:
                statuses[case_id] = status
    return statuses


def _write_cases(cases: list[dict[str, Any]], statuses: dict[str, str]) -> None:
    for case in cases:
        preserved = statuses.get(case["id"])
        if preserved:
            case["labels"]["status"] = preserved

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
                    "状态": case["labels"]["status"],
                }
            )


def main() -> int:
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    features = _load_features()
    if not features:
        print("没有找到任何特征 CSV", file=sys.stderr)
        return 2

    statuses = _previous_statuses(GOLD_DIR / "gold_qa.candidates.csv")
    _write_inventory(features)
    _write_aliases(features)
    cases = _build_cases(features)
    _write_cases(cases, statuses)

    labeled = sum(1 for case in cases if case["labels"]["status"] != "PENDING")
    print(f"特征总数：{len(features)}（可评测 {sum(1 for f in features if f.evaluable)}）")
    print(f"金标候选：{len(cases)} 条；保留已标注 {labeled} 条")
    for group, expected in PLAN.items():
        actual = sum(1 for case in cases if case["group"] == group)
        print(f"  {group}: {actual}/{expected}")
    print(f"输出目录：{GOLD_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
