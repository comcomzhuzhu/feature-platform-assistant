"""AnswerClaim × Evidence 兼容矩阵校验与确定性答案渲染。

本模块只做纯数据校验与确定性渲染，无 IO、无 ORM、无 Driver 依赖；
AI-Service 执行侧与 Session 结算侧共同依赖它，避免两套规则漂移。

模型只输出结构化 claims 与 evidence id；服务端：
- 校验证据类型、权限与版本字段；
- 拒绝零引用事实回答、伪造 evidence id 与不兼容矩阵；
- 用确定性 renderer 生成用户可见文案和 citation 标记。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from collections.abc import Sequence
from urllib.parse import unquote
from dataclasses import dataclass, field

from ai_service.feature_identity import normalize_feature_ref
from ai_service.contracts.agent import (
    FACTUAL_REPLY_TYPES,
    AgentOutcome,
    Aspect,
    AnswerClaim,
    ClaimKind,
    Evidence,
    EvidenceKind,
    ReplyType,
)

# 除 existence / user_requirement 外，事实类 claim 允许的证据类型。
_FACT_EVIDENCE_KINDS = {
    EvidenceKind.RAG_CHUNK,
    EvidenceKind.CATALOG_RECORD,
    EvidenceKind.CATALOG_COVERAGE,
    EvidenceKind.HTTP_RECORD,
}

DEGRADED_TEXT = (
    "当前资料未能核实这个问题。请补充特征名、所属业务域或相关文档链接，"
    "我再帮你查证；也可以转人工进一步确认。"
)
CATALOG_UNAVAILABLE_TEXT = (
    "权威特征目录暂不可用，无法核验该特征是否存在；"
    "请稍后重试，或联系值班同学确认。"
)
DISCOVERY_CLOSING = (
    "以上为可能相关的特征，不代表权威目录存在性结论；"
    "如需确认请提供完整字段名或转人工。"
)
DECLINE_TEXT = "抱歉，这个问题超出当前能力范围，暂时无法处理。"
HANDOFF_TEXT = "这个问题需要人工进一步确认，建议转人工跟进。我会把上下文一并带上。"

# 只允许服务端预定义的固定收尾文案；模型生成的 closing 一律忽略。
_SERVER_CLOSINGS = frozenset(
    {
        "你好！我是特征平台助手，可以回答特征口径、接入用法与平台文档相关问题。",
        DISCOVERY_CLOSING,
    }
)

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
# 能力句必须整体以“可查询的对象信息”收尾；若后面还有“并确认 X 不存在”等
# 独立结论，fullmatch 会失败，不能因句首出现“可以查询”而豁免整句。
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


def _normalize_existence_text(text: str, *, keep_urls: bool = False) -> str:
    """归一化实际可见文本，防止空白/零宽字符拆开中英文谓词。"""
    decoded = unquote(text)
    visible = decoded if keep_urls else _sanitize_text(decoded)
    normalized = unicodedata.normalize("NFKC", visible)
    # 所有 Unicode 格式字符（Cf，含零宽、BOM、软连字符与数学不可见运算符）
    # 在终端不可见，都不能用于拆开“不存在/未找到”。
    normalized = "".join(
        char for char in normalized if unicodedata.category(char) != "Cf"
    )
    normalized = re.sub(r"\s+", " ", normalized).strip().lower()
    # 英文否定缩约与展开形式同义，不能通过撇号绕过“is not in/listed”。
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
    # 只合并中文词语之间的空白；英文必须保留单词边界。
    normalized = re.sub(
        r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", normalized
    )
    if keep_urls:
        # URL 路径常用 -/_ 分词；检查时按空白处理，避免 not-found 绕过。
        normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", normalized)
    return normalized


def _has_unverified_existence_assertion(text: str, *, keep_urls: bool = False) -> bool:
    """非确定性 claim 不得陈述存在结论；只放行严格条件/通用方法短语。"""
    # 必须检查渲染后实际可见文本，否则“未 [S1] 找到”可绕过跨标记的谓词。
    visible_text = text if keep_urls else _sanitize_text(text)
    normalized_text = _normalize_existence_text(visible_text, keep_urls=keep_urls)
    for raw_clause in re.split(r"[，,。！？!?；;：:\n]", normalized_text):
        # 条件从句后的“则/并且/但是”等内容是独立主句，不能随条件一起豁免。
        clauses = re.split(
            r"(?:则|那么|并且|而且|但是|但|然而|于是|因此|所以)", raw_clause
        )
        for raw_part in clauses:
            if _clause_has_unverified_existence(raw_part.strip()):
                return True
    return False


def _clause_has_unverified_existence(clause: str) -> bool:
    """检查单个主句；纯条件、方法和类属能力描述可放行。"""
    if not clause:
        return False
    if _BARE_EXISTENCE_END.search(clause) and _CONCRETE_FIELD_REF.search(clause):
        return True
    if _CONCLUSION_WITH_EXISTENCE.search(clause) and not re.search(
        r"(?:不能|无法|不可|不得|不应)\s*(?:据此|由此|直接)?\s*"
        r"(?:确认|回答|声称|输出|断言|认定|说明|说)",
        clause,
    ):
        # “确认/回答 + 存在结论”是在指示或陈述结论，不是单纯描述能力/过程。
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
        # “检索后”只允许作为从句前缀；若其后还有独立主句，必须单独检查。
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
        # 中文泛称后的句末“有/无”缺少明确查询对象，不能据此判定具体特征。
        return False
    if re.search(
        r"(?:不存在|未发现|没有|无)(?:重复|超时|延迟|异常|错误|风险|问题|情况|冲突)",
        clause,
    ):
        # “不存在重复调用的问题”描述工程状态，不是在判断某特征是否存在。
        return False
    if clause.startswith(("如果", "若", "假设", "假如")) and re.fullmatch(
        r"(?:如果|若|假设|假如).{0,80}?" + _CONDITIONAL_PRESENCE,
        clause,
    ) and not re.search(r"(?:请|应|必须|不得|不要|回答|说|声称|输出)", clause):
        # 只放行“如果字段不存在”这类无独立主句的纯假设条件。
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
        # 证据标题/摘要可能在说明“不能据此推断不存在”，不是在下结论。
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


EXISTENCE_TEMPLATE_VERSION = "catalog-existence-v1"
_CATALOG_STATUS_VALUES = frozenset({"ACTIVE", "DEPRECATED", "OFFLINE", "UNKNOWN"})
_SAFE_TEMPLATE_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SAFE_QUERY_NAME = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_.:]{0,255}"
    r"|[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9_.:-]{0,31})$"
)
_ASCII_QUERY_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:]{0,255}$")


def coverage_source_id(query_name: str) -> str:
    """否定证据的稳定 ASCII source_id；中文查询用摘要，保持可审计且不注入。"""
    if _ASCII_QUERY_NAME.fullmatch(query_name):
        return f"catalog-coverage:{query_name}"
    digest = hashlib.sha1(query_name.encode("utf-8")).hexdigest()[:16]
    return f"catalog-coverage:{digest}"
_SAFE_SOURCE_ID = re.compile(r"^[A-Za-z0-9_.:/-]{1,255}$")


def render_existence_template(payload: dict[str, object]) -> str:
    """按目录参数精确渲染存在性文案；非法参数由 claim 校验拒绝。"""
    if payload.get("template_version") != EXISTENCE_TEMPLATE_VERSION:
        raise ClaimVerificationError(
            "INVALID_EXISTENCE_TEMPLATE", "存在性回答缺少受支持的固定模板版本"
        )
    query_name = payload.get("query_name")
    snapshot_version = payload.get("snapshot_version")
    negative = payload.get("negative")
    if (
        not isinstance(query_name, str)
        or not _SAFE_QUERY_NAME.fullmatch(query_name)
        or not isinstance(snapshot_version, str)
        or not _SAFE_TEMPLATE_TOKEN.fullmatch(snapshot_version)
        or not isinstance(negative, bool)
    ):
        raise ClaimVerificationError(
            "INVALID_EXISTENCE_TEMPLATE", "存在性模板的查询名、快照或否定标记非法"
        )
    if negative:
        return (
            f"在权威特征目录快照 {snapshot_version} 的完整查询范围内，"
            f"未查询到 {query_name} 的登记记录，因此本次结论为不存在。"
            "该结论只覆盖上述目录范围；如认为应已接入，请联系值班同学核对，"
            "不要仅依据 RAG 或历史文档判断。"
        )
    status = payload.get("status") or "UNKNOWN"
    # display_name 只参与 resolved 行绑定审计，不进入用户可见固定文案，
    # 避免目录自由文本通过括号、标点或额外句子改变结论。
    if status not in _CATALOG_STATUS_VALUES:
        raise ClaimVerificationError("INVALID_EXISTENCE_TEMPLATE", "目录状态非法")
    return (
        f"存在。权威特征目录快照 {snapshot_version} 中已登记 {query_name}，"
        f"状态为 {status}。如需口径、单位或接入方式，可继续提问；"
        "如与预期不符，请联系值班同学核对。"
    )


def build_existence_template(
    *,
    query_name: str,
    snapshot_version: str,
    negative: bool,
    status: str = "UNKNOWN",
    display_name: str = "",
) -> tuple[str, dict[str, object]]:
    """生成固定文案与可审计模板参数；不接受模型自由文本。"""
    payload: dict[str, object] = {
        "template_version": EXISTENCE_TEMPLATE_VERSION,
        "query_name": query_name,
        "snapshot_version": snapshot_version,
        "negative": negative,
        "status": status[:64],
        "display_name": display_name[:255],
    }
    return render_existence_template(payload), payload


def _sanitize_text(text: str) -> str:
    """移除模型自带引用标记与 URL；引用标记只能由 renderer 生成。"""
    return _CITATION_MARKER.sub("", _URL_PATTERN.sub("", text)).strip()


def _server_closing(value: str | None) -> str | None:
    if value and value in _SERVER_CLOSINGS:
        return value
    return None


class ClaimVerificationError(ValueError):
    """证据/claim 校验失败；稳定错误码用于诊断与降级。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        claim_id: str | None = None,
        evidence_ids: Sequence[str] | None = None,
    ) -> None:
        # 异常消息会进入 ExecutionFailure(last_error) 和日志，不能携带超长伪造 ID。
        super().__init__(message[:500])
        self.code = code
        self.claim_id = claim_id
        self.evidence_ids = tuple(evidence_ids or ())


