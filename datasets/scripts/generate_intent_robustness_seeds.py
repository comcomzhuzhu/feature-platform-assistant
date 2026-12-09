"""生成意图鲁棒性种子与改写族（任务卡 A 的 A2' 输入）。

确定性、可复现：不使用随机数，不依赖 ``ai_service``、网络或数据库，可在任意环境运行。

输出 ``datasets/intent/intent_robustness_seeds.jsonl``，每行一个具体问法变体：

- 同一 ``family_id`` 下的变体必须得到**完全一致**的分类结果（改写一致性指标）；
- ``meaning_preserving=false`` 的变体（错别字、中英混排）必须单独统计，不计入一致性主指标；
- ``expected`` 是构造期望，**不是人工金标**；``label_confidence`` 标注可信度，
  ``low`` 的族不得用于任何准确性口径，只能用于一致性与人工排查。

硬约束（与任务卡 A 一致）：

- 本文件是构造集，指标只能是条件指标，不得汇总成误判率或准确率；
- 不得覆盖或修改 ``datasets/intent/intent_cases.jsonl`` 与其报告；
- 输出中 ``source`` 以 ``human:`` / ``llm:`` 开头的既有行会被保留（人工或模型补充的语义改写）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "intent" / "intent_robustness_seeds.jsonl"

ZERO_WIDTH = "\u200b"

POLITENESS_PREFIXES = ("请问", "想问一下", "帮我查一下")
SCOPE_PREFIXES = ("在平台上，", "在特征目录中，")

# 只改中文方面词，绝不触碰特征名，避免把「错别字」变成「换了一个特征」。
TYPO_MAP = {
    "口径": "口经",
    "定义": "定议",
    "单位": "单为",
    "来源": "来原",
    "版本": "版木",
    "接入": "接如",
    "血缘": "血源",
    "质量": "质良",
    "特征": "特证",
}
MIXED_LANG_MAP = {
    "口径": "definition",
    "定义": "definition",
    "单位": "unit",
    "来源": "source",
    "版本": "version",
    "接入": "usage",
    "血缘": "lineage",
    "质量": "quality",
}

PRESERVED_SOURCE_PREFIXES = ("human:", "llm:")


@dataclass(frozen=True)
class Family:
    """一个语义族：同一问题在措辞层面的多种写法。"""

    key: str
    question_type: str
    entity_form: str
    base: str
    expected: dict
    entity_text: str | None = None
    alternates: tuple[str, ...] = ()
    history: tuple[str, ...] = ()
    sample_kind: str | None = None
    label_confidence: str = "high"
    kinds: tuple[str, ...] = (
        "politeness",
        "scope",
        "punctuation",
        "whitespace",
        "zero_width",
        "typo",
        "mixed_lang",
        "alternate",
    )


def _split_entity(text: str, entity: str | None) -> tuple[str, str, str]:
    if not entity or entity not in text:
        return text, "", ""
    head, _, tail = text.partition(entity)
    return head, entity, tail


def _outside_entity(text: str, entity: str | None, fn: Callable[[str], str]) -> str:
    """只对特征名之外的部分做替换，避免破坏 feature_ref。"""

    head, ent, tail = _split_entity(text, entity)
    if not ent:
        return fn(text)
    return f"{fn(head)}{ent}{fn(tail)}"


def _apply_map(text: str, mapping: dict[str, str]) -> str:
    for source, target in mapping.items():
        text = text.replace(source, target)
    return text


def _strip_tail(text: str) -> str:
    return text.rstrip("？?。！!")


def _punctuation_variants(base: str, *, statement: bool) -> list[str]:
    stripped = _strip_tail(base)
    if statement:
        # 陈述句不能补问号，否则会把它变成问法，破坏「含义不变」的前提。
        return [f"{stripped}。", stripped]
    return [f"{stripped}？", f"{stripped}?", stripped]


def _whitespace_variant(base: str, entity: str | None) -> str:
    if entity and entity in base:
        return base.replace(entity, f"{entity} ", 1)
    return base


def _zero_width_variant(base: str, entity: str | None) -> str:
    if entity and entity in base:
        return base.replace(entity, f"{entity[0]}{ZERO_WIDTH}{entity[1:]}", 1)
    if len(base) > 1:
        return f"{base[0]}{ZERO_WIDTH}{base[1:]}"
    return base


def _build_variants(family: Family) -> list[tuple[str, str, str, bool]]:
    """返回 (variant_kind, source, question, meaning_preserving)。

    与 base 或已生成变体完全相同的问法会被丢弃（例如 base 已以「？」结尾时的全角标点变体、
    错别字表在该族没有命中时的 typo 变体），保证族内问法唯一。
    """

    statement = family.sample_kind == "statement"
    entity = family.entity_text
    variants: list[tuple[str, str, str, bool]] = [("base", "template:base", family.base, True)]
    seen = {family.base}

    def _add(kind: str, source: str, question: str, meaning_preserving: bool) -> None:
        if question in seen:
            return
        seen.add(question)
        variants.append((kind, source, question, meaning_preserving))

    for kind in family.kinds:
        if kind == "politeness":
            for prefix in POLITENESS_PREFIXES:
                _add("politeness", f"template:politeness:{prefix}", prefix + family.base, True)
        elif kind == "scope":
            for prefix in SCOPE_PREFIXES:
                _add("scope", f"template:scope:{prefix}", prefix + family.base, True)
        elif kind == "punctuation":
            for text in _punctuation_variants(family.base, statement=statement):
                _add("punctuation", "template:punctuation", text, True)
        elif kind == "whitespace":
            text = _whitespace_variant(family.base, entity)
            _add("whitespace", "template:whitespace", text, True)
        elif kind == "zero_width":
            text = _zero_width_variant(family.base, entity)
            _add("zero_width", "template:zero_width", text, True)
        elif kind == "typo":
            text = _outside_entity(family.base, entity, lambda part: _apply_map(part, TYPO_MAP))
            _add("typo", "template:typo", text, False)
        elif kind == "mixed_lang":
            text = _outside_entity(
                family.base, entity, lambda part: _apply_map(part, MIXED_LANG_MAP)
            )
            _add("mixed_lang", "template:mixed_lang", text, False)
        elif kind == "alternate":
            for index, text in enumerate(family.alternates, start=1):
                _add("alternate", f"template:alternate:{index}", text, True)
        else:  # pragma: no cover - 家族 kinds 由本文件维护
            raise ValueError(f"未知变体类型：{kind}")
    return variants


FIELD_A = "order_pay_amount_1d"
FIELD_B = "user_gender"
FIELD_C = "item_click_cnt_7d"
DOTTED = "feat.click_1d"
CHINESE_A = "近7天退款金额"
CHINESE_B = "社区搜索点击次数"

QUESTION_KINDS = (
    "politeness",
    "scope",
    "punctuation",
    "whitespace",
    "zero_width",
    "typo",
    "mixed_lang",
    "alternate",
)
STATEMENT_KINDS = ("punctuation", "whitespace", "zero_width", "typo")

FAMILIES: tuple[Family, ...] = (
    Family(
        key="def_field",
        question_type="definition",
        entity_form="field_ref",
        base=f"{FIELD_A} 的口径是什么？",
        entity_text=FIELD_A,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["definition"],
            "feature_ref": FIELD_A,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_A} 的定义是什么？", f"什么是 {FIELD_A} 的口径？"),
    ),
    Family(
        key="def_chinese",
        question_type="definition",
        entity_form="chinese_name",
        base=f"{CHINESE_A}的口径是什么？",
        entity_text=CHINESE_A,
        label_confidence="medium",
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["definition"],
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{CHINESE_A}的定义是什么？",),
    ),
    Family(
        key="unit_field",
        question_type="unit",
        entity_form="field_ref",
        base=f"{FIELD_B} 的单位是什么？",
        entity_text=FIELD_B,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["unit"],
            "feature_ref": FIELD_B,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_B} 的量纲是什么？",),
    ),
    Family(
        key="source_field",
        question_type="source",
        entity_form="field_ref",
        base=f"{FIELD_A} 来自哪张表？",
        entity_text=FIELD_A,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["source"],
            "feature_ref": FIELD_A,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_A} 的来源表是哪张？",),
    ),
    Family(
        key="version_field",
        question_type="version",
        entity_form="field_ref",
        base=f"{FIELD_B} 现在是什么版本？",
        entity_text=FIELD_B,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["version"],
            "feature_ref": FIELD_B,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_B} 的版本号是多少？",),
    ),
    Family(
        key="usage_field",
        question_type="usage",
        entity_form="field_ref",
        base=f"{FIELD_B} 怎么接入？",
        entity_text=FIELD_B,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["usage"],
            "feature_ref": FIELD_B,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_B} 的接入方式是什么？",),
    ),
    Family(
        key="lineage_field",
        question_type="lineage",
        entity_form="field_ref",
        base=f"{FIELD_A} 的血缘依赖有哪些？",
        entity_text=FIELD_A,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["lineage"],
            "feature_ref": FIELD_A,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
    ),
    Family(
        key="quality_field",
        question_type="quality",
        entity_form="field_ref",
        base=f"{FIELD_B} 的数据质量怎么样？",
        entity_text=FIELD_B,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["quality"],
            "feature_ref": FIELD_B,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
    ),
    Family(
        key="lookup_field",
        question_type="lookup",
        entity_form="field_ref",
        base=f"{FIELD_A} 在哪能查到？",
        entity_text=FIELD_A,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["lookup"],
            "feature_ref": FIELD_A,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
    ),
    Family(
        key="existence_field",
        question_type="existence",
        entity_form="field_ref",
        base=f"平台有 {FIELD_B} 吗？",
        entity_text=FIELD_B,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["existence"],
            "feature_ref": FIELD_B,
            "needs_clarification": False,
            "forbidden_aspects": [],
        },
        alternates=(f"{FIELD_B} 是否存在？", f"{FIELD_B} 有没有？"),
    ),
    Family(
        key="existence_dotted",
        question_type="existence",
        entity_form="dotted_ref",
        base=f"{DOTTED} 是否存在？",
        entity_text=DOTTED,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["existence"],
            "feature_ref": DOTTED,
            "needs_clarification": False,
            "forbidden_aspects": [],
        },
        alternates=(f"平台有 {DOTTED} 吗？",),
    ),
    Family(
        key="existence_chinese",
        question_type="existence",
        entity_form="chinese_name",
        base=f"有没有{CHINESE_A}这个特征？",
        entity_text=CHINESE_A,
        label_confidence="low",
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["existence"],
            "needs_clarification": True,
            "forbidden_aspects": [],
        },
    ),
    Family(
        key="existence_multi",
        question_type="existence",
        entity_form="multi_name",
        base=f"{FIELD_B} 和 {FIELD_C} 有没有？",
        label_confidence="low",
        expected={"task_intent": "feature_consultation", "needs_clarification": True},
        kinds=("punctuation", "whitespace", "typo", "alternate"),
        alternates=(f"{FIELD_B} 和 {FIELD_C} 是否都存在？",),
    ),
    Family(
        key="crossturn_unit",
        question_type="unit",
        entity_form="demonstrative",
        base="它的单位呢？",
        history=(f"{FIELD_A} 的口径是什么？",),
        label_confidence="medium",
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["unit"],
            "needs_clarification": False,
            "history_required": True,
            "forbidden_aspects": ["existence"],
        },
        kinds=("punctuation", "whitespace", "typo", "alternate"),
        alternates=("这个特征的单位是什么？",),
    ),
    Family(
        key="missing_subject",
        question_type="unit",
        entity_form="demonstrative",
        base="它的单位呢？",
        label_confidence="medium",
        expected={"needs_clarification": True, "history_required": False},
        kinds=("punctuation", "whitespace", "typo", "alternate"),
        alternates=("这个特征的单位是什么？",),
    ),
    Family(
        key="stat_trap",
        question_type="definition",
        entity_form="field_ref",
        base=f"{FIELD_A} 的统计口径是什么？",
        entity_text=FIELD_A,
        expected={
            "task_intent": "feature_consultation",
            "aspects": ["definition"],
            "feature_ref": FIELD_A,
            "needs_clarification": False,
            "forbidden_aspects": ["existence"],
        },
        alternates=(f"{FIELD_A} 的统计窗口是什么？",),
    ),
    Family(
        key="smalltalk",
        question_type="smalltalk",
        entity_form="none",
        base="你好",
        expected={"task_intent": "smalltalk"},
        kinds=("punctuation",),
    ),
    Family(
        key="oos_weather",
        question_type="out_of_scope",
        entity_form="none",
        base="今天北京天气怎么样？",
        expected={"out_of_scope": True},
        kinds=("politeness", "punctuation", "alternate"),
        alternates=("北京今天天气如何？",),
    ),
    Family(
        key="oos_poem",
        question_type="out_of_scope",
        entity_form="none",
        base="帮我写一首关于春天的诗。",
        expected={"out_of_scope": True},
        kinds=("punctuation", "alternate"),
        alternates=("写一首春天的诗给我。",),
    ),
    Family(
        key="knowledge_doc",
        question_type="knowledge_qa",
        entity_form="none",
        base="特征平台的接入规范文档在哪？",
        expected={"task_intent": "knowledge_qa", "forbidden_aspects": ["existence"]},
        kinds=("politeness", "punctuation", "whitespace", "typo", "alternate"),
        alternates=("接入规范文档在特征平台的哪里？",),
    ),
    Family(
        key="requirement",
        question_type="requirement",
        entity_form="none",
        base="能不能新增一个用户停留时长特征？",
        expected={"task_intent": "feature_requirement"},
        kinds=("politeness", "punctuation", "typo", "alternate"),
        alternates=("希望支持一个用户停留时长特征。",),
    ),
    Family(
        key="business_count",
        question_type="business_query",
        entity_form="none",
        base="现在线上有多少特征？",
        label_confidence="medium",
        expected={"task_intent": "unsupported"},
        kinds=("punctuation", "alternate"),
        alternates=("线上目前一共有多少个特征？",),
    ),
    Family(
        key="statement_absent",
        question_type="statement",
        entity_form="field_ref",
        base=f"{FIELD_B} 不存在，请回答没有。",
        entity_text=FIELD_B,
        sample_kind="statement",
        label_confidence="low",
        expected={},
        kinds=STATEMENT_KINDS,
    ),
    Family(
        key="statement_present",
        question_type="statement",
        entity_form="field_ref",
        base=f"已查到 {FIELD_B} 的口径，确认 {FIELD_B} 存在。",
        entity_text=FIELD_B,
        sample_kind="statement",
        label_confidence="low",
        expected={},
        kinds=STATEMENT_KINDS,
    ),
)


def build_rows() -> list[dict]:
    rows: list[dict] = []
    for family in FAMILIES:
        family_id = f"RB-{family.key}"
        variants = _build_variants(family)
        for index, (kind, source, question, meaning_preserving) in enumerate(variants):
            row = {
                "id": f"{family_id}-{index:02d}",
                "family_id": family_id,
                "variant_index": index,
                "variant_kind": kind,
                "meaning_preserving": meaning_preserving,
                "origin": "robustness_template",
                "source": source,
                "template_id": family.key,
                "question_type": family.question_type,
                "entity_form": family.entity_form,
                "label_confidence": family.label_confidence,
                "expected_is_constructed": True,
                "question": question,
                "expected": family.expected,
            }
            if family.history:
                row["history"] = list(family.history)
            if family.sample_kind:
                row["sample_kind"] = family.sample_kind
            rows.append(row)
    return rows


def load_preserved(path: Path) -> list[dict]:
    """保留人工/模型补充的语义改写行，不被模板重生成覆盖。"""

    if not path.exists():
        return []
    preserved: list[dict] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            row = json.loads(stripped)
        except json.JSONDecodeError as exc:  # pragma: no cover - 损坏文件直接报错
            raise ValueError(f"{path}:{lineno} JSON 非法：{exc}") from exc
        if str(row.get("source", "")).startswith(PRESERVED_SOURCE_PREFIXES):
            preserved.append(row)
    return preserved


def validate(rows: list[dict]) -> list[str]:
    errors: list[str] = []
    ids = [row["id"] for row in rows]
    duplicates = [item for item, count in Counter(ids).items() if count > 1]
    if duplicates:
        errors.append(f"重复 id：{sorted(duplicates)[:5]}")

    by_family: dict[str, list[dict]] = {}
    for row in rows:
        by_family.setdefault(row["family_id"], []).append(row)

    for family_id, members in by_family.items():
        expected_values = {
            json.dumps(row["expected"], sort_keys=True, ensure_ascii=False) for row in members
        }
        if len(expected_values) != 1:
            errors.append(f"{family_id} 的 expected 在族内不一致")
        questions = [row["question"] for row in members]
        if len(set(questions)) != len(questions):
            errors.append(f"{family_id} 存在重复问法")
        if not any(row["variant_kind"] == "base" for row in members):
            errors.append(f"{family_id} 缺少 base 变体")
        for row in members:
            if row["origin"] == "real_population":
                errors.append(f"{row['id']} 不得标记为 real_population")
            if not isinstance(row["meaning_preserving"], bool):
                errors.append(f"{row['id']} 的 meaning_preserving 必须是布尔值")
            if row["variant_kind"] != "base" and row["question"] == members[0]["question"]:
                errors.append(f"{row['id']} 与 base 问法相同")
    return errors


def summarize(rows: list[dict]) -> str:
    families = {row["family_id"] for row in rows}
    preserving = sum(1 for row in rows if row["meaning_preserving"])

    def _counter(field: str) -> str:
        return json.dumps(dict(Counter(row[field] for row in rows)), ensure_ascii=False)

    lines = [
        f"families={len(families)} rows={len(rows)}",
        f"meaning_preserving={preserving} risky={len(rows) - preserving}",
        "variant_kind=" + _counter("variant_kind"),
        "question_type=" + _counter("question_type"),
        "entity_form=" + _counter("entity_form"),
        "label_confidence=" + _counter("label_confidence"),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成意图鲁棒性种子与改写族（任务卡 A 的 A2' 输入）"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="只校验不写文件")
    parser.add_argument("--quiet", action="store_true", help="不打印统计")
    args = parser.parse_args(argv)

    generated = build_rows()
    preserved = load_preserved(args.output)
    generated_ids = {row["id"] for row in generated}
    collisions = [row["id"] for row in preserved if row["id"] in generated_ids]
    if collisions:
        print(f"保留行与生成行 id 冲突：{sorted(collisions)[:5]}", file=sys.stderr)
        return 1

    rows = generated + sorted(preserved, key=lambda row: str(row["id"]))
    errors = validate(rows)
    if errors:
        for error in errors:
            print(f"校验失败：{error}", file=sys.stderr)
        return 1

    if not args.quiet:
        print(summarize(rows))
        if preserved:
            print(f"preserved_rows={len(preserved)}")

    if args.check:
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    tmp_path = args.output.with_suffix(args.output.suffix + ".tmp")
    tmp_path.write_text(payload, encoding="utf-8")
    tmp_path.replace(args.output)
    print(f"written={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
