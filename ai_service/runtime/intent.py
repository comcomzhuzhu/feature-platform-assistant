"""分层意图分类与兼容矩阵。

MVP 使用规则分类（``provenance="rule"``），不依赖模型 function calling。
不在兼容矩阵内的组合视为结构化输出无效：调用方最多修复一次，仍失败则 DEGRADED。
"""

from __future__ import annotations

import re
import unicodedata

from ai_service.contracts.agent import (
    Aspect,
    FeatureRoute,
    IntentResult,
    TaskIntent,
)
from ai_service.feature_identity import normalize_feature_ref
from ai_service.settings import get_ai_settings

# 兼容矩阵：TaskIntent -> 允许的 FeatureRoute 集合（None 表示必须为空）。
_ALLOWED_ROUTES: dict[TaskIntent, frozenset[FeatureRoute | None]] = {
    TaskIntent.FEATURE_CONSULTATION: frozenset(
        {FeatureRoute.EXISTING, FeatureRoute.UNSURE, FeatureRoute.POTENTIAL_GAP}
    ),
    TaskIntent.FEATURE_REQUIREMENT: frozenset(
        {FeatureRoute.POTENTIAL_GAP, FeatureRoute.EXISTING, FeatureRoute.UNSURE}
    ),
    TaskIntent.KNOWLEDGE_QA: frozenset({None}),
    TaskIntent.SMALLTALK: frozenset({None}),
    TaskIntent.UNSUPPORTED: frozenset({None}),
    TaskIntent.CLARIFICATION: frozenset({None}),
    # business_query 在 MVP 不启用；Router 必须把它映射为 unsupported。
    TaskIntent.BUSINESS_QUERY: frozenset({None}),
}