@dataclass(frozen=True)
class RenderedAnswer:
    text: str
    cited_evidence: tuple[Evidence, ...] = ()
    claim_evidence: dict[str, tuple[str, ...]] = field(default_factory=dict)


_EXISTENCE_CLARIFICATIONS = frozenset(
    {
        "请提供唯一、完整的字段名（如 user_click_cnt_1d）；"
        "代词、中文泛称或多个名称不能用于判定是否存在。",
        "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。",
        "目录中匹配到多个特征，请补充完整特征名或所属业务域。",
        "一次请只查询一个特征或一个方面；请拆分存在性与口径、来源等问题后分别提问。",
    }
)

_SERVICE_CLARIFICATIONS = frozenset(
    {
        "请提供具体特征名。",
        "请补充更具体的信息。",
        "你指的是以下哪个特征？",
    }
)
_CLARIFICATION_TEXTS = _EXISTENCE_CLARIFICATIONS | _SERVICE_CLARIFICATIONS

CATALOG_NOT_FOUND_TEXT = "特征平台未查询到相似特征。"


def _clarification_question(outcome: AgentOutcome) -> object:
    """读取澄清问题；空诊断值沿用 intent，异常类型由校验器拒绝。"""
    return (
        outcome.diagnostics.get("clarification_question")
        or outcome.intent.clarification_question
    )


