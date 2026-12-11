"""回答生成层（R5a）：把执行证据转换为结构化 claims。

设计依据：``docs/agent-runtime-selection.md`` §3（execution 构建 draft）/ §8。

- 只产出 ``AnswerDraft``，不写用户可见文案、不生成引用标记；
- EXISTENCE 短路、SOP、无步骤模板与无证据/未就绪执行一律不调用模型；
- claim 只能引用 prompt 中实际提供的 evidence_id；
- 非法 JSON/schema/禁止内容最多 repair 1 次，仍失败交由校验层降级。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from enum import StrEnum

import httpx
from pydantic import ValidationError

from ai_service.contracts.claim import AnswerDraft, ClaimKind
from ai_service.contracts.evidence import Evidence, Trust, Visibility
from ai_service.contracts.plan import ExecutionPlan, PlanTemplate
from ai_service.contracts.request import Request
from ai_service.execution.engine import ExecutionResult
from ai_service.observability import metrics
from ai_service.settings import AIServiceSettings
from ai_service.tools.base import ToolStatus
from ai_service.utils import load_first_json_object

logger = logging.getLogger(__name__)

GENERATION_PROMPT_VERSION = "generation-claims-v1"
MAX_REPAIRS = 1
MAX_EVIDENCE_ITEMS = 10
MAX_SNIPPET_CHARS = 2000
MAX_PREVIOUS_OUTPUT_CHARS = 4000


class GenerationFailure(StrEnum):
    TIMEOUT = "TIMEOUT"
    HTTP_ERROR = "HTTP_ERROR"
    INVALID_JSON = "INVALID_JSON"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    FORBIDDEN_CONTENT = "FORBIDDEN_CONTENT"
    UNKNOWN_EVIDENCE = "UNKNOWN_EVIDENCE"


class SkipReason(StrEnum):
    EXISTENCE_SHORT_CIRCUIT = "EXISTENCE_SHORT_CIRCUIT"
    SOP_TEMPLATE = "SOP_TEMPLATE"
    NON_GENERATIVE_TEMPLATE = "NON_GENERATIVE_TEMPLATE"
    EXECUTION_NOT_READY = "EXECUTION_NOT_READY"
    NO_EVIDENCE = "NO_EVIDENCE"


@dataclass(frozen=True)
class GenerationResult:
    draft: AnswerDraft | None
    skipped: bool
    skip_reason: SkipReason | None
    failure: GenerationFailure | None
    attempts: int
    repairs: int
    latency_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    model: str
    prompt_version: str = GENERATION_PROMPT_VERSION
    failure_detail: str | None = None
    failure_preview: str | None = None
    failure_finish_reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.draft is not None

    @property
    def error_code(self) -> str | None:
        if self.ok or self.skipped:
            return None
        if self.failure in (GenerationFailure.TIMEOUT, GenerationFailure.HTTP_ERROR):
            return "MODEL_UNAVAILABLE"
        return "MODEL_INVALID_OUTPUT"


class _InvalidOutput(Exception):
    def __init__(self, failure: GenerationFailure, detail: str) -> None:
        super().__init__(detail)
        self.failure = failure
        self.detail = detail


class _ModelCall:
    def __init__(
        self,
        *,
        content: str | None = None,
        failure: GenerationFailure | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        finish_reason: str | None = None,
    ) -> None:
        self.content = content
        self.failure = failure
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.finish_reason = finish_reason


class ClaimGenerator:
    """OpenAI 兼容 Chat Completions 的结构化 claim 生成器。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_tokens: int,
        trust_env_proxy: bool = False,
        json_mode: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("MODEL_BASE_URL 必须是包含 host 的 http(s) URL")
        if not api_key.strip():
            raise ValueError("生成层需要 MODEL_API_KEY")
        if not model.strip():
            raise ValueError("生成层需要 MODEL_NAME")
        if timeout_seconds <= 0 or max_tokens <= 0:
            raise ValueError("生成层超时和 max_tokens 必须为正数")
        self._url = f"{normalized}/chat/completions"
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout_seconds = timeout_seconds
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(1.0, timeout_seconds))
        self._max_tokens = max_tokens
        self._trust_env_proxy = trust_env_proxy
        self._json_mode = json_mode
        self._client = client

    @classmethod
    def from_settings(
        cls,
        settings: AIServiceSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> "ClaimGenerator":
        """使用独立的生成层超时与 token 上限，不占用理解层预算。"""

        return cls(
            base_url=settings.model_base_url,
            api_key=settings.model_api_key,
            model=settings.model_name,
            timeout_seconds=settings.agent_generation_timeout_seconds,
            max_tokens=settings.agent_generation_max_tokens,
            trust_env_proxy=settings.ai_model_trust_env_proxy,
            json_mode=settings.ai_model_json_mode_enabled,
            client=client,
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    async def generate(
        self,
        execution: ExecutionResult,
        request: Request,
        *,
        run_id: str = "",
        turn_id: str = "",
    ) -> GenerationResult:
        skip = _skip_reason(execution)
        if skip is not None:
            return self._skipped(skip)

        usable = _usable_evidence(execution.evidence)
        if len(usable) != len(execution.evidence):
            logger.info(
                "generation_evidence_filtered run=%s turn=%s total=%d usable=%d",
                run_id,
                turn_id,
                len(execution.evidence),
                len(usable),
            )
        evidence = usable[:MAX_EVIDENCE_ITEMS]
        if not evidence:
            # 全部证据都会被校验层拒绝（RESTRICTED / UNVERIFIED），生成必败。
            return self._skipped(SkipReason.NO_EVIDENCE)
        available = {item.evidence_id for item in evidence}
        messages = _messages(request, execution.plan, evidence)

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self._timeout, trust_env=self._trust_env_proxy
        )
        started = time.perf_counter()
        attempts = 0
        repairs = 0
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        try:
            call = await self._call(client, messages)
            attempts += 1
            prompt_tokens = call.prompt_tokens
            completion_tokens = call.completion_tokens
            if call.failure is not None:
                return self._failed(
                    call.failure,
                    attempts,
                    repairs,
                    started,
                    run_id,
                    turn_id,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    finish_reason=call.finish_reason,
                )

            try:
                draft = _parse_draft(call.content or "", available)
            except _InvalidOutput as exc:
                if repairs >= MAX_REPAIRS:
                    return self._failed(
                        exc.failure,
                        attempts,
                        repairs,
                        started,
                        run_id,
                        turn_id,
                        detail=exc.detail,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        finish_reason=call.finish_reason,
                        preview=call.content,
                    )
                repairs += 1
                previous = (call.content or "")[:MAX_PREVIOUS_OUTPUT_CHARS]
                repair_messages = messages + [
                    {"role": "assistant", "content": previous},
                    {"role": "user", "content": _repair_instruction(exc)},
                ]
                call = await self._call(client, repair_messages)
                attempts += 1
                if call.prompt_tokens is not None:
                    prompt_tokens = call.prompt_tokens
                if call.completion_tokens is not None:
                    completion_tokens = call.completion_tokens
                if call.failure is not None:
                    return self._failed(
                        call.failure,
                        attempts,
                        repairs,
                        started,
                        run_id,
                        turn_id,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        finish_reason=call.finish_reason,
                    )
                try:
                    draft = _parse_draft(call.content or "", available)
                except _InvalidOutput as retry_exc:
                    return self._failed(
                        retry_exc.failure,
                        attempts,
                        repairs,
                        started,
                        run_id,
                        turn_id,
                        detail=retry_exc.detail,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        finish_reason=call.finish_reason,
                        preview=call.content,
                    )

            latency_ms = _elapsed_ms(started)
            logger.info(
                "generation_finished run=%s turn=%s status=ok attempts=%d repairs=%d "
                "claims=%d evidence=%d latency_ms=%d prompt_tokens=%s completion_tokens=%s",
                run_id,
                turn_id,
                attempts,
                repairs,
                len(draft.claims),
                len(evidence),
                latency_ms,
                prompt_tokens,
                completion_tokens,
            )
            return GenerationResult(
                draft=draft,
                skipped=False,
                skip_reason=None,
                failure=None,
                attempts=attempts,
                repairs=repairs,
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                model=self._model,
            )
        finally:
            if close_client:
                await client.aclose()

    async def _call(
        self,
        client: httpx.AsyncClient,
        messages: list[dict[str, str]],
    ) -> _ModelCall:
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self._max_tokens,
        }
        if self._json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            response = await client.post(
                self._url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                timeout=self._timeout,
            )
        except (httpx.TimeoutException, TimeoutError):
            return _ModelCall(failure=GenerationFailure.TIMEOUT)
        except httpx.HTTPError:
            return _ModelCall(failure=GenerationFailure.HTTP_ERROR)

        if not 200 <= response.status_code < 300:
            return _ModelCall(failure=GenerationFailure.HTTP_ERROR)
        prompt_tokens, completion_tokens = _usage(response)
        try:
            envelope = response.json()
            choice = envelope["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            return _ModelCall(
                failure=GenerationFailure.INVALID_JSON,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        finish_reason = choice.get("finish_reason")
        if not isinstance(finish_reason, str):
            finish_reason = None
        if not isinstance(content, str) or not content.strip():
            return _ModelCall(
                failure=GenerationFailure.INVALID_JSON,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                finish_reason=finish_reason,
            )
        return _ModelCall(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason=finish_reason,
        )

    def _skipped(self, reason: SkipReason) -> GenerationResult:
        return GenerationResult(
            draft=None,
            skipped=True,
            skip_reason=reason,
            failure=None,
            attempts=0,
            repairs=0,
            latency_ms=0,
            prompt_tokens=None,
            completion_tokens=None,
            model=self._model,
        )

    def _failed(
        self,
        failure: GenerationFailure,
        attempts: int,
        repairs: int,
        started: float,
        run_id: str,
        turn_id: str,
        *,
        detail: str = "",
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        finish_reason: str | None = None,
        preview: str | None = None,
    ) -> GenerationResult:
        latency_ms = _elapsed_ms(started)
        if failure in (
            GenerationFailure.INVALID_JSON,
            GenerationFailure.SCHEMA_INVALID,
        ):
            metrics.incr(
                "agent_schema_failures",
                stage="generation",
                error_code=failure.value,
            )
        logger.warning(
            "generation_finished run=%s turn=%s status=degraded attempts=%d repairs=%d "
            "reason=%s detail=%s latency_ms=%d prompt_tokens=%s completion_tokens=%s "
            "finish_reason=%s preview=%s",
            run_id,
            turn_id,
            attempts,
            repairs,
            failure.value,
            detail,
            latency_ms,
            prompt_tokens,
            completion_tokens,
            finish_reason or "-",
            _preview(preview),
        )
        return GenerationResult(
            draft=None,
            skipped=False,
            skip_reason=None,
            failure=failure,
            attempts=attempts,
            repairs=repairs,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self._model,
            failure_detail=detail or None,
            failure_preview=_preview(preview) if preview else None,
            failure_finish_reason=finish_reason,
        )


_FORBIDDEN_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("URL", re.compile(r"https?://|www\.", re.IGNORECASE)),
    (
        "SQL",
        re.compile(
            r"\b(?:select|insert|update|delete|drop|alter|truncate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "TOOL",
        re.compile(
            r"\b(?:catalog|rag|query_feature|search_knowledge)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "EXISTENCE",
        re.compile(
            r"不存在|未被收录|未被登记|未收录|未登记|查无|已存在|已收录|"
            r"已登记|存在于"
        ),
    ),
    (
        # 引用标记只能由 renderer 生成；模型自造 [S1] / [S#] 一律拒绝。
        "CITATION_MARKER",
        re.compile(r"\[\s*S\s*(?:#|\d+)\s*\]", re.IGNORECASE),
    ),
    (
        # 结构性 Markdown 最小集合：标题、列表、链接、代码围栏。
        "MARKDOWN",
        re.compile(
            r"```|^#{1,6}\s+|\[[^\]\n]+\]\([^)\n]+\)|^\s*[-*+]\s+",
            re.MULTILINE,
        ),
    ),
)


def _skip_reason(execution: ExecutionResult) -> SkipReason | None:
    if execution.short_circuit or execution.plan.template is PlanTemplate.EXISTENCE:
        return SkipReason.EXISTENCE_SHORT_CIRCUIT
    if execution.plan.template is PlanTemplate.SOP:
        return SkipReason.SOP_TEMPLATE
    if execution.plan.template is not PlanTemplate.CONSULTATION:
        return SkipReason.NON_GENERATIVE_TEMPLATE
    if execution.status is not ToolStatus.OK:
        return SkipReason.EXECUTION_NOT_READY
    if not execution.evidence:
        return SkipReason.NO_EVIDENCE
    return None


def _usable_evidence(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    """过滤校验层必然拒绝的证据（RESTRICTED / UNVERIFIED），避免生成后必败。"""

    return tuple(
        item
        for item in evidence
        if item.visibility is not Visibility.RESTRICTED
        and item.trust is not Trust.UNVERIFIED
    )


def _parse_draft(content: str, available: set[str]) -> AnswerDraft:
    decoded = load_first_json_object(content)
    if decoded is None:
        raise _InvalidOutput(
            GenerationFailure.INVALID_JSON, "json_object_not_found"
        )
    try:
        draft = AnswerDraft.model_validate(decoded)
    except ValidationError as exc:
        raise _InvalidOutput(
            GenerationFailure.SCHEMA_INVALID, "schema_validation_failed"
        ) from exc
    for claim in draft.claims:
        if claim.kind is ClaimKind.EXISTENCE:
            raise _InvalidOutput(
                GenerationFailure.FORBIDDEN_CONTENT, "existence_claim"
            )
        unknown = set(claim.evidence_ids) - available
        if unknown:
            raise _InvalidOutput(
                GenerationFailure.UNKNOWN_EVIDENCE, "unknown_evidence_id"
            )
        for kind, pattern in _FORBIDDEN_CLAIM_PATTERNS:
            if pattern.search(claim.text):
                raise _InvalidOutput(
                    GenerationFailure.FORBIDDEN_CONTENT, kind.lower() + "_in_claim"
                )
    return draft


def _messages(
    request: Request,
    plan: ExecutionPlan,
    evidence: tuple[Evidence, ...],
) -> list[dict[str, str]]:
    evidence_lines: list[str] = []
    for item in evidence:
        snippet = item.snippet
        if len(snippet) > MAX_SNIPPET_CHARS:
            snippet = snippet[:MAX_SNIPPET_CHARS] + "…"
        evidence_lines.append(
            f"[{item.evidence_id}] kind={item.kind.value} "
            f"source_type={item.source_type.value} version={item.source_version}\n{snippet}"
        )
    aspects = ", ".join(item.value for item in plan.aspects) or "（未指定）"
    system = (
        "你是特征平台问答的结构化 claim 生成器。只输出一个 JSON 对象，不要 Markdown、"
        "不要解释、不要用户可见文案。\n"
        "输出格式：{\"claims\":[{\"claim_id\":\"c1\",\"kind\":\"definition\","
        "\"text\":\"...\",\"evidence_ids\":[\"ev_rag_1\"]}]}\n"
        "约束：\n"
        "1. claims 为 1 到 50 条；每条 claim 必须绑定 1 到 20 个 evidence_id。\n"
        "2. 只能引用下面列出的 evidence_id，不得编造 id，不得引用未提供的证据。\n"
        "3. kind 只能取 definition/unit/source/version/usage/lineage/quality/lookup/"
        "user_requirement；不得输出 existence。\n"
        "4. 不得输出 URL、SQL 语句或工具名（catalog/rag/query_feature/search_knowledge）。\n"
        "5. 不得断言特征存在或不存在；存在性由目录固定模板处理。\n"
        "6. 不得输出引用标记、Markdown 或任何面向用户的结束语。\n"
        "7. 只写证据中可核实的事实，不补充证据之外的信息。"
    )
    user = (
        f"当前问题：{request.question}\n"
        f"关注方面：{aspects}\n"
        "证据（只能引用这些 evidence_id）：\n" + "\n\n".join(evidence_lines)
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _repair_instruction(exc: _InvalidOutput) -> str:
    return (
        f"上一次输出不合法（{exc.failure.value}: {exc.detail}）。"
        "请重新只输出一个合法 JSON 对象，严格满足字段、长度、evidence_id 与禁止内容约束，"
        "不要输出任何解释或 Markdown。"
    )


def _preview(text: str | None, limit: int = 240) -> str:
    """把模型原文压成单行短预览，便于定位解析失败原因（截断/前后说明）。"""

    if not text:
        return "-"
    compact = " ".join(text.split())
    return compact[:limit] + ("…" if len(compact) > limit else "")


def _usage(response: httpx.Response) -> tuple[int | None, int | None]:
    try:
        usage = response.json().get("usage")
    except ValueError:
        return None, None
    if not isinstance(usage, dict):
        return None, None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    return (
        prompt if isinstance(prompt, int) and not isinstance(prompt, bool) else None,
        completion if isinstance(completion, int) and not isinstance(completion, bool) else None,
    )


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))