_GREETING = re.compile(r"^(你好|您好|hi|hello|在吗|早上好|下午好|晚上好)[!！。,.，\s]*$", re.I)
_REQUIREMENT_WORDS = ("新增", "加一个", "需要开发", "希望支持", "变更", "扩展", "能不能加", "补充")
_FEATURE_WORDS = ("特征", "字段", "口径", "单位", "血缘", "来源", "版本", "feature", "user_")
_KNOWLEDGE_WORDS = ("流程", "规则", "怎么接入", "文档", "平台", "规范", "说明")
_BUSINESS_WORDS = ("现在有多少", "线上有多少", "大盘", "报表", "统计", "实时状态", "查一下线上")
_EXISTENCE_WORDS = (
    "是否存在",
    "存在吗",
    "存在么",
    "有这个特征吗",
    "有这个字段吗",
    "是否都存在",
    "是否都有",
    "有没有都",
    "有吗",
    "是否已存在",
    "是否已经存在",
    "存不存在",
    "存在不存在",
    "有没有",
    "是否已收录",
    "是否已经收录",
    "收录了吗",
    "收录于",
    "收录在",
    "收录到",
    "收录进",
    "加入目录",
    "加入特征目录",
    "加入到目录",
    "加入到特征目录",
    "添加进",
    "添加到",
    "添加至",
    "添加到目录",
    "添加到特征目录",
    "添加了吗",
    "添加了没有",
    "是否已添加",
    "是否已经添加",
    "已添加",
    "已经添加",
    "已在目录",
    "已经在目录",
    "位于",
    "是否已找到",
    "是否已经找到",
    "找到了吗",
    "找到了没有",
    "找到没有",
    "找到没",
    "查到没有",
    "查到没",
    "搜到没有",
    "搜到没",
    "查询到没有",
    "查询到没",
    "检索到没有",
    "检索到没",
    "找着了吗",
    "找着没有",
    "找着没",
    "查到了吗",
    "查到了没有",
    "搜到了吗",
    "搜到了没有",
    "查询到了吗",
    "查询到了没有",
    "检索到了吗",
    "检索到了没有",
    "能找到吗",
    "可以找到吗",
    "是否能找到",
    "是否可以找到",
    "查得到吗",
    "找得到吗",
    "搜得到吗",
    "查询得到吗",
    "检索得到吗",
    "搜到吗",
    "可以查到吗",
    "能查到吗",
    "是否可查",
    "可以检索到吗",
    "能查询到吗",
    "是否已登记",
    "是否已经登记",
    "登记了吗",
    "是否已录入",
    "是否已经录入",
    "录入了吗",
    "未列入",
    "尚未列入",
    "是否已列入",
    "是否已经列入",
    "列入了吗",
    "还在吗",
    "还在么",
    "有无",
)
# “平台有 user_gender 吗”中的“有……吗”是存在性问法；不能用宽松的
# “有”单字匹配，以免把“所有/有效/具有”等普通语境误路由为存在性。
_EXISTENCE_FRAME = re.compile(
    r"^(?:请问|想问一下|我想知道)?[，,]?\s*"
    r"(?:目前|现在|当前)?(?:平台|系统|目录|特征平台)?(?:还有|有)[^？?！!]{1,160}(?:吗|么|呢)[？?]?$"
)
_ATTRIBUTE_WORDS = (
    "单位", "量纲", "取值范围", "上游表", "上游", "来源", "血缘", "示例", "例子", "样例",
    "口径", "定义", "含义", "版本", "负责人", "域", "状态", "延迟", "质量",
)
_ATTRIBUTE_QUESTION = re.compile(
    r"(?:的\s*(?:" + "|".join(_ATTRIBUTE_WORDS) + r")"
    r"|(?:" + "|".join(_ATTRIBUTE_WORDS) + r")\s*(?:是否|有没有|有无)?\s*(?:存在|有)?"
    r"|(?:" + "|".join(_ATTRIBUTE_WORDS) + r")\s*有吗)"
    r"(?:吗|呢|？|\?|$)"
)
_DOCUMENT_QUESTION = re.compile(r"(?:接入文档|使用文档|开发文档|平台文档|相关文档|文档|说明)")
_DOCUMENT_NOUN = re.compile(
    r"(?:接入文档|使用文档|开发文档|平台文档|相关文档|文档|"
    r"接入说明|使用说明|开发说明|平台说明|相关说明)"
)
_CONCRETE_EXISTENCE_REF = re.compile(r"[A-Za-z_][A-Za-z0-9_]*[_.][A-Za-z0-9_.]+")
_ENGLISH_ATTRIBUTE_QUESTION = re.compile(
    r"\b(?:upstream\s+table|upstream|lineage|unit|definition|meaning|version|"
    r"owner|domain|example|sample|source)\b.*\b(?:have|has|exist|registered|found)\b"
    r"|\b(?:have|has)\s+(?:an?\s+)?(?:upstream\s+table|unit|example|source|owner|domain)\b",
    re.IGNORECASE,
)
_HAS_FEATURE_OBJECT = re.compile(
    r"(?:是否有|有没有|有无)\s*"
    r"(?:这个|该|上述)?(?:特征|字段|指标)"
    r"|(?:是否有|有没有|有无)[^？?！!]{0,48}"
    r"(?=[A-Za-z_][A-Za-z0-9_]*[_.][A-Za-z0-9_])"
)
_FIND_VERBS = (
    r"(?:查询到|检索到|搜索到|找到|查到|搜到|找着|查找|"
    r"找得到|查得到|搜得到|查询得到|检索得到)"
)
_CAN_FIND_CATALOG = re.compile(
    r"(?:可以|能|能够|是否可以|是否能|能否|可否|能不能)"
    r"(?:在|于)?(?:平台|系统|目录|特征平台)?中?"
    + _FIND_VERBS
    + r".{0,120}(?:吗|么|呢)?[？?]?$"
    r"|^(?:" + _FIND_VERBS + r")\s*[A-Za-z_][A-Za-z0-9_.]{0,255}"
    r"\s*(?:了)?\s*(?:吗|么|呢|没有)[？?]?$"
)
_CATALOG_LOCATION_QUESTION = re.compile(
    r"在不在"
    r"(?:特征目录|目录|特征平台|平台|系统)(?:中|里|内)?"
    r"|(?:是否|能否|可否|有没有|有无)"
    r"[^？?！!]{0,40}?(?:在|位于)"
    r"(?:特征目录|目录|特征平台|平台|系统)(?:中|里|内)?"
    r"|(?:在|位于)(?:特征目录|目录|特征平台|平台|系统)(?:中|里|内)?"
    r"[^？?！!]{0,40}(?:吗|么|呢|没有)[？?]?$"
)
_EXISTENCE_POSTFIX_ACTION = re.compile(
    r"[A-Za-z_][A-Za-z0-9_.]{0,255}\s*"
    r"(?:是否|有无|有没有)?\s*(?:已经|已)?\s*"
    r"(?:" + _FIND_VERBS + r"|收录|登记|录入)(?:了)?\s*(?:吗|么|呢)?[？?]?$"
)
_EXISTENCE_POSTFIX_YOU_WU = re.compile(
    r"(?:" + _CONCRETE_EXISTENCE_REF.pattern + r"|该特征|这个特征|该字段|这个字段)"
    r"\s*有无\s*[？?]?$"
)
_ENGLISH_EXISTENCE = re.compile(
    r"\b(?:does|do|did|is|are|was|were|has|have|had|can|could)\b.{0,160}"
    r"\b(?:exist(?:s|ed)?|find|locate|found|registered|listed|absent|present|there|have)\b"
    r"|\b(?:is|are|was|were|isn't|aren't|wasn't|weren't|has|have|did)\b.{0,160}"
    r"\b(?:in|inside|missing\s+from|listed\s+in|included\s+in|"
    r"added\s+to|been\s+added\s+to|appears?\s+in)\s+"
    r"(?:the\s+)?(?:feature\s+)?(?:catalog|platform|system)\b",
    re.IGNORECASE,
)
_CATALOG_CONTAINS_QUESTION = re.compile(
    r"(?:特征目录|目录|特征平台|平台|系统)(?:中|里|内)?(?:已经|已)?包含"
    r"|(?:是否|有没有|有无)?包含在(?:特征目录|目录|特征平台|平台|系统)"
)
_EXISTENCE_CHOICE = re.compile(
    r"哪个(?:存在|有|在|已(?:经)?(?:登记|收录|录入))"
    r"|哪一(?:个|些)(?:存在|有|在)"
    r"|\bwhich\b[^？?！!]{0,160}?\b(?:exists?|is\s+present|is\s+registered)\b",
    re.IGNORECASE,
)
# 唯一引用被移除后，剩余文本只能是白名单中的礼貌语、范围词、指代词和存在问法。
# 不允许“以及另一个中文名”等未知残留，避免只查询第一个引用却回答整句。
_EXISTENCE_POLITENESS = r"(?:请问|想问一下|我想知道|麻烦问一下|帮我查一下|查一下)?"
_EXISTENCE_SCOPE = r"(?:特征平台|平台|系统|目录)?"
_EXISTENCE_SCOPE_LOCALIZER = r"(?:中|里|内|上|中里)?"
_EXISTENCE_TIME = r"(?:目前|现在|当前|已经)?"
_EXISTENCE_SCOPE_PREFIX = (
    r"(?:" + _EXISTENCE_TIME + r"?在?" + _EXISTENCE_SCOPE
    + _EXISTENCE_SCOPE_LOCALIZER + r"的?)?"
)
_EXISTENCE_OBJECT = (
    r"(?:这个特征|这个字段|这个指标|该特征|该字段|该指标|特征|字段|指标)?"
)
_EXISTENCE_ENGLISH_TIME = r"(?:already|currently|now)?"
_EXISTENCE_PREDICATE = (
    r"(?:有没有|是否存在|是否有|有无|存在吗|存在么|有这个特征吗|有这个字段吗|"
    r"是否都存在|是否都有|有没有都|有吗|是否已存在|是否已经存在|存不存在|存在不存在|"
    r"是否已收录|是否已经收录|收录了吗|是否已找到|是否已经找到|"
    r"是否(?:已经|已)?(?:登记|录入|收录)|"
    r"(?:已经|已)?(?:登记|录入|收录)(?:了)?|"
    r"能找到吗|可以找到吗|是否能找到|是否可以找到|查得到吗|搜得到吗|搜到吗|"
    r"可以查到吗|能查到吗|是否可查|可以检索到吗|能查询到吗|"
    r"可以在目录中找到吗|能在目录中找到吗|可以在平台中找到吗|能在平台中找到吗|"
    + _FIND_VERBS
    + r"(?:了)?|还有|有)"
)
_EXISTENCE_PARTICLE = r"(?:吗|么|呢|啊|没有|谢谢|感谢)?"
# 引用前：可位于句首的礼貌语、平台/目录范围、时间与指代词。
_EXISTENCE_BEFORE_REF = re.compile(
    r"^(?:"
    + _EXISTENCE_POLITENESS
    + r"(?:可以|能|能够|是否可以|是否能|能否|可否|能不能)?(?:在"
    + _EXISTENCE_SCOPE
    + _EXISTENCE_SCOPE_LOCALIZER
    + r")?"
    + r"(?:找到|查到|搜到|查询到|检索到)"
    + r"|"
    + _EXISTENCE_POLITENESS
    + r"(?:是否|有没有)?(?:已经|已)?(?:找到|查到|搜到|查询到|检索到|登记|录入|收录)"
    + r"|"
    + _EXISTENCE_POLITENESS
    + _EXISTENCE_SCOPE_PREFIX
    + _EXISTENCE_TIME
    + _EXISTENCE_PREDICATE
    + r"(?:在"
    + _EXISTENCE_SCOPE
    + _EXISTENCE_SCOPE_LOCALIZER
    + r")?"
    + _EXISTENCE_OBJECT
    + r"|"
    + _EXISTENCE_POLITENESS
    + _EXISTENCE_SCOPE_PREFIX
    + _EXISTENCE_TIME
    + _EXISTENCE_OBJECT
    + r")$"
)
# 引用后：平台中（在引用前）已被剥离，这里允许“在平台中”等后置位置短语。
_EXISTENCE_AFTER_REF = re.compile(
    r"^(?:"
    + _EXISTENCE_SCOPE_PREFIX
    + _EXISTENCE_TIME
    + _EXISTENCE_OBJECT
    + _EXISTENCE_PREDICATE
    + _EXISTENCE_OBJECT
    + _EXISTENCE_PARTICLE
    + r"|"
    + r"在"
    + _EXISTENCE_SCOPE
    + _EXISTENCE_SCOPE_LOCALIZER
    + _EXISTENCE_TIME
    + _EXISTENCE_OBJECT
    + _EXISTENCE_PREDICATE
    + _EXISTENCE_OBJECT
    + _EXISTENCE_PARTICLE
    + r"|"
    + r"(?:是否|能否|可否|有没有|有无)?在"
    + _EXISTENCE_SCOPE
    + _EXISTENCE_SCOPE_LOCALIZER
    + r"(?:吗|么|呢|没有)?"
    + r"|"
    + _EXISTENCE_OBJECT
    + _EXISTENCE_PARTICLE
    + r")$"
)
_ENGLISH_EXISTENCE_RESIDUE = re.compile(
    r"^"
    + _EXISTENCE_ENGLISH_TIME
    + r"(?:"
    r"(?:does|do)(?:the)?(?:feature)?(?:catalog|platform|system)?"
    + _EXISTENCE_ENGLISH_TIME
    + r"have"
    r"|(?:does|do|did|is|are)(?:there)?|can|could|has|have|had|was|were"
    r"|didyou|haveyou"
    r")?"
    + _EXISTENCE_ENGLISH_TIME
    + r"(?:find|found|existed|exist|registered|listed|absent|present|have)?"
    r"(?:ornot|yet|inthe(?:feature)?(?:catalog|platform|system)|"
    r"inside(?:the)?(?:feature)?(?:catalog|platform|system)|"
    r"be(?:found|registered|listed|absent|present)"
    r"(?:inthe(?:feature)?(?:catalog|platform|system))?|"
    r"presentinthe(?:feature)?(?:catalog|platform|system)|"
    r"withthe(?:feature)?(?:catalog|platform|system))?"
    r"(?:please|thanks|thankyou)?$"
)
# 严格单名称路由的封闭词元表。引用外的文本先按最长词消解；任何未登记的
# 中文片段（可能是第二个名称）或英文单词都会令 strict_single=False。
_EXISTENCE_RESIDUE_TOKENS = tuple(
    sorted(
        {
            "请问", "想问一下", "我想知道", "我想确认", "想确认", "确认一下",
            "麻烦问一下", "帮我查一下", "查一下",
            "目前", "现在", "当前", "已经", "已",
            "特征平台", "平台", "系统", "特征目录", "权威特征目录", "目录",
            "中里", "里面", "里", "中", "内", "上", "的", "在", "于", "到", "进", "至",
            "权威", "位于", "存在于", "收录于", "收录在", "收录到", "收录进",
            "被收录到", "被收录进", "被收录", "被加入", "加入到", "加入",
            "被添加进", "被添加到", "被添加至", "添加进", "添加到", "添加至",
            "添加了吗", "添加了没有", "是否已添加", "是否已经添加",
            "已添加", "已经添加", "添加", "包含", "包含在",
            "登记于", "登记在", "登记到", "登记进", "列入", "纳入",
            "这个特征", "这个字段", "这个指标",
            "该特征", "该字段", "该指标",
            "上述特征", "上述字段", "上述指标",
            "特征", "字段", "指标", "这个", "该", "上述",
            "是否", "有没有", "有无", "能不能", "能否", "可否", "在不在",
            "可以", "可", "能", "能够",
            "存在不存在", "存不存在", "是否存在", "存在",
            "还有", "还有吗", "有",
            "是否已经存在", "是否已经收录", "是否已经找到",
            "是否已存在", "是否已收录", "是否已找到",
            "是否已登记", "是否已经登记", "是否已录入", "是否已经录入",
            "是否已列入", "是否已经列入", "未列入", "尚未列入", "列入了吗",
            "还在吗", "还在么",
            "是否都存在", "是否都有", "有没有都",
            "找到了没有", "查到了没有", "搜到了没有", "查询到了没有", "检索到了没有",
            "找到没有", "查到没有", "搜到没有", "查询到没有", "检索到没有",
            "找到了吗", "查到了吗", "搜到了吗", "查询到了吗", "检索到了吗",
            "找到没", "查到没", "搜到没", "查询到没", "检索到没",
            "找着了吗", "找着没有", "找着没",
            "能找到吗", "可以找到吗", "是否能找到", "是否可以找到",
            "查得到吗", "找得到吗", "搜得到吗", "查询得到吗", "检索得到吗",
            "可以查到吗", "能查到吗", "是否可查", "可以检索到吗", "能查询到吗",
            "可以在目录中找到吗", "能在目录中找到吗",
            "可以在平台中找到吗", "能在平台中找到吗",
            "收录了吗", "登记了吗", "录入了吗",
            "找到", "查到", "搜到", "查询到", "检索到", "搜索到", "找着",
            "收录", "登记", "录入", "注册", "发现",
            "了", "吗", "么", "呢", "啊", "没有", "没", "谢谢", "感谢",
        },
        key=len,
        reverse=True,
    )
)
_EXISTENCE_RESIDUE_TOKEN_RE = re.compile(
    "|".join(re.escape(token) for token in _EXISTENCE_RESIDUE_TOKENS)
)
_ENGLISH_RESIDUE_WORDS = frozenset(
    {
        "a", "an", "the", "this", "that", "these", "those", "feature", "field",
        "metric", "catalog", "catalogue", "platform", "system", "currently",
        "now", "already", "please", "thanks", "thank", "you", "your", "can",
        "could", "we", "i", "me", "is", "are", "was",
        "were", "be", "been", "there", "it", "does", "do", "did", "can", "could",
        "has", "have", "had", "found", "find", "locate", "located", "exist",
        "existed", "exists", "registered", "listed", "included", "missing",
        "added", "appears", "appear", "contained", "within", "to",
        "absent", "present", "in", "inside", "at", "on", "from", "into",
        "or", "not", "yet",
        "with", "isn", "aren", "wasn", "weren", "doesn", "didn", "can", "couldn",
        "t",
    }
)


