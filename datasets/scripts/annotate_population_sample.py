"""把生产总体样本标注为 datasets/intent/intent_cases_population.jsonl（任务卡 A 的 A2 输入）。

标注口径遵循 datasets/intent/annotation_guide.md §4/§5；本脚本只做「标注表 + 拼装 + 校验」，
不调用分类器、不读取分类器输出，**不得**根据分类器结果反向修改 expected。

标注表是人工判断的显式记录：第二人复核时直接改 ANNOTATIONS 里的元组即可，
改完重新运行本脚本即可重生成数据集。

用法（项目根目录）：

    .\\.venv\\Scripts\\python.exe datasets\\scripts\\annotate_population_sample.py
    .\\.venv\\Scripts\\python.exe datasets\\scripts\\annotate_population_sample.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PATH = REPO_ROOT / "qoder" / "population_sample.jsonl"
EXISTING_CASES = REPO_ROOT / "datasets" / "intent" / "intent_cases.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "intent" / "intent_cases_population.jsonl"
SOURCE_TAG = "population:2026-11-25..2026-12-09"

# 允许取值集合；ANNOTATIONS 里出现集合外的值时校验直接失败，避免复核改表时写错枚举。
TASK_INTENTS = frozenset(
    {
        "feature_consultation",
        "feature_requirement",
        "knowledge_qa",
        "business_query",
        "smalltalk",
        "clarification",
        "unsupported",
    }
)
ASPECTS = frozenset(
    {
        "definition",
        "unit",
        "source",
        "version",
        "lookup",
        "usage",
        "lineage",
        "quality",
        "existence",
    }
)
LABEL_CONFIDENCES = frozenset({"high", "medium", "low"})
LABEL_KINDS = frozenset(
    {"question", "chatter", "noise", "cross_turn", "cross_turn_reply", "test"}
)

# ---------------------------------------------------------------------------
# ANNOTATIONS 字段说明（每条样本一个 13 元组，顺序固定，不得增删字段）
#
#  1. index                int    样本序号（1 起），与 population_sample.jsonl 行序一一对应；
#                                 同时决定 id = f"POP-{index:04d}"。改动顺序必须同步改样本文件。
#  2. task_intent          str    用户问题的任务类型。作用：评测分类器的 task 混淆矩阵与 macro-F1。
#                                 可选值（与 ai_service/contracts/agent.py 的 TaskIntent 一致）：
#                                   feature_consultation  针对某特征的咨询（口径/单位/来源/存在性）
#                                   feature_requirement   要求新增/变更特征
#                                   knowledge_qa          平台流程/规范/文档类（不指向具体特征）
#                                   business_query        线上数据量/报表/大盘（当前应拒答）
#                                   smalltalk             问候、确认、寒暄
#                                   clarification         用户在澄清/纠正上一轮（需配合 history）
#                                   unsupported           非平台问题、噪声、测试消息
#                                 判定规则：域外问题必须标 unsupported 且 out_of_scope=true，
#                                 不得为了「像问题」而标成 knowledge_qa。
#  3. aspects              tuple  问题真正要求回答的方面，只标「必须命中」的方面，可多个。
#                                 可选值（与 Aspect 一致）：definition / unit / source / version /
#                                 lookup / usage / lineage / quality / existence。
#                                 判定规则：「X 是什么/怎么算/口径」= definition；
#                                 「X 是哪个特征」= lookup；「X 来自哪张表/上游」= source；
#                                 「有没有 X」= existence。合并消息里的多个子问题若指向同一对象，
#                                 合并成一个方面即可。
#  4. forbidden_aspects    tuple  明确不得被误判的方面；用于捕捉高危误判。
#                                 规则：aspects 不含 existence 时，必须把 existence 列入本字段；
#                                 存在性问题本字段必须为空（脚本会校验）。
#  5. feature_ref          str|None  用户明确说出的「单一名称原文」。
#                                 作用：评测分类器的 feature_ref 精确率/召回率。
#                                 可选值：ASCII 字段名原文（如 order_pay_amount_1d）；
#                                 None 表示不写入 expected.feature_ref（视为不可评测）。
#                                 判定规则：中文特征名、多个名称、代词、泛称一律填 None
#                                 （与既有金标口径一致，避免把「不该抽 ref」误算成漏抽）。
#  6. needs_clarification  bool   是否必须在查目录/RAG 之前就澄清。
#                                 规则：仅「缺主体、多名称、存在性+属性混合、存在性+泛称/中文名」
#                                 为 true；「等目录返回候选再选」不算（那是 clarification_stage）。
#  7. out_of_scope         bool   是否属于平台范围之外（天气、写诗、预算、组织架构、测试消息等）。
#                                 用于域外召回率与误拒率；域外必须同时标 task_intent=unsupported。
#  8. history_required     bool   是否依赖上一轮上下文（省略主语、指代、纠正、回答上一问）。
#                                 作用：标注「样本缺 history 时无法可靠标注」，并供评测单独分层。
#  9. label_confidence     str    标注者对本次判定的把握。作用：低置信样本在复核时优先处理。
#                                 枚举：high（无歧义）/ medium（合理分歧，如中文名解析）/
#                                 low（缺上下文或本身是噪声/测试消息）。
# 10. label_kind           str    样本性质分类。作用：决定是否计入总体率，以及分层口径。
#                                 可选值：
#                                   question           真实业务问题（默认计入总体率）
#                                   chatter            问候/确认类寒暄
#                                   noise              无意义片段（单字、纯数字、情绪化内容）
#                                   cross_turn         依赖上一轮的指代/纠正
#                                   cross_turn_reply   对上一轮的回答（如「没有」「ok」）
#                                   test               测试消息或机器人自发内容
# 11. context_missing      bool   样本是否缺少标注所必需的上下文（当前抽样脚本未导出 history）。
#                                 规则：为 true 时必须同时 exclude_from_rate=true（脚本校验）。
# 12. exclude_from_rate    bool   是否排除在总体率之外。作用：避免把无法可靠标注的样本算进总体率。
#                                 判定规则：noise / test / context_missing 一律为 true；
#                                 若复核时补齐了 history，可把对应样本改回 false。
# 13. note                 str    判定理由，一句话。作用：让第二人复核时能直接看到依据，不必重推。
#
# 示例（字段 1..13）：
#   (9, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_30d",
#    False, False, False, "high", "question", False, False, "怎么计算=口径")
# ---------------------------------------------------------------------------
ANNOTATIONS: tuple[tuple, ...] = (
    (1, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "序列构造规则=口径"),
    (2, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (3, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名，不写 feature_ref"),
    (4, "feature_consultation", ("lookup",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "「是哪个特征」=lookup"),
    (5, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (6, "unsupported", (), ("existence",), None,
     False, True, False, "medium", "question", False, False, "组织架构=域外"),
    (7, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (8, "unsupported", (), ("existence",), None,
     True, True, True, "low", "noise", True, True, "单字噪声，缺上下文"),
    (9, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_30d",
     False, False, False, "high", "question", False, False, "怎么计算=口径"),
    (10, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (11, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (12, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (13, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (14, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (15, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (16, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "怎么计算=口径"),
    (17, "feature_consultation", ("definition",), ("existence",), "user_gender",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (18, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (19, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_30d",
     False, False, False, "high", "question", False, False, "是什么特征=definition"),
    (20, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "无疑问词的隐式咨询"),
    (21, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (22, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (23, "unsupported", (), ("existence",), None,
     False, True, False, "high", "question", False, False, "写诗=域外"),
    (24, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (25, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_1d",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (26, "feature_consultation", ("existence",), (), None,
     True, False, False, "medium", "question", False, False, "存在性+中文名；开头 use 为噪声"),
    (27, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (28, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (29, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (30, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "两条消息合并，同一对象两问"),
    (31, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (32, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "两条消息合并，同一对象两问"),
    (33, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (34, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (35, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (36, "unsupported", (), ("existence",), None,
     True, True, True, "low", "noise", True, True, "情绪化噪声，缺上下文"),
    (37, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "分档+缺失值处理=口径"),
    (38, "feature_consultation", ("definition",), ("existence",), None,
     False, False, True, "low", "cross_turn", True, True, "跨轮纠正，样本未导出 history"),
    (39, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (40, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (41, "unsupported", (), ("existence",), None,
     True, False, True, "low", "cross_turn_reply", True, True, "疑似回答上一轮，缺 history"),
    (42, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (43, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (44, "feature_consultation", ("existence",), (), None,
     True, False, False, "medium", "question", False, False, "存在性+泛称，目录前必须澄清"),
    (45, "feature_consultation", ("definition",), ("existence",), "user_content_click_list",
     False, False, False, "high", "question", False, False, "与 POP-0001 同问"),
    (46, "unsupported", (), ("existence",), None,
     True, True, True, "low", "noise", True, True, "纯数字噪声"),
    (47, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_1d",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (48, "feature_consultation", ("definition",), ("existence",), "user_pay_amount_30d",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (49, "unsupported", (), ("existence",), None,
     False, True, False, "high", "question", False, False, "部门预算=域外"),
    (50, "unsupported", (), ("existence",), None,
     True, True, True, "low", "noise", True, True, "噪声，缺上下文"),
    (51, "feature_consultation", ("definition",), ("existence",), "order_pay_amount_1d",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (52, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (53, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (54, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (55, "feature_consultation", ("lookup",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "「是哪个特征」=lookup"),
    (56, "feature_consultation", ("existence",), (), None,
     True, False, False, "medium", "question", False, False, "存在性+中文名，目录前澄清"),
    (57, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "条数+去重=构造口径"),
    (58, "feature_consultation", ("definition",), ("existence",), None,
     True, False, True, "low", "cross_turn", True, True, "指代「这个特征」，样本未导出 history"),
    (59, "unsupported", (), ("existence",), None,
     False, True, False, "high", "question", False, False, "天气=域外"),
    (60, "smalltalk", (), ("existence",), None,
     False, False, True, "low", "chatter", True, True, "可能是跨轮确认，缺 history"),
    (61, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (62, "feature_consultation", ("existence",), (), None,
     True, False, False, "medium", "question", False, False, "存在性+泛称，目录前澄清"),
    (63, "smalltalk", (), ("existence",), None,
     False, False, False, "high", "chatter", False, False, "问候"),
    (64, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
    (65, "unsupported", (), ("existence",), None,
     True, True, False, "low", "test", False, True, "测试消息，非真实咨询"),
    (66, "feature_consultation", ("definition",), ("existence",), "item_sales_cnt_30d",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (67, "feature_consultation", ("definition",), ("existence",), "user_search_query_list",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (68, "feature_consultation", ("definition",), ("existence",), "user_gender",
     False, False, False, "high", "question", False, False, "字段名明确"),
    (69, "feature_consultation", ("existence",), (), None,
     True, False, False, "medium", "question", False, False, "存在性+中文泛称，两条消息合并"),
    (70, "feature_consultation", ("definition",), ("existence",), None,
     False, False, False, "medium", "question", False, False, "中文特征名"),
)


def load_sample(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"找不到总体样本：{path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def build_rows(sample: list[dict]) -> list[dict]:
    if len(sample) != len(ANNOTATIONS):
        raise ValueError(f"样本 {len(sample)} 条与标注表 {len(ANNOTATIONS)} 条不一致")
    rows: list[dict] = []
    for row, ann in zip(sample, ANNOTATIONS, strict=True):
        (
            index,
            task_intent,
            aspects,
            forbidden,
            feature_ref,
            needs_clarification,
            out_of_scope,
            history_required,
            confidence,
            label_kind,
            context_missing,
            exclude_from_rate,
            note,
        ) = ann
        expected: dict = {
            "task_intent": task_intent,
            "aspects": list(aspects),
            "forbidden_aspects": list(forbidden),
            "needs_clarification": needs_clarification,
            "clarification_stage": None,
            "out_of_scope": out_of_scope,
            "history_required": history_required,
        }
        if feature_ref is not None:
            expected["feature_ref"] = feature_ref
        rows.append(
            {
                "id": f"POP-{index:04d}",
                "source": SOURCE_TAG,
                "origin": "real_population",
                "question": row["merged_question"],
                "history": [],
                "oversampled": bool(row.get("oversampled")),
                "expected": expected,
                "annotator": "qoder-agent-llm-prelabel",
                "label_confidence": confidence,
                "label_kind": label_kind,
                "context_missing": context_missing,
                "exclude_from_rate": exclude_from_rate,
                "note": note,
                "production": {
                    "turn_id": row["turn_id"],
                    "turn_status": row.get("turn_status"),
                    "outcome_type": row.get("outcome_type"),
                    "error_code": row.get("error_code"),
                    "has_next_turn_within_minutes": row.get("has_next_turn_within_minutes"),
                    "stratum": row.get("stratum"),
                },
            }
        )
    return rows


def validate(rows: list[dict]) -> list[str]:
    errors: list[str] = []
    ids = [row["id"] for row in rows]
    if len(set(ids)) != len(ids):
        errors.append("id 重复")
    if EXISTING_CASES.exists():
        existing = {
            json.loads(line)["id"]
            for line in EXISTING_CASES.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        clash = existing & set(ids)
        if clash:
            errors.append(f"与既有样本 id 冲突：{sorted(clash)[:5]}")
    for row in rows:
        if row["origin"] != "real_population":
            errors.append(f"{row['id']} origin 必须是 real_population")
        if row["label_confidence"] not in LABEL_CONFIDENCES:
            errors.append(f"{row['id']} label_confidence 非法：{row['label_confidence']}")
        if row["label_kind"] not in LABEL_KINDS:
            errors.append(f"{row['id']} label_kind 非法：{row['label_kind']}")
        if row["context_missing"] and not row["exclude_from_rate"]:
            errors.append(f"{row['id']} context_missing 必须同时 exclude_from_rate=true")
        expected = row["expected"]
        if expected["task_intent"] not in TASK_INTENTS:
            errors.append(f"{row['id']} task_intent 非法：{expected['task_intent']}")
        unknown_aspects = set(expected["aspects"]) - ASPECTS
        if unknown_aspects:
            errors.append(f"{row['id']} aspects 含非法值：{sorted(unknown_aspects)}")
        unknown_forbidden = set(expected["forbidden_aspects"]) - ASPECTS
        if unknown_forbidden:
            errors.append(f"{row['id']} forbidden_aspects 含非法值：{sorted(unknown_forbidden)}")
        required_keys = (
            "task_intent",
            "aspects",
            "needs_clarification",
            "out_of_scope",
            "history_required",
        )
        for key in required_keys:
            if key not in expected:
                errors.append(f"{row['id']} 缺少 expected.{key}")
        if expected["task_intent"] == "feature_consultation" and "existence" in expected["aspects"]:
            if expected["forbidden_aspects"]:
                errors.append(f"{row['id']} 存在性问题不应同时设置 forbidden_aspects")
        has_existence = "existence" in expected["aspects"]
        if not has_existence and "existence" not in expected["forbidden_aspects"]:
            errors.append(f"{row['id']} 非存在性问题必须把 existence 列入 forbidden_aspects")
        if row["label_kind"] == "cross_turn" and not expected["history_required"]:
            errors.append(f"{row['id']} cross_turn 必须标记 history_required")
    return errors


def summarize(rows: list[dict]) -> str:
    def _count(field: str) -> str:
        return json.dumps(dict(Counter(row[field] for row in rows)), ensure_ascii=False)

    questions = Counter(row["question"] for row in rows)
    repeated = {q: n for q, n in questions.items() if n > 1}
    lines = [
        f"rows={len(rows)} unique_questions={len(questions)}",
        "task_intent=" + json.dumps(
            dict(Counter(row["expected"]["task_intent"] for row in rows)), ensure_ascii=False
        ),
        "label_kind=" + _count("label_kind"),
        "label_confidence=" + _count("label_confidence"),
        f"exclude_from_rate={sum(1 for row in rows if row['exclude_from_rate'])}",
        f"context_missing={sum(1 for row in rows if row['context_missing'])}",
        f"repeated_questions={len(repeated)} repeated_rows={sum(repeated.values())}",
    ]
    for question, count in sorted(repeated.items(), key=lambda item: -item[1])[:5]:
        lines.append(f"  x{count} {question[:60]}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="标注生产总体样本为 intent_cases_population.jsonl")
    parser.add_argument("--sample", type=Path, default=SAMPLE_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="只校验不写文件")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    sample = load_sample(args.sample)
    rows = build_rows(sample)
    errors = validate(rows)
    if errors:
        for error in errors:
            print(f"校验失败：{error}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(summarize(rows))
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