def render_not_found_reminder(similar: object) -> str:
    """根据有界目录相似候选渲染固定提醒，不接受调用方自由 message。"""
    if similar is None:
        similar = []
    if not isinstance(similar, list) or len(similar) > 5:
        raise ClaimVerificationError(
            "CATALOG_NOT_FOUND_REMINDER_INVALID",
            "相似候选必须是最多 5 条的列表",
        )
    lines = [CATALOG_NOT_FOUND_TEXT]
    if not similar:
        return lines[0]
    lines.append("以下为名称相近的已有特征，请确认是否为你需要的：")
    for item in similar:
        if not isinstance(item, dict):
            raise ClaimVerificationError(
                "CATALOG_NOT_FOUND_REMINDER_INVALID", "相似候选必须是对象"
            )
        name = item.get("feature_name") or item.get("feature_id") or ""
        display = item.get("display_name") or ""
        status = item.get("status") or "UNKNOWN"
        if not all(isinstance(value, str) for value in (name, display, status)):
            raise ClaimVerificationError(
                "CATALOG_NOT_FOUND_REMINDER_INVALID", "相似候选字段必须是字符串"
            )
        if (
            not name
            or len(name) > 255
            or len(display) > 255
            or len(status) > 64
            or any(ord(char) < 32 for char in name + display + status)
            or any(
                _sanitize_text(value) != value
                for value in (name, display, status)
            )
            or status not in _CATALOG_STATUS_VALUES
            or any(
                re.search(r"[，,。！？!?；;：:\n\r]", value)
                for value in (name, display)
            )
        ):
            raise ClaimVerificationError(
                "CATALOG_NOT_FOUND_REMINDER_INVALID", "相似候选包含非法或超长文本"
            )
        if any(
            _has_unverified_existence_assertion(value)
            for value in (name, display, status)
        ):
            raise ClaimVerificationError(
                "CATALOG_NOT_FOUND_REMINDER_INVALID",
                "相似候选名称或状态不得夹带特征存在结论",
            )
        suffix = f"（{display}）" if display else ""
        lines.append(f"- {name}{suffix} 状态：{status}")
    return "\n".join(lines)


def _verify_existence_non_factual_message(outcome: AgentOutcome) -> None:
    """存在性意图的澄清/降级不能被自定义 message 改写成未经证实的结论。"""
    if outcome.outcome_type is ReplyType.CLARIFY:
        question = _clarification_question(outcome)
        if not isinstance(question, str) or question not in _EXISTENCE_CLARIFICATIONS:
            raise ClaimVerificationError(
                "EXISTENCE_CLARIFICATION_NOT_FIXED",
                "存在性澄清只能使用服务端固定问题",
            )
        return
    if (
        outcome.outcome_type is ReplyType.DEGRADED
        and outcome.diagnostics.get("reason_code") == "CATALOG_NOT_FOUND"
    ):
        raise ClaimVerificationError(
            "EXISTENCE_DEGRADED_CUSTOM_NOT_FOUND_FORBIDDEN",
            "存在性意图不得复用 CATALOG_NOT_FOUND 提醒",
        )


def _verify_clarification_candidates(outcome: AgentOutcome) -> None:
    """候选卡片字段也会展示给用户，不能夹带自由存在结论或异常类型。"""
    if outcome.outcome_type is not ReplyType.CLARIFY:
        return
    candidates = outcome.diagnostics.get("candidates", [])
    if candidates is None:
        candidates = []
    if not isinstance(candidates, list) or len(candidates) > 5:
        raise ClaimVerificationError(
            "CLARIFICATION_CANDIDATES_INVALID", "澄清候选必须是最多 5 条的列表"
        )
    for item in candidates:
        if not isinstance(item, dict):
            raise ClaimVerificationError(
                "CLARIFICATION_CANDIDATES_INVALID", "澄清候选必须是对象"
            )
        for field_name, limit in (
            ("feature_key", 512),
            ("feature_id", 255),
            ("feature_name", 255),
            ("display_name", 255),
            ("domain", 128),
            ("owner", 255),
            ("resource_id", 255),
        ):
            value = item.get(field_name)
            if value is None:
                continue
            if not isinstance(value, str) or len(value) > limit:
                raise ClaimVerificationError(
                    "CLARIFICATION_CANDIDATES_INVALID",
                    f"澄清候选字段 {field_name} 必须是有界字符串",
                )
            if _has_unverified_existence_assertion(value):
                raise ClaimVerificationError(
                    "CLARIFICATION_CANDIDATE_CONTAINS_EXISTENCE",
                    "候选名称、域或负责人字段不得夹带存在结论",
                )
        status = item.get("status", "UNKNOWN")
        if not isinstance(status, str):
            raise ClaimVerificationError(
                "CLARIFICATION_CANDIDATES_INVALID", "候选状态必须是字符串"
            )
        if status not in {"ACTIVE", "DEPRECATED", "UNKNOWN"}:
            raise ClaimVerificationError(
                "CLARIFICATION_CANDIDATES_INVALID", "候选状态不受支持"
            )