_ASPECT_WORDS: tuple[tuple[Aspect, tuple[str, ...]], ...] = (
    (Aspect.EXISTENCE, _EXISTENCE_WORDS),
    (Aspect.DEFINITION, ("定义", "含义", "口径", "是什么")),
    (Aspect.UNIT, ("单位", "量纲", "取值范围")),
    (Aspect.SOURCE, ("来源", "上游", "哪张表")),
    (Aspect.VERSION, ("版本", "生效", "历史版本")),
    (Aspect.USAGE, ("怎么用", "用法", "接入")),
    (Aspect.LINEAGE, ("血缘", "依赖")),
    (Aspect.QUALITY, ("质量", "延迟", "完整性")),
    (Aspect.LOOKUP, ("怎么查", "查询", "在哪")),
)

# 仅接受字段样式（如 user_click_cnt_1d、feat.click_1d），避免把 feature、
# Hello、SQL 等普通英文词当成确定特征名。中文特征名由 query 向量/关键词召回。
_FEATURE_REF = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9]*"
    r"(?:[_.][A-Za-z0-9]+)+(?![A-Za-z0-9_])"
)
_FEATURE_REF_STOPWORDS = {
    "feature_name", "feature_names", "feature_ref", "feature_domain", "feature_domains",
    "source_type", "source_types", "source_id", "source_version", "doc_version",
    "resource_id", "resource_ids", "knowledge_base", "user_input", "user_id", "item_id",
}

