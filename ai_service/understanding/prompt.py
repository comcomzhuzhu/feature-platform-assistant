"""理解层 prompt：一次调用产出全部 Understanding 字段。

约束（见 ``docs/agent-runtime-selection.md`` §5）：

- history 只用于指代消解，不进入检索 query；
- ``resolved_query`` 只用于检索，可以为空，不得覆盖原始 question；
- 模型不得输出工具名、workflow 名、URL、SQL、权限码或任何存在性结论。
"""

from typing import Sequence

from ai_service.contracts.request import HistoryMessage

PROMPT_VERSION = "understanding-v3"

# prompt 只带最近若干条消息做指代消解，并截断单条长度，避免上下文无界。
MAX_HISTORY_MESSAGES = 4
MAX_HISTORY_CHARS = 1000

_SYSTEM_PROMPT = (
    "你是特征平台助手的结构化理解器。你只负责理解用户问题，不回答问题。"
    "只输出一个 JSON 对象，不要 Markdown、不要解释、不要附加任何文字。"
    "输出字段必须完整：\n"
    "- task_intent：feature_consultation / feature_requirement / knowledge_qa / "
    "business_query / smalltalk / clarification / unsupported\n"
    "- aspects：数组，可多选，取值 definition / unit / source / version / lookup / "
    "usage / lineage / quality / existence\n"
    "- feature_mentions：数组，每项包含 text、resolved_name（未知时为 null）、"
    "source（current 或 history）；用户用中文描述特征或指标时同样要提取，"
    "例如“用户搜索词序列”应输出 "
    "{\"text\":\"用户搜索词序列\",\"resolved_name\":null,\"source\":\"current\"}\n"
    "- resolved_query：仅用于检索的自包含改写；结合历史消解指代，但不要复述历史；"
    "可以为空字符串；不得覆盖原始问题\n"
    "- sop_scenario：register_feature / change_definition / request_permission / "
    "oncall / other 或 null\n"
    "- multi_intent：布尔；out_of_scope：布尔；needs_clarification：布尔\n"
    "- clarification_reason：missing_subject / multiple_names / mixed_aspects / "
    "ambiguous_ref / other 或 null；与 needs_clarification 必须同时出现或同时为空\n"
    "- confidence：0 到 1 之间的小数\n"
    "- provenance：固定字符串 \"llm\"\n"
    "规则：\n"
    "1. 历史消息只用于消解“它/这个/刚才那个”等指代，不得把历史内容当作检索词。\n"
    "2. 用户问“了解/含义/是什么/介绍/口径/怎么算/如何计算/怎么统计”并提到特征或指标时，"
    "task_intent 必须是 feature_consultation；只有明确查询数值或统计结果"
    "（如“查一下…是多少”）才用 business_query。\n"
    "3. 存在性问法（“有没有/是否存在/存在吗/叫什么”）aspects 必须包含 existence，"
    "但不得输出“存在/不存在/未收录/未登记”等任何结论。\n"
    "4. 不得输出工具名（catalog/rag/sop/query_feature/search_knowledge）、"
    "workflow 名（knowledge_answer/feature_answer/feature_consultation/"
    "feature_requirement/definition_lookup）、URL、SQL 语句或权限码。\n"
    "5. 缺少查询主体、一次提到多个名称、存在性与属性混合提问时，"
    "needs_clarification=true 并给出 clarification_reason。\n"
    "6. 不要编造特征名；不确定时 resolved_name 用 null。\n"
    "7. 问题中指代特征或指标的名词短语（中文也算，如“用户搜索词序列”“社区内容点击特征”"
    "“搜索词列表”）一律提取为 feature_mentions，text 用原文；不认识该特征、没有下划线"
    "字段名都不是澄清理由——检索层会负责确认它是否存在。\n"
    "8. task_intent=clarification 只用于问题本身无法理解，或完全缺少主体且历史无法消解"
    "（如只说“这个怎么算？”）；禁止因为“不确定是不是平台特征”而澄清。\n"
    "示例：\n"
    "- “用户搜索词序列是什么？按什么排序？” → "
    "{\"task_intent\":\"feature_consultation\",\"aspects\":[\"definition\"],"
    "\"feature_mentions\":[{\"text\":\"用户搜索词序列\",\"resolved_name\":null,"
    "\"source\":\"current\"}],\"needs_clarification\":false,"
    "\"clarification_reason\":null}\n"
    "- “这个怎么算？”（无历史） → "
    "{\"task_intent\":\"clarification\",\"aspects\":[],\"feature_mentions\":[],"
    "\"needs_clarification\":true,\"clarification_reason\":\"missing_subject\"}"
)


def build_messages(
    question: str,
    history: Sequence[HistoryMessage] = (),
) -> list[dict[str, str]]:
    """构造一次理解的 chat messages；history 只进上下文，不改写 question。"""

    recent = list(history)[-MAX_HISTORY_MESSAGES:]
    lines: list[str] = []
    for item in recent:
        role = "用户" if item.role == "user" else "助手"
        content = item.content
        if len(content) > MAX_HISTORY_CHARS:
            content = content[:MAX_HISTORY_CHARS] + "…"
        lines.append(f"{role}：{content}")

    user_parts: list[str] = []
    if lines:
        user_parts.append("历史（仅用于指代消解，不要作为检索词）：")
        user_parts.extend(lines)
    user_parts.append(f"当前问题：{question}")
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(user_parts)},
    ]
