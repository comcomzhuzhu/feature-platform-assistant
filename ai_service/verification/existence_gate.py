"""存在断言文本门禁（R5 verification 专用）。

设计依据：``docs/agent-runtime-selection.md`` §8。

非 ``EXISTENCE`` claim 只能描述口径、来源、用法等事实，**不得陈述特征存在/不存在**。
本模块把可见文本归一化（NFKC、去零宽/格式字符、去引用标记与 URL、合并中文空白、
展开英文否定缩约），再按主句检查存在谓词；条件从句、通用方法句与“不能据此推断”
等安全表述放行。

该实现从旧 ``contracts/claims.py`` 的同名门禁重写迁入（不 import 旧模块），
保持原有严格度。
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote

_CITATION_MARKER = re.compile(r"\[S\d+\]", re.IGNORECASE)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_EXISTENCE_OBJECT_PATTERN = (
    r"(?:[A-Za-z_][A-Za-z0-9_.]*|该特征|这个特征|上述特征|"
    r"该字段|这个字段|上述字段|该指标|这个指标|上述指标|特征|字段|指标)"
)
_EXISTENCE_VERB = (
    r"(?:查询|查|检索|搜索|搜|找到|查找|找|发现|收录|登记|注册|录入|列入|加入|添加)"
)
_EXISTENCE_PREFIX = (
    r"(?:未|没|没有|无|不|已|已经|曾|曾经|尚未|并未|可以|可|能|能够|是否|有无)"
)
_EXISTENCE_RESULT = r"(?:不到|不着|到|得|过|了|吗|么)"
_CATALOG_LOCATION = r"(?:特征目录|目录|特征平台|平台|系统)"
_EXISTENCE_PREDICATE = re.compile(
    r"(?:不存在|存在|查无|并无|已上线)"
    rf"|(?:不|没|没有|未|并未|尚未)在{_CATALOG_LOCATION}(?:中|里|内)?"
    rf"|(?:已|已经|曾|曾经)?在(?:权威)?{_CATALOG_LOCATION}(?:中|里|内)"
    rf"|(?:位于|存在于|收录于|收录在|登记于|登记在|列入|纳入|包含)"
    rf"(?:权威)?{_CATALOG_LOCATION}(?:中|里|内)?"
    rf"|{_CATALOG_LOCATION}(?:中|里|内)?\s*(?:已经|已)?\s*包含\s*{_EXISTENCE_OBJECT_PATTERN}"
    rf"|(?:被|已|已经|曾|曾经)?(?:收录|登记|录入|加入|添加|纳入|列入)"
    rf"(?:(?:进|入|到|至|于|在)(?:权威)?{_CATALOG_LOCATION}(?:中|里|内)?"
    rf"|(?:权威)?{_CATALOG_LOCATION})"
    rf"|{_EXISTENCE_PREFIX}(?:被|经)?"
    rf"(?:在{_CATALOG_LOCATION}(?:中|里|内)?)?{_EXISTENCE_VERB}(?:{_EXISTENCE_RESULT})?"
    rf"|{_CATALOG_LOCATION}(?:中|里|内)?\s*"
    rf"(?:尚未|并未|未|没|没有|已|已经)?{_EXISTENCE_VERB}(?:{_EXISTENCE_RESULT})?"
    rf"|{_EXISTENCE_VERB}{_EXISTENCE_RESULT}"
    r"|无此(?:特征|字段|指标)"
    rf"|没有(?=\s*(?:找到|查询到|搜到|登记|录入|该|这个|上述)?\s*{_EXISTENCE_OBJECT_PATTERN})"
    rf"|无(?=\s*(?:此|该|这个|上述)?\s*{_EXISTENCE_OBJECT_PATTERN})"
    rf"|(?<![所具没])有(?=\s*(?:该|这个|上述)?\s*{_EXISTENCE_OBJECT_PATTERN})"
    r"|\b(?:exist(?:s|ed)?|found|registered|absent)\b"
    r"|\bnot\s+present\b|\bis\s+present\b"
    r"|\bnot\s+(?:in|included\s+in|listed\s+in|registered\s+in|present\s+in)\s+"
    r"(?:the\s+)?(?:feature\s+)?(?:catalog|platform|system)\b"
    r"|\b(?:is|are|was|were|been|be)\s+(?:in|included\s+in|listed\s+in|"
    r"registered\s+in|present\s+in)\s+(?:the\s+)?(?:feature\s+)?"
    r"(?:catalog|platform|system)\b"
    r"|\bhas\s+not\s+been\s+(?:listed|included|registered|present)\s+"
    r"(?:in|into)\s+(?:the\s+)?(?:feature\s+)?(?:catalog|platform|system)\b"
    r"|\b(?:missing|absent)\s+from\s+(?:the\s+)?(?:feature\s+)?"
    r"(?:catalog|platform|system)\b"
    r"|\b(?:was|were|is|are|been|be|has\s+been|have\s+been)\s+"
    r"(?:added|included|registered)\s+(?:to|into|in)\s+"
    r"(?:the\s+)?(?:feature\s+)?(?:catalog|platform|system)\b"
    r"|\b(?:appears?|contained|exists?)\s+(?:in|within)\s+"
    r"(?:the\s+)?(?:feature\s+)?(?:catalog|platform|system)\b"
    r"|\b(?:can't|couldn't|cannot|can\s+not|could\s+not)\s+"
    r"(?:find|locate|query|search)\b"
    r"|\bthere\s+(?:is|are)\s+no\b"
    r"|\bno\s+such\s+(?:feature|field|metric)\b",
    re.IGNORECASE,
)
_CONDITIONAL_CLAUSE_PREFIX = re.compile(r"^(?:如果|若|当|假设|假如|对于|针对|在)")
_CONCRETE_FIELD_REF = re.compile(r"[A-Za-z_][A-Za-z0-9_]*[_.][A-Za-z0-9_.]+")
_BARE_EXISTENCE_END = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_.]+)\s*(?:没有|无|有)(?:了)?$"
)
_BARE_EXISTENCE_CONCLUSION = re.compile(
    r"^(?:没有|无|有|不存在|存在|未找到|未查询到|未检索到|未登记|未录入)(?:了)?$"
)
_CONDITIONAL_PRESENCE = (
    r"(?:不存在|未登记|未查询到|未找到|没找到|未录入|未收录|存在|"
    rf"不在{_CATALOG_LOCATION}(?:中|里|内)?)"
)
_CONCLUSION_ACTION = re.compile(
    r"(?:确认|回答|回复|声称|输出|断言|认定|告诉|说明|说(?:出|道)?)"
)
_CONCLUSION_WITH_EXISTENCE = re.compile(
    r"(?:确认|回答|回复|声称|输出|断言|认定|告诉|说明|说(?:出|道)?)"
    r".{0,80}?(?:不存在|存在|没有|无|未找到|未查询到|未登记|未录入|不在目录)"
)
_GENERIC_CAPABILITY = re.compile(
    r"^(?:可以|可|能|能够)(?:在" + _CATALOG_LOCATION + r"中?)?"
    r"(?:查询|查|检索|搜索|找到).*"
    r"(?:口径|单位|负责人|定义|含义|来源|文档|用法|信息|示例|血缘)"
    r"(?:等)?(?:信息|内容)?(?:即可|就可以)?$"
)
_GENERIC_PROCESS_PREFIX = re.compile(
    r"^(?:检索|查询|搜索|找到)到?(?:相关)?"
    r"(?:文档|资料|证据|结果|知识|chunk).*后"
)
_GENERIC_PROCESS = re.compile(
    r"^(?:检索|查询|搜索|找到)到?(?:相关)?"
    r"(?:文档|资料|证据|结果|知识|chunk).*后"
    r"(?:引用|使用|记录|保留|查看|核对|参考|读取|提取|展示)"
    r"[^，。；]*$"
)
_GENERIC_REGISTERED_CLASS = re.compile(r"已(?:经)?登记的?(?:特征|字段|指标)")
_GENERIC_METHOD_CLAUSE = re.compile(
    r"^(?:如何|怎么|怎样)(?:判断|识别|确认|处理)?"
    r"(?:该|这个|上述)?(?:特征|字段|指标)?(?:是否)?"
    r"(?:存在|不存在|未登记|未查询到)$"
)


def _sanitize_text(text: str) -> str:
    return _CITATION_MARKER.sub("", _URL_PATTERN.sub("", text)).strip()


def _normalize_existence_text(text: str, *, keep_urls: bool = False) -> str:
    decoded = unquote(text)
    visible = decoded if keep_urls else _sanitize_text(decoded)
    normalized = unicodedata.normalize("NFKC", visible)
    normalized = "".join(
        char for char in normalized if unicodedata.category(char) != "Cf"
    )
    normalized = re.sub(r"\s+", " ", normalized).strip().lower()
    normalized = normalized.replace("’", "'")
    normalized = re.sub(r"\bcan't\b", "can not", normalized)
    normalized = re.sub(r"\bcouldn't\b", "could not", normalized)
    normalized = re.sub(r"\bwon't\b", "will not", normalized)
    normalized = re.sub(r"\b(?:isn't|isnot)\b", "is not", normalized)
    normalized = re.sub(r"\b(?:wasn't|wasnot)\b", "was not", normalized)
    normalized = re.sub(r"\b(?:aren't|arenot)\b", "are not", normalized)
    normalized = re.sub(r"\b(?:weren't|werenot)\b", "were not", normalized)
    normalized = re.sub(r"\b(?:doesn't|doesnot)\b", "does not", normalized)
    normalized = re.sub(r"\b(?:didn't|didnot)\b", "did not", normalized)
    normalized = re.sub(r"\b(?:hasn't|hasnot)\b", "has not", normalized)
    normalized = re.sub(r"\b(?:haven't|havenot)\b", "have not", normalized)
    normalized = re.sub(r"\b(?:hadn't|hadnot)\b", "had not", normalized)
    normalized = re.sub(
        r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", normalized
    )
    if keep_urls:
        normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", normalized)
    return normalized


def has_unverified_existence_assertion(text: str, *, keep_urls: bool = False) -> bool:
    """非 ``EXISTENCE`` claim 出现存在结论时返回 True。"""

    visible_text = text if keep_urls else _sanitize_text(text)
    normalized_text = _normalize_existence_text(visible_text, keep_urls=keep_urls)
    for raw_clause in re.split(r"[，,。！？!?；;：:\n]", normalized_text):
        clauses = re.split(
            r"(?:则|那么|并且|而且|但是|但|然而|于是|因此|所以)", raw_clause
        )
        for raw_part in clauses:
            if _clause_has_unverified_existence(raw_part.strip()):
                return True
    return False


def _clause_has_unverified_existence(clause: str) -> bool:
    if not clause:
        return False
    if _BARE_EXISTENCE_END.search(clause) and _CONCRETE_FIELD_REF.search(clause):
        return True
    if _CONCLUSION_WITH_EXISTENCE.search(clause) and not re.search(
        r"(?:不能|无法|不可|不得|不应)\s*(?:据此|由此|直接)?\s*"
        r"(?:确认|回答|声称|输出|断言|认定|说明|说)",
        clause,
    ):
        return True
    if _BARE_EXISTENCE_CONCLUSION.fullmatch(clause):
        return True
    if re.search(
        r"(?:回答|回复|声称|输出|断言|认定|告诉|说明|说(?:出|道)?)"
        r"\s*(?:没有|无|有|不存在|存在|未找到|未查询到|未登记|未录入)(?:了)?$",
        clause,
    ) and not re.search(r"(?:不能|无法|不可|不得|不应)", clause):
        return True
    if not _EXISTENCE_PREDICATE.search(clause):
        return False
    if _GENERIC_METHOD_CLAUSE.fullmatch(clause):
        return False
    if _GENERIC_CAPABILITY.fullmatch(clause) and not _CONCLUSION_ACTION.search(clause):
        return False
    if _GENERIC_PROCESS.fullmatch(clause) and not _CONCLUSION_ACTION.search(clause):
        return False
    if _GENERIC_PROCESS_PREFIX.fullmatch(clause):
        return False
    if _GENERIC_PROCESS_PREFIX.search(clause):
        suffix = _GENERIC_PROCESS_PREFIX.sub("", clause).strip()
        if suffix and _clause_has_unverified_existence(suffix):
            return True
    generic_class_statement = re.search(
        r"已(?:经)?登记的?(?:特征|字段|指标)(?:通常|一般|往往)", clause
    )
    concrete_refs = [
        match.group(0)
        for match in _CONCRETE_FIELD_REF.finditer(clause)
        if match.group(0).lower() not in {"feature_id", "feature_name", "source_id"}
    ]
    if _GENERIC_REGISTERED_CLASS.search(clause) and (
        not _CONCRETE_FIELD_REF.search(clause)
        or (generic_class_statement and not concrete_refs)
    ):
        return False
    if _BARE_EXISTENCE_END.search(clause) and not _CONCRETE_FIELD_REF.search(clause):
        return False
    if re.search(r"(?:没有|无|有)(?:了)?$", clause) and not _CONCRETE_FIELD_REF.search(
        clause
    ) and not re.search(r"(?:该|这个|上述)(?:特征|字段|指标)", clause):
        return False
    if re.search(
        r"(?:不存在|未发现|没有|无)(?:重复|超时|延迟|异常|错误|风险|问题|情况|冲突)",
        clause,
    ):
        return False
    if clause.startswith(("如果", "若", "假设", "假如")) and re.fullmatch(
        r"(?:如果|若|假设|假如).{0,80}?" + _CONDITIONAL_PRESENCE,
        clause,
    ) and not re.search(r"(?:请|应|必须|不得|不要|回答|说|声称|输出)", clause):
        return False
    if re.search(
        r"(?:不能|无法|不足以|不得|不可)"
        r"(?:据此|由此|直接)?"
        r"(?:(?:仅凭|只凭|仅根据).{0,20}?)?"
        r"(?:推断|证明|判断|认定|说明).{0,40}"
        r"(?:不存在|未登记|未找到|未录入|未列入|存在|不在|"
        r"not\s+(?:in|listed|included|present)|missing\s+from)",
        clause,
    ):
        return False
    if _CONDITIONAL_CLAUSE_PREFIX.match(clause) and re.search(
        r"(?:不存在|未登记|未查询到|存在)的(?:字段|特征|指标|情况|记录)",
        clause,
    ):
        return False
    conditional_time = re.search(_CONDITIONAL_PRESENCE + r"时(?!间)", clause)
    if conditional_time:
        suffix = clause[conditional_time.end() :].strip()
        if not suffix or not _clause_has_unverified_existence(suffix):
            return False
    return True