# 用户口语名称：允许中文，禁止标点/空白/连接词，长度有界，避免注入完整句子。
_NAME_PHRASE_SAFE = re.compile(
    r"^[\u4e00-\u9fffA-Za-z0-9_][\u4e00-\u9fffA-Za-z0-9_.:-]{1,31}$"
)
_NAME_CONNECTORS = re.compile(r"和|跟|与|及|以及|另外|同时|、|,|，|或")
_GENERIC_NAME_WORDS = {
    "特征", "指标", "字段", "这个", "那个", "它", "其", "该", "这个特征",
    "该特征", "这个指标", "该指标", "该字段", "特征名", "名字",
}
# “X 叫什么”按既有构造集契约仍属目录名称查询（存在性分支）。
# “X 是哪个特征”是在问特征标识，属于 lookup，单独判定。
_NAME_LOOKUP_QUESTION = re.compile(r"叫什么|叫啥|名字是什么")
_WHICH_FEATURE_QUESTION = re.compile(
    r"是哪个特征|哪(?:一)?个特征|\b(?:which|what)\s+feature\b",
    re.IGNORECASE,
)
_NAME_PHRASE_PATTERNS = (
    r"^(?:请问|想问下|我想问|想确认)?\s*有没有\s*(?P<name>.+?)\s*(?:这个|该)?"
    r"(?:特征|指标|字段)?\s*(?:吗|么|呢)?[?？]?$",
    r"^(?:请问|想问下|我想问|想确认)?\s*是否有\s*(?P<name>.+?)\s*(?:这个|该)?"
    r"(?:特征|指标|字段)?\s*(?:吗|么|呢)?[?？]?$",
    r"^(?P<name>.+?)\s*(?:叫什么名字|叫什么|叫啥|是哪个特征|名字是什么)[?？]?$",
    r"^(?P<name>.+?)\s*(?:存在吗|存在么|有没有|有吗|在不在)[?？]?$",
    r"^(?P<name>.+?)\s*是否(?:已经)?存在[?？]?$",
)