def _verify_catalog_not_found_message(outcome: AgentOutcome) -> None:
    """普通目录未命中提醒也必须逐字来自固定候选模板。"""
    if (
        outcome.outcome_type is not ReplyType.DEGRADED
        or outcome.diagnostics.get("reason_code") != "CATALOG_NOT_FOUND"
    ):
        return
    expected = render_not_found_reminder(outcome.diagnostics.get("similar"))
    if outcome.diagnostics.get("message") != expected:
        raise ClaimVerificationError(
            "CATALOG_NOT_FOUND_REMINDER_NOT_FIXED",
            "目录未命中提醒必须与服务端固定模板一致",
        )


def verify_outcome(outcome: AgentOutcome) -> None:
    """按契约校验 AgentOutcome；失败抛 ClaimVerificationError。"""
    if outcome.outcome_type in (ReplyType.FEATURE_GAP, ReplyType.FEATURE_CHANGE):
        raise ClaimVerificationError(
            "MVP_REPLY_TYPE_DISABLED", "MVP 不输出 FEATURE_GAP / FEATURE_CHANGE"
        )
    if outcome.outcome_type not in FACTUAL_REPLY_TYPES:
        if outcome.draft is not None or outcome.evidence:
            raise ClaimVerificationError(
                "NON_FACTUAL_OUTCOME_HAS_DRAFT_OR_EVIDENCE",
                "CLARIFY/DEGRADED/DECLINE/HANDOFF 不得携带隐藏 draft 或 evidence",
            )
        if Aspect.EXISTENCE in outcome.intent.aspects:
            _verify_existence_non_factual_message(outcome)
        if outcome.outcome_type is ReplyType.CLARIFY:
            question = _clarification_question(outcome)
            if not isinstance(question, str) or not question.strip():
                raise ClaimVerificationError(
                    "CLARIFY_WITHOUT_QUESTION", "CLARIFY 必须提供一个最关键问题"
                )
            if question not in _CLARIFICATION_TEXTS:
                raise ClaimVerificationError(
                    "CLARIFICATION_NOT_FIXED",
                    "CLARIFY 只能使用服务端预定义问题，不能输出自由存在结论",
                )
            _verify_clarification_candidates(outcome)
        _verify_catalog_not_found_message(outcome)
        return
    if outcome.draft is None:
        raise ClaimVerificationError("MISSING_DRAFT", "事实型结果必须提供 AnswerDraft")

    evidence_by_id: dict[str, Evidence] = {}
    for evidence in outcome.evidence:
        if evidence.evidence_id in evidence_by_id:
            raise ClaimVerificationError(
                "DUPLICATE_EVIDENCE_ID", f"evidence_id 重复：{evidence.evidence_id}"
            )
        evidence_by_id[evidence.evidence_id] = evidence

    existence_claims = [
        claim for claim in outcome.draft.claims if claim.kind is ClaimKind.EXISTENCE
    ]
    existence_intent = Aspect.EXISTENCE in outcome.intent.aspects
    if existence_claims or existence_intent:
        if (
            len(outcome.draft.claims) != 1
            or len(existence_claims) != 1
            or len(outcome.evidence) != 1
        ):
            raise ClaimVerificationError(
                "EXISTENCE_OUTCOME_NOT_EXCLUSIVE",
                "存在性意图只能包含一个 EXISTENCE claim 和一条目录证据，"
                "不得改成 DEFINITION、追加 RAG、未引用证据或其他 claim",
            )

    claim_ids: set[str] = set()
    for claim in outcome.draft.claims:
        if claim.claim_id in claim_ids:
            raise ClaimVerificationError(
                "DUPLICATE_CLAIM_ID", f"claim_id 重复：{claim.claim_id}"
            )
        claim_ids.add(claim.claim_id)
        _verify_claim(claim, evidence_by_id, outcome)


def _verify_claim(
    claim: AnswerClaim,
    evidence_by_id: dict[str, Evidence],
    outcome: AgentOutcome,
) -> None:
    try:
        _verify_claim_details(claim, evidence_by_id, outcome)
    except ClaimVerificationError as exc:
        if exc.claim_id is None:
            exc.claim_id = claim.claim_id
        if not exc.evidence_ids:
            exc.evidence_ids = tuple(claim.evidence_ids)
        raise