def _extract_name_phrase(text: str) -> str | None:
    """从口语问句中提取自然语言特征名；无法安全提取时返回 None。"""
    for pattern in _NAME_PHRASE_PATTERNS:
        match = re.match(pattern, text)
        if not match:
            continue
        name = match.group("name").strip()
        name = re.sub(r"^(?:平台|特征平台|目录|平台中|目录中|平台里|目录里)\s*", "", name)
        name = re.sub(r"(?:这个|该|的)$", "", name).strip()
        if len(name) > 3:
            name = re.sub(r"(?:特征|指标|字段)$", "", name).strip()
        if not name or name in _GENERIC_NAME_WORDS:
            return None
        if any(word in name for word in ("刚才", "这个", "那个", "该", "它", "其")):
            return None
        if _NAME_CONNECTORS.search(name):
            return None
        if not _NAME_PHRASE_SAFE.fullmatch(name):
            return None
        if re.fullmatch(r"[A-Za-z0-9_]+", name) and not _FEATURE_REF.fullmatch(name):
            return None
        return name
    return None


def validate_compatibility(intent: IntentResult) -> str | None:
    """返回 None 表示合法，否则返回稳定错误码。"""
    allowed = _ALLOWED_ROUTES.get(intent.task_intent)
    if allowed is None:
        return "INTENT_UNKNOWN"
    if intent.feature_route not in allowed:
        return "INTENT_ROUTE_INCOMPATIBLE"
    if intent.task_intent == TaskIntent.BUSINESS_QUERY:
        return "BUSINESS_QUERY_DISABLED"
    return None