def _verify_claim_details(
    claim: AnswerClaim,
    evidence_by_id: dict[str, Evidence],
    outcome: AgentOutcome,
) -> None:
    resolved: list[Evidence] = []
    for evidence_id in claim.evidence_ids:
        evidence = evidence_by_id.get(evidence_id)
        if evidence is None:
            raise ClaimVerificationError(
                "EVIDENCE_NOT_FOUND", f"claim {claim.claim_id} 引用了不存在的证据 {evidence_id}"
            )
        resolved.append(evidence)

    if claim.kind is not ClaimKind.EXISTENCE and _has_unverified_existence_assertion(
        claim.text
    ):
        raise ClaimVerificationError(
            "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE",
            "只有确定性 EXISTENCE claim 可以陈述特征是否存在，普通定义/RAG/用户需求不得推断",
        )

    user_requirement = claim.kind is ClaimKind.USER_REQUIREMENT
    if user_requirement and any(
        item.kind is not EvidenceKind.USER_INPUT for item in resolved
    ):
        raise ClaimVerificationError(
            "USER_REQUIREMENT_REQUIRES_USER_INPUT",
            "USER_REQUIREMENT 只能绑定 USER_INPUT",
        )

    if claim.kind is ClaimKind.EXISTENCE:
        catalog_evidence = {
            item.kind
            for item in resolved
            if item.kind
            in (EvidenceKind.CATALOG_RECORD, EvidenceKind.CATALOG_COVERAGE)
        }
        if not catalog_evidence:
            raise ClaimVerificationError(
                "EXISTENCE_REQUIRES_CATALOG_RECORD",
                "存在性 claim 只能由权威目录记录或完整覆盖快照支撑，不能使用 RAG 推断",
            )
        if len(resolved) != 1 or resolved[0].kind not in (
            EvidenceKind.CATALOG_RECORD,
            EvidenceKind.CATALOG_COVERAGE,
        ):
            raise ClaimVerificationError(
                "EXISTENCE_EVIDENCE_NOT_EXCLUSIVE",
                "存在性 claim 只能绑定一条目录记录或一份完整覆盖快照",
            )
        if resolved[0].trust != "authoritative":
            raise ClaimVerificationError(
                "CATALOG_EVIDENCE_NOT_AUTHORITATIVE",
                "目录记录/覆盖快照必须是 authoritative 证据",
            )
        if resolved[0].source_type != "PLATFORM_API":
            raise ClaimVerificationError(
                "CATALOG_EVIDENCE_INVALID_SOURCE",
                "目录记录/覆盖快照的 source_type 必须是 PLATFORM_API",
            )
        is_coverage = resolved[0].kind is EvidenceKind.CATALOG_COVERAGE
        template = outcome.diagnostics.get("existence_template")
        if not isinstance(template, dict):
            raise ClaimVerificationError(
                "EXISTENCE_TEMPLATE_REQUIRED",
                "存在性 claim 必须携带确定性模板参数",
            )
        if template.get("negative") is not is_coverage:
            raise ClaimVerificationError(
                "EXISTENCE_TEMPLATE_POLARITY_MISMATCH",
                "存在性模板的肯定/否定标记与证据类型不一致",
            )
        coverage = outcome.diagnostics.get("coverage")
        scope = coverage.get("queried_scope") if isinstance(coverage, dict) else None
        snapshot = scope.get("snapshot_version") if isinstance(scope, dict) else None
        missing_partitions = (
            coverage.get("missing_partitions") if isinstance(coverage, dict) else None
        )
        if (
            not isinstance(coverage, dict)
            or coverage.get("complete") is not True
            or not isinstance(missing_partitions, list)
            or any(not isinstance(item, str) or not item for item in missing_partitions)
            or missing_partitions
        ):
            raise ClaimVerificationError(
                "EXISTENCE_COVERAGE_INCOMPLETE",
                "存在性 claim 必须携带完整且无缺失分区的目录 coverage",
            )
        if not isinstance(snapshot, str) or not snapshot.strip():
            raise ClaimVerificationError(
                "EXISTENCE_SNAPSHOT_MISSING", "目录 coverage 缺少 snapshot_version"
            )
        if template.get("snapshot_version") != snapshot:
            raise ClaimVerificationError(
                "EXISTENCE_SNAPSHOT_MISMATCH",
                "存在性模板快照必须与目录 coverage 一致",
            )
        if is_coverage and resolved[0].source_version != snapshot:
            raise ClaimVerificationError(
                "EXISTENCE_SNAPSHOT_MISMATCH",
                "覆盖证据的 source_version 必须与目录快照一致",
            )
        if Aspect.EXISTENCE not in outcome.intent.aspects:
            raise ClaimVerificationError(
                "EXISTENCE_INTENT_REQUIRED", "EXISTENCE claim 必须对应存在性意图"
            )
        query_name = template.get("query_name")
        if not isinstance(query_name, str) or not query_name.strip():
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_NOT_BOUND", "存在性模板缺少查询对象"
            )
        normalized_query = normalize_feature_ref(query_name)
        intent_ref = outcome.intent.normalized_feature_ref or outcome.intent.feature_ref
        if not intent_ref or normalize_feature_ref(intent_ref) != normalized_query:
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_NOT_BOUND",
                "存在性模板查询对象必须与 intent 的唯一 feature_ref 一致",
            )
        refs = scope.get("refs") if isinstance(scope, dict) else None
        if (
            not isinstance(refs, list)
            or len(refs) != 1
            or not isinstance(refs[0], str)
            or normalize_feature_ref(refs[0]) != normalized_query
        ):
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_NOT_IN_CATALOG_COVERAGE",
                "目录 coverage.queried_scope.refs 必须绑定同一查询对象",
            )
        query_audit = outcome.diagnostics.get("catalog_query")
        if not isinstance(query_audit, dict):
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                "缺少实际目录查询对象与 scope 审计信息",
            )
        audit_ref = query_audit.get("feature_ref")
        if not isinstance(audit_ref, str) or normalize_feature_ref(audit_ref) != normalized_query:
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                "目录查询审计的 feature_ref 与模板不一致",
            )
        if not {"feature_ref", "resource_id", "as_of"} <= query_audit.keys():
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                "目录查询审计必须包含 feature_ref/resource_id/as_of",
            )
        requested_resource = query_audit.get("resource_id")
        if requested_resource is not None and (
            not isinstance(requested_resource, str)
            or not requested_resource
            or len(requested_resource) > 255
        ):
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                "目录查询审计的 resource_id 非法",
            )
        requested_as_of = query_audit.get("as_of")
        if requested_as_of is not None:
            if not isinstance(requested_as_of, str) or len(requested_as_of) > 64:
                raise ClaimVerificationError(
                    "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                    "目录查询审计的 as_of 必须是有界 ISO 时间字符串或 null",
                )
            try:
                parsed_as_of = datetime.fromisoformat(
                    requested_as_of.replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise ClaimVerificationError(
                    "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                    "目录查询审计的 as_of 不是合法 ISO 时间",
                ) from exc
            if parsed_as_of.tzinfo is not None:
                parsed_as_of = parsed_as_of.astimezone(timezone.utc).replace(tzinfo=None)
            requested_as_of = parsed_as_of
        coverage_resource = scope.get("resource_id")
        if coverage_resource is not None and (
            not isinstance(coverage_resource, str)
            or not coverage_resource
            or len(coverage_resource) > 255
        ):
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_NOT_BOUND",
                "coverage 返回的 resource_id 非法",
            )
        # coverage 未回传 resource_id 时不比较：真实适配器恒写入该键，缺失仅见于内部手工诊断，
        # 且已被完整 coverage、快照、refs、唯一 resolved、source_id、version 与逐字模板共同约束。
        if "resource_id" in scope and requested_resource != coverage_resource:
            raise ClaimVerificationError(
                "EXISTENCE_QUERY_SCOPE_MISMATCH",
                "coverage 回传的 resource_id 必须与实际查询 scope 完全一致",
            )
        catalog = outcome.diagnostics.get("catalog")
        resolved_rows = catalog.get("resolved") if isinstance(catalog, dict) else None
        if not isinstance(resolved_rows, list):
            raise ClaimVerificationError(
                "EXISTENCE_CATALOG_SUMMARY_MISSING", "缺少目录 resolved 审计摘要"
            )
        if not is_coverage:
            if len(resolved_rows) != 1 or not isinstance(resolved_rows[0], dict):
                raise ClaimVerificationError(
                    "EXISTENCE_RECORD_NOT_BOUND",
                    "肯定存在性必须绑定唯一目录 resolved 记录",
                )
            row = resolved_rows[0]
            feature_id = row.get("feature_id")
            if (
                not isinstance(feature_id, str)
                or not feature_id
                or len(feature_id) > 255
                or resolved[0].source_id != feature_id
            ):
                raise ClaimVerificationError(
                    "EXISTENCE_RECORD_NOT_BOUND",
                    "目录证据 source_id 必须与唯一 resolved 记录 feature_id 一致",
                )
            aliases = row.get("aliases", [])
            feature_name = row.get("feature_name")
            display_name = row.get("display_name", "")
            status = row.get("status", "UNKNOWN")
            record_version = row.get("version")
            if record_version == "":
                # 空串与 None 同义：记录未提供版本时由 coverage 快照绑定。
                record_version = None
            if record_version is not None and (
                not isinstance(record_version, str)
                or not _SAFE_TEMPLATE_TOKEN.fullmatch(record_version)
            ):
                raise ClaimVerificationError(
                    "EXISTENCE_CATALOG_SUMMARY_INVALID",
                    "目录 resolved.version 必须是有界安全字符串",
                )
            if (
                not isinstance(aliases, list)
                or len(aliases) > 100
                or any(
                    not isinstance(name, str) or len(name) > 255
                    for name in aliases
                )
                or not isinstance(feature_name, str)
                or not feature_name
                or len(feature_name) > 255
                or not isinstance(display_name, str)
                or len(display_name) > 255
                or not isinstance(status, str)
                or not status
                or len(status) > 64
            ):
                raise ClaimVerificationError(
                    "EXISTENCE_CATALOG_SUMMARY_INVALID",
                    "目录 resolved 记录的名称、别名或状态结构非法",
                )
            names = [feature_name, display_name, *aliases]
            if not any(
                normalize_feature_ref(name) == normalized_query
                for name in names
            ):
                raise ClaimVerificationError(
                    "EXISTENCE_RECORD_NOT_BOUND",
                    "模板查询对象与目录记录名称/别名不一致",
                )
            if status not in _CATALOG_STATUS_VALUES:
                raise ClaimVerificationError(
                    "EXISTENCE_CATALOG_SUMMARY_INVALID", "目录状态值不受支持"
                )
            if status != template.get("status", "UNKNOWN"):
                raise ClaimVerificationError(
                    "EXISTENCE_TEMPLATE_STATUS_MISMATCH",
                    "模板状态必须与唯一 resolved 记录一致",
                )
            if display_name != template.get("display_name", ""):
                raise ClaimVerificationError(
                    "EXISTENCE_TEMPLATE_DISPLAY_NAME_MISMATCH",
                    "模板展示名必须与唯一 resolved 记录一致",
                )
            expected_version = record_version or snapshot
            if resolved[0].source_version != expected_version:
                raise ClaimVerificationError(
                    "EXISTENCE_RECORD_VERSION_MISMATCH",
                    "目录证据版本必须与 resolved.version 一致；记录无版本时必须等于 coverage 快照",
                )
        elif (
            resolved_rows
            or catalog.get("not_found") is not True
            or resolved[0].source_id != coverage_source_id(query_name)
        ):
            raise ClaimVerificationError(
                "EXISTENCE_COVERAGE_NOT_NEGATIVE",
                "否定存在性必须对应 resolved=[]、not_found=true 且属于同一查询的覆盖证据",
            )
        expected_text = render_existence_template(template)
        if claim.text != expected_text:
            raise ClaimVerificationError(
                "EXISTENCE_TEMPLATE_TEXT_MISMATCH",
                "存在性 claim 必须逐字使用服务端固定模板",
            )

    if claim.kind is ClaimKind.VERSION:
        _verify_version_claim(claim.text, resolved)

    for evidence in resolved:
        if evidence.kind in (
            EvidenceKind.CATALOG_RECORD,
            EvidenceKind.CATALOG_COVERAGE,
        ):
            if evidence.trust != "authoritative":
                raise ClaimVerificationError(
                    "CATALOG_EVIDENCE_NOT_AUTHORITATIVE",
                    "目录记录/覆盖快照必须是 authoritative 证据",
                )
            if evidence.source_type != "PLATFORM_API":
                raise ClaimVerificationError(
                    "CATALOG_EVIDENCE_INVALID_SOURCE",
                    "目录记录/覆盖快照的 source_type 必须是 PLATFORM_API",
                )
        if (
            evidence.kind is EvidenceKind.CATALOG_COVERAGE
            and claim.kind is not ClaimKind.EXISTENCE
        ):
            raise ClaimVerificationError(
                "CATALOG_COVERAGE_ONLY_FOR_EXISTENCE",
                "目录覆盖快照只能支撑否定存在性 claim",
            )
        if evidence.kind is EvidenceKind.USER_INPUT and not user_requirement:
            raise ClaimVerificationError(
                "USER_INPUT_CANNOT_PROVE_FACT",
                "USER_INPUT 不能作为外部事实证据",
            )
        # 目录记录的业务版本可能为空；适配器用 coverage.snapshot_version 补齐。
        if not evidence.source_version and not (
            user_requirement and evidence.kind is EvidenceKind.USER_INPUT
        ):
            raise ClaimVerificationError(
                "EVIDENCE_VERSION_MISSING",
                "正式引用必须提供稳定 source_version，禁止用 UNVERSIONED 填充",
            )
        is_user_input = user_requirement and evidence.kind is EvidenceKind.USER_INPUT
        visible_metadata = (
            "" if is_user_input else evidence.title,
            evidence.source_version or "",
            evidence.source_id,
            "" if is_user_input else evidence.snippet or "",
        )
        if claim.kind is ClaimKind.EXISTENCE and evidence.kind in (
            EvidenceKind.CATALOG_RECORD,
            EvidenceKind.CATALOG_COVERAGE,
        ):
            # EXISTENCE 引用卡不使用上游自由标题/摘要；版本与 source_id 必须安全。
            if not _SAFE_TEMPLATE_TOKEN.fullmatch(evidence.source_version):
                raise ClaimVerificationError(
                    "EXISTENCE_EVIDENCE_VERSION_INVALID",
                    "存在性目录证据版本必须是安全快照/记录版本 token",
                )
            template_payload = outcome.diagnostics.get("existence_template")
            query_name = (
                template_payload.get("query_name")
                if isinstance(template_payload, dict)
                else None
            )
            catalog_payload = outcome.diagnostics.get("catalog")
            resolved_rows = (
                catalog_payload.get("resolved")
                if isinstance(catalog_payload, dict)
                else None
            )
            expected_source = (
                coverage_source_id(query_name)
                if evidence.kind is EvidenceKind.CATALOG_COVERAGE
                else (
                    resolved_rows[0].get("feature_id")
                    if isinstance(resolved_rows, list)
                    and len(resolved_rows) == 1
                    and isinstance(resolved_rows[0], dict)
                    else None
                )
            )
            if not isinstance(expected_source, str) or not _SAFE_SOURCE_ID.fullmatch(
                evidence.source_id
            ):
                raise ClaimVerificationError(
                    "EXISTENCE_EVIDENCE_SOURCE_ID_INVALID",
                    "存在性目录证据 source_id 必须是安全标识，不能包含自然语言结论",
                )
            if evidence.source_id != expected_source:
                raise ClaimVerificationError(
                    "EXISTENCE_RECORD_NOT_BOUND",
                    "目录证据 source_id 与模板查询对象不匹配",
                )
        elif any(_has_unverified_existence_assertion(value) for value in visible_metadata):
            raise ClaimVerificationError(
                "EVIDENCE_METADATA_CONTAINS_EXISTENCE",
                "引用标题、摘要或版本不得夹带未核实的特征存在结论",
            )
        existence_catalog_evidence = (
            claim.kind is ClaimKind.EXISTENCE
            and evidence.kind
            in (EvidenceKind.CATALOG_RECORD, EvidenceKind.CATALOG_COVERAGE)
        )
        if (
            not existence_catalog_evidence
            and evidence.url
            and _has_unverified_existence_assertion(evidence.url, keep_urls=True)
        ):
            raise ClaimVerificationError(
                "EVIDENCE_METADATA_CONTAINS_EXISTENCE",
                "引用 URL 不得夹带未核实的特征存在结论",
            )
        if evidence.visibility == "RESTRICTED":
            raise ClaimVerificationError(
                "EVIDENCE_RESTRICTED", "受限可见证据不能进入最终回答"
            )
        if evidence.kind is EvidenceKind.HTTP_RECORD and evidence.trust != "authoritative":
            raise ClaimVerificationError(
                "HTTP_RECORD_NOT_AUTHORITATIVE",
                "HTTP_RECORD 未登记权威来源，不能支撑事实 claim",
            )
        if evidence.kind is EvidenceKind.RAG_CHUNK and evidence.trust == "unverified":
            raise ClaimVerificationError(
                "RAG_CHUNK_UNVERIFIED", "未验证的 RAG chunk 不能作为正式引用"
            )
        if evidence.kind not in _FACT_EVIDENCE_KINDS and not (
            user_requirement and evidence.kind is EvidenceKind.USER_INPUT
        ):
            raise ClaimVerificationError(
                "EVIDENCE_KIND_INCOMPATIBLE",
                f"{evidence.kind} 不能支撑 {claim.kind}",
            )


def _verify_version_claim(text: str, evidence_items: Sequence[Evidence]) -> None:
    """版本号只能来自所绑定证据；多版本时必须逐一明确列出。

    仅做子串包含判断无法识别“当前版本为 v9（来源 v1）”这类编造，
    因此由服务端剥离固定版本前缀后，要求正文只含证据版本及连接词。
    """
    normalized = re.sub(r"\s+", "", text)
    versions = sorted(
        {str(item.source_version).strip() for item in evidence_items if item.source_version},
        key=len,
        reverse=True,
    )
    if not versions or any(
        not _SAFE_TEMPLATE_TOKEN.fullmatch(version) for version in versions
    ):
        raise ClaimVerificationError(
            "VERSION_EVIDENCE_MISSING",
            "VERSION claim 缺少安全、稳定的来源版本 token",
        )
    remainder = normalized
    for version in versions:
        remainder = remainder.replace(re.sub(r"\s+", "", version), "")
    for prefix in (
        "资料版本为", "证据版本为", "来源版本为", "当前资料版本",
        "资料版本", "证据版本", "来源版本", "版本为", "版本",
        "：", ":", "，", ",", "。", "；", ";", "、", "和", "与", "及",
    ):
        remainder = remainder.replace(prefix, "")
    if remainder:
        raise ClaimVerificationError(
            "VERSION_TEXT_MISMATCH",
            "VERSION claim 只能陈述所绑定证据的 source_version，不得补充其他版本或当前状态",
        )