class RuleBasedIntentClassifier:
    """确定性规则分类器；只用于 MVP 路由参考，不作为业务事实。"""

    def classify(self, question: str) -> IntentResult:
        text = unicodedata.normalize("NFKC", question)
        text = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if _GREETING.match(text):
            return self._result(TaskIntent.SMALLTALK, confidence=0.9, signals=["greeting"])

        if any(word in text for word in _BUSINESS_WORDS):
            return self._result(
                TaskIntent.UNSUPPORTED, confidence=0.8, signals=["business_query_disabled"]
            )

        if self._has_explicit_mixed_existence(text):
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=self._aspects(text),
                feature_ref=None,
                confidence=0.65,
                signals=["existence_with_other_aspects"],
                needs_clarification=True,
                clarification_question=(
                    "一次请只查询一个特征或一个方面；"
                    "请拆分存在性与口径、来源等问题后分别提问。"
                ),
            )

        if _EXISTENCE_CHOICE.search(text):
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=[Aspect.EXISTENCE],
                feature_ref=None,
                confidence=0.9,
                signals=["existence_question", "multiple_names"],
                needs_clarification=True,
                clarification_question=(
                    "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。"
                ),
            )

        if _WHICH_FEATURE_QUESTION.search(text) and not self._has_existence_signal(text):
            # “X 是哪个特征”问的是特征标识（lookup），不是 X 是否存在。
            # 与“X 叫什么”保持区分：后者按既有构造集契约仍走存在性名称查询。
            lookup_ref = self._feature_ref(text) or _extract_name_phrase(text)
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=[Aspect.LOOKUP],
                feature_ref=lookup_ref,
                confidence=0.75,
                signals=["name_lookup"],
            )

        document_question = bool(_DOCUMENT_QUESTION.search(text)) and (
            bool(re.search(r"(?:有没有|是否有|有无|找到|查到|搜到|检索到|查询到)", text))
            or not bool(_CONCRETE_EXISTENCE_REF.search(text))
        )
        attribute_question = document_question or bool(
            _ATTRIBUTE_QUESTION.search(text)
            or _ENGLISH_ATTRIBUTE_QUESTION.search(text)
        )
        is_existence = not attribute_question and self._has_existence_signal(text)
        if is_existence:
            feature_refs = self._feature_refs(text)
            unique_ref = feature_refs[0] if len(feature_refs) == 1 else None
            # 先移除唯一字段引用，再检查剩余问句是否完全属于白名单。
            # 这样逗号后的第二个中文名、英文 and 连接等未知结构都会澄清，
            # 而不是依赖一份永远可能漏掉连接词的多名称正则。
            before_ref = ""
            after_ref = ""
            if unique_ref is not None:
                before_raw, after_raw = re.split(
                    re.escape(unique_ref), text, maxsplit=1
                )
                before_ref = self._normalize_existence_residue(before_raw)
                after_ref = self._normalize_existence_residue(after_raw)
            strict_single = bool(
                unique_ref
                and (
                    (
                        _EXISTENCE_BEFORE_REF.fullmatch(before_ref)
                        and _EXISTENCE_AFTER_REF.fullmatch(after_ref)
                    )
                    or (
                        _ENGLISH_EXISTENCE_RESIDUE.fullmatch(before_ref)
                        and _ENGLISH_EXISTENCE_RESIDUE.fullmatch(after_ref)
                    )
                    or (
                        self._existence_residue_tokens_allowed(before_raw)
                        and self._existence_residue_tokens_allowed(after_raw)
                    )
                )
            )
            multiple = len(feature_refs) > 1 or bool(unique_ref and not strict_single)
            feature_ref = unique_ref if strict_single else None
            name_phrase = None
            if feature_ref is None and not feature_refs:
                # 中文/口语名称也进入权威目录；多变体由目录返回后统一澄清。
                name_phrase = _extract_name_phrase(text)
                if name_phrase:
                    feature_ref = name_phrase
            normalized = (
                normalize_feature_ref(
                    feature_ref,
                    qualifier_prefixes=get_ai_settings().feature_qualifier_prefix_set,
                )
                if feature_ref
                else ""
            )
            clarification = None
            if multiple:
                clarification = "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。"
            elif not normalized:
                clarification = (
                    "请提供唯一、完整的字段名（如 user_click_cnt_1d）；"
                    "代词、中文泛称或多个名称不能用于判定是否存在。"
                )
            signals = ["existence_question"]
            if multiple:
                signals.append("multiple_names")
            elif name_phrase:
                signals.append("name_phrase")
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=[Aspect.EXISTENCE],
                feature_ref=feature_ref,
                confidence=0.9 if normalized and not name_phrase else 0.7,
                signals=signals,
                needs_clarification=clarification is not None,
                clarification_question=clarification,
            )

        if any(word in text for word in _REQUIREMENT_WORDS):
            return self._result(
                TaskIntent.FEATURE_REQUIREMENT,
                FeatureRoute.POTENTIAL_GAP,
                aspects=self._aspects(text),
                feature_ref=self._feature_ref(text),
                confidence=0.7,
                signals=["requirement"],
            )

        if any(word in text for word in _FEATURE_WORDS):
            aspects = self._aspects(text)
            if attribute_question:
                other_aspects = [
                    item for item in aspects if item is not Aspect.EXISTENCE
                ]
                explicit_mixed_aspects = bool(
                    re.search(r"以及|同时|另外|并且", text)
                )
                if (
                    explicit_mixed_aspects
                    and not document_question
                    and Aspect.EXISTENCE in aspects
                    and other_aspects
                ):
                    return self._result(
                        TaskIntent.FEATURE_CONSULTATION,
                        FeatureRoute.EXISTING,
                        aspects=aspects,
                        feature_ref=self._feature_ref(text),
                        confidence=0.65,
                        signals=["existence_with_other_aspects"],
                        needs_clarification=True,
                        clarification_question=(
                            "一次请只查询一个特征或一个方面；"
                            "请拆分存在性与口径、来源等问题后分别提问。"
                        ),
                    )
                aspects = other_aspects
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=aspects,
                feature_ref=self._feature_ref(text),
                confidence=0.75,
                signals=["feature_keyword"],
            )

        if any(word in text for word in _KNOWLEDGE_WORDS):
            return self._result(
                TaskIntent.KNOWLEDGE_QA, confidence=0.65, signals=["knowledge_keyword"]
            )

        return self._result(TaskIntent.KNOWLEDGE_QA, confidence=0.4, signals=["fallback"])

    @staticmethod
    def _result(
        task_intent: TaskIntent,
        feature_route: FeatureRoute | None = None,
        *,
        aspects: list[Aspect] | None = None,
        feature_ref: str | None = None,
        confidence: float,
        signals: list[str],
        needs_clarification: bool = False,
        clarification_question: str | None = None,
    ) -> IntentResult:
        normalized = (
            normalize_feature_ref(
                feature_ref,
                qualifier_prefixes=get_ai_settings().feature_qualifier_prefix_set,
            )
            if feature_ref
            else None
        )
        return IntentResult(
            task_intent=task_intent,
            feature_route=feature_route,
            aspects=aspects or [],
            feature_ref=feature_ref,
            normalized_feature_ref=normalized or None,
            confidence=confidence,
            provenance="rule",
            signals=signals,
            needs_clarification=needs_clarification,
            clarification_question=clarification_question,
        )

    @classmethod
    def _has_existence_signal(cls, text: str) -> bool:
        """识别明确存在问法；“有无 + 单位/文档”等由属性规则提前排除。"""
        return bool(
            any(word in text for word in _EXISTENCE_WORDS)
            or _HAS_FEATURE_OBJECT.search(text)
            or _CAN_FIND_CATALOG.search(text)
            or _CATALOG_LOCATION_QUESTION.search(text)
            or _CATALOG_CONTAINS_QUESTION.search(text)
            or _EXISTENCE_POSTFIX_ACTION.search(text)
            or _EXISTENCE_POSTFIX_YOU_WU.search(text)
            or _EXISTENCE_FRAME.search(text)
            or _EXISTENCE_CHOICE.search(text)
            or _ENGLISH_EXISTENCE.search(text)
            or _NAME_LOOKUP_QUESTION.search(text)
        )

    @classmethod
    def _has_explicit_mixed_existence(cls, text: str) -> bool:
        """显式连接的存在性与其他方面不得被文档/属性早退静默吞掉。

        连接词包括“以及/同时/另外/并且”、并列标点与选择连词“或/或者”。
        只在至少两个片段分别呈现存在性和其他方面时澄清，避免把
        “X 和 Y 的上游表”或单一“有没有 X 的文档”误判为复合问题。
        """
        and_mixed = re.search(
            r"(?:文档|说明|口径|单位|定义|含义|上游表|来源|示例|版本|负责人)"
            r"[^，,。；;？?]{0,80}?(?:和|及|与)"
            r"[^，,。；;？?]{0,80}?(?:是否存在|存在吗|存在么|有没有|有无|是否已)",
            text,
        )
        if and_mixed:
            return True
        if not re.search(r"以及|同时|另外|并且|或者|或|[，,。；;？?]", text):
            return False
        parts = [
            part
            for part in re.split(
                r"以及|同时|另外|并且|或者|或|[，,。；;？?]", text
            )
            if part.strip()
        ]
        if len(parts) < 2:
            return False
        existence_parts = 0
        other_aspect_parts = 0
        for part in parts:
            part = part.strip(" ，,。；;？?")
            if not part:
                continue
            document = bool(_DOCUMENT_NOUN.search(part)) and not bool(
                re.search(r"是否存在|存不存在|存在吗|有没有.*(?:特征|字段)", part)
            )
            attribute = (
                document
                or bool(_ATTRIBUTE_QUESTION.search(part))
                or bool(_ENGLISH_ATTRIBUTE_QUESTION.search(part))
            )
            if cls._has_existence_signal(part) and not attribute:
                existence_parts += 1
            if attribute or any(
                word in part
                for aspect, words in _ASPECT_WORDS
                if aspect is not Aspect.EXISTENCE
                for word in words
            ):
                other_aspect_parts += 1
        return existence_parts >= 1 and other_aspect_parts >= 1

    @staticmethod
    def _aspects(text: str) -> list[Aspect]:
        found: list[Aspect] = []
        for aspect, words in _ASPECT_WORDS:
            if any(word in text for word in words):
                found.append(aspect)
        return found

    @staticmethod
    def _existence_residue_tokens_allowed(text: str) -> bool:
        """引用外文本必须能被封闭疑问词元完整消费。

        中文未知片段通常意味着第二个名称或额外限定，不能静默忽略；英文按
        单词校验，``and``、额外字段样式名称等均不在白名单中。
        """
        residue = re.sub(
            r"[？?！!。．.，,、：:；;“”\"'‘’（）()\[\]【】\s]", "", text
        ).strip()
        if not residue:
            return True
        if re.search(r"[A-Za-z]", residue):
            words = re.findall(r"[a-z]+", text.lower())
            return bool(words) and all(word in _ENGLISH_RESIDUE_WORDS for word in words)
        position = 0
        while position < len(residue):
            match = _EXISTENCE_RESIDUE_TOKEN_RE.match(residue, position)
            if match is None:
                return False
            position = match.end()
        return True

    @staticmethod
    def _normalize_existence_residue(text: str) -> str:
        """规范化引用外的标点/空白；英文统一小写并去掉空格。"""
        residue = re.sub(r"[？?！!。．.，,、：:；;“”\"'‘’（）()\[\]【】]", "", text)
        residue = re.sub(r"\s+", "", residue).strip().lower()
        if re.search(r"[A-Za-z]", residue):
            # 英文疑问词允许空格，统一去空格后匹配紧凑白名单。
            residue = residue.replace(" ", "")
        return residue

    @staticmethod
    def _feature_refs(text: str) -> list[str]:
        refs: list[str] = []
        for match in _FEATURE_REF.finditer(text):
            candidate = match.group(0).strip(".")
            if candidate.lower() in _FEATURE_REF_STOPWORDS:
                continue
            if candidate not in refs:
                refs.append(candidate)
        return refs

    @classmethod
    def _feature_ref(cls, text: str) -> str | None:
        refs = cls._feature_refs(text)
        return refs[0] if refs else None