def render_outcome(outcome: AgentOutcome) -> RenderedAnswer:
    """确定性渲染回答；只持久化最终答案实际引用的证据。

    DEGRADED/DECLINE/HANDOFF 使用服务端固定模板，忽略模型提供的自由文案。
    """
    if outcome.outcome_type in FACTUAL_REPLY_TYPES:
        return _render_factual(outcome)

    if outcome.outcome_type is ReplyType.CLARIFY:
        question = _clarification_question(outcome)
        if not isinstance(question, str):
            raise ClaimVerificationError(
                "CLARIFY_WITHOUT_QUESTION", "CLARIFY 问题必须是字符串"
            )
        text = _sanitize_text(question)
        return RenderedAnswer(text=text or "请补充更具体的信息。")
    if outcome.outcome_type is ReplyType.DEGRADED:
        reason_code = outcome.diagnostics.get("reason_code")
        if reason_code == "CATALOG_NOT_FOUND":
            # 合法否定只从有界候选摘要重建固定提醒，不使用自由 message。
            return RenderedAnswer(
                text=render_not_found_reminder(outcome.diagnostics.get("similar"))
            )
        if reason_code == "CATALOG_UNAVAILABLE":
            return RenderedAnswer(text=CATALOG_UNAVAILABLE_TEXT)
        return RenderedAnswer(text=DEGRADED_TEXT)
    if outcome.outcome_type is ReplyType.DECLINE:
        return RenderedAnswer(text=DECLINE_TEXT)
    if outcome.outcome_type is ReplyType.HANDOFF:
        return RenderedAnswer(text=HANDOFF_TEXT)
    raise ClaimVerificationError("UNKNOWN_REPLY_TYPE", f"未知 outcome_type：{outcome.outcome_type}")


def _safe_rendered_evidence(item: Evidence, *, existence: bool) -> Evidence:
    """存在性引用使用固定展示元数据，审计 ID/版本/来源保持不变。"""
    if not existence or item.kind not in (
        EvidenceKind.CATALOG_RECORD,
        EvidenceKind.CATALOG_COVERAGE,
    ):
        return item
    title = (
        "权威特征目录记录"
        if item.kind is EvidenceKind.CATALOG_RECORD
        else "权威特征目录完整覆盖结果"
    )
    return item.model_copy(update={"title": title, "snippet": None, "url": None})


def _render_factual(outcome: AgentOutcome) -> RenderedAnswer:
    assert outcome.draft is not None  # verify_outcome 已保证
    existence_outcome = any(
        claim.kind is ClaimKind.EXISTENCE for claim in outcome.draft.claims
    )
    evidence_by_id = {item.evidence_id: item for item in outcome.evidence}
    order: list[str] = []
    claim_evidence: dict[str, tuple[str, ...]] = {}
    for claim in outcome.draft.claims:
        claim_evidence[claim.claim_id] = tuple(claim.evidence_ids)
        for evidence_id in claim.evidence_ids:
            if evidence_id not in order:
                order.append(evidence_id)

    rank = {evidence_id: index + 1 for index, evidence_id in enumerate(order)}
    lines: list[str] = []
    for claim in outcome.draft.claims:
        text = _sanitize_text(claim.text)
        if not text:
            continue
        markers = "".join(
            f"[S{rank[evidence_id]}]"
            for evidence_id in dict.fromkeys(claim.evidence_ids)
        )
        lines.append(f"{text}{(' ' + markers) if markers else ''}")
    closing = _server_closing(outcome.draft.closing)
    if closing:
        lines.append(closing)
    return RenderedAnswer(
        text="\n".join(line for line in lines if line.strip()),
        cited_evidence=tuple(
            _safe_rendered_evidence(
                evidence_by_id[evidence_id], existence=existence_outcome
            )
            for evidence_id in order
        ),
        claim_evidence=claim_evidence,
    )
