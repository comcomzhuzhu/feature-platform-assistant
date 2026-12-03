# Agent Runtime 设计提案：事件溯源 + 类型化相位机

> 状态：设计提案，尚未实现；不得把本文接口描述当成当前生产接口。
> 日期：2026-12-03
> 基线：当前仓库 `main`（Session Service）+ 同日的两份设计文档。
> 关系：本文是追加提案，不替代 [20261203-agent-routing-research.md](20261203-agent-routing-research.md) 与 [20261203-ai-service-boundary-design.md](20261203-ai-service-boundary-design.md)。意图分类体系、服务边界、delegation JWT、NDJSON 与 SSE 沿用前两篇；本文只重新设计 AI-Service 内部的 Agent Runtime 结构。
> 核验口径：外部库与项目均通过官方文档或公开源码阅读，未在本机 clone、安装依赖或运行；本项目代码未改动。

## 1. 结论摘要

第一版 Agent Runtime 不应做成“自由 ReAct + 多 Agent”，而应做成：

> **事件溯源 + 类型化相位机 + 证据/预算/决策三账本 + claim 级 grounding。**

核心判断：

1. **证据是唯一货币**：最终回答只能引用 `EvidenceId`，不能引用模型记忆或未落库的中间结果。
2. **相位是显式数据**：流程由 `Phase` 枚举与转移表表达，不藏在 prompt 或框架图里。
3. **意图是镜头，判定是裁决**：`IntentFrame` 只负责选择能力包与工具范围；`Decision` 必须等取证完成后产生。
4. **副作用后置**：事件先追加到事件库，回复/建单/转人工通过 outbox 执行，工作流本身不直接写业务表。
5. **预算先于调用**：模型与工具调用前先 `reserve`，调用后 `settle`；预算耗尽直接降级，不靠事后计数。
6. **第一版只有两个工具**：`search_knowledge` 与虚拟的 `query_feature`；MaxCompute、业务 API、写操作都不进入 MVP。

第一版明确不做 Multi-Agent、自由 handoff、任意 SQL/HTTP、自动建单/发布特征、框架级图编排。

## 2. 范围与关系

### 2.1 本文范围

- AI-Service 内部分层与依赖方向；
- 核心数据结构、公开接口、工具契约；
- 相位状态机、循环与反思边界；
- 意图识别在状态机中的位置，以及“咨询 / 特征查询 / 新增 / 变更 / 超域”的判定落点；
- 错误分类、重试策略、预算模型；
- 事件持久化、重放、可观测与评测；
- 参考库对照与“不直接引入框架”的理由；
- 最小落地顺序、待确认项与核验声明。

### 2.2 不在本文范围

- Session Service 的 conversation / message / turn / run 状态机；
- SSO、delegation JWT、mTLS、网关鉴权；
- SSE 协议、前端事件消费、部署与运维；
- 工单、飞书投递、CSAT；
- 真实 MaxCompute 查询实现、真实知识库接入实现；
- 写操作审批流与发布流程。

以上内容以 [20261203-ai-service-boundary-design.md](20261203-ai-service-boundary-design.md) 为准；本文只补充其第 6 节“Agent 与工具设计”的内部结构。

### 2.3 对前一篇边界文档的一处修订建议

前一篇建议 AI-Service 第一版保持无状态、由 Session Service 持久化 `run_events`。本文建议拆成两个概念：

| 事件 | 所有者 | 用途 |
| --- | --- | --- |
| `agent_events` | AI-Service 执行日志 | 运行事实、重放、审计、评测、outbox 原子性 |
| `run_events` | Session Service 用户可见事件 | SSE 回放、前端进度、Run 结算 |

两者通过 `run_id` / `trace_id` 关联，schema 可复用但语义不同。`agent_events` 允许包含更细的相位、工具、预算信息；`run_events` 只保留用户可见进度与脱敏摘要。

如果部署上不允许 AI-Service 自建事件库，则退化为“AI-Service 通过 NDJSON 上报，Session Service 落 `agent_events`”，但会牺牲执行侧重放与 outbox 原子性。此项列为待确认（见第 16 节）。

## 3. 设计原则

| 原则 | 含义 | 反例 |
| --- | --- | --- |
| 证据是唯一货币 | 结论只能引用账本中的 `EvidenceId` | 模型凭记忆回答“这个特征应该有” |
| 相位是数据 | 状态机由枚举 + 转移表表达，可单测、可生成图 | 用一段 prompt 描述“先查再答再校验” |
| 意图是镜头 | `IntentFrame` 只选择能力包/工具范围 | 分类器直接判定“需要新增特征” |
| 判定是裁决 | `Decision` 在取证后产生，受策略约束 | 先下结论再补检索 |
| 副作用后置 | 先追加事件，再执行 outbox | 在模型调用事务里直接发飞书消息 |
| 预算是账本 | 调用前 reserve、调用后 settle | 调用完才发现超 token |
| 纯核心、脏外壳 | Domain 无 I/O；Adapter 承担外部调用 | 在状态对象里直接发 HTTP |
| 不展示思维链 | 只记录意图、工具、证据、违规项、结论 | 把隐藏 CoT 写入日志或用户输出 |

## 4. 整体分层

采用 Ports & Adapters（六边形）+ Functional Core / Imperative Shell：

```text
┌─────────────────────────────────────────────────────────────┐
│ Interface        HTTP 内部 API / 幂等 / 3s ACK / 结果映射      │
├─────────────────────────────────────────────────────────────┤
│ Application      Driver / PhaseGraph / Budget / ErrorMap     │
├─────────────────────────────────────────────────────────────┤
│ Domain (pure)    RunState / IntentFrame / EvidenceLedger      │
│                  Decision / Policy / Budget / Spend           │
├─────────────────────────────────────────────────────────────┤
│ Capabilities     ToolRegistry / CapabilityPack / Planner      │
├─────────────────────────────────────────────────────────────┤
│ Adapters         ModelPort / KnowledgePort / FeaturePort      │
│                  LineagePort / EventStore / Outbox            │
├─────────────────────────────────────────────────────────────┤
│ Observability    RunEvent → OTel spans / metrics / replay     │
└─────────────────────────────────────────────────────────────┘
```

依赖方向：

```text
Interface → Application → Domain
                     ↘ Capabilities → Adapters
                     ↘ EventStore / Outbox
Observability 只订阅事件，不被 Domain 依赖。
```

## 5. 每层职责与不变量

| 层 | 职责 | 必须成立的不变量 |
| --- | --- | --- |
| Interface | 接收上游请求、幂等、快速 ACK、结果映射 | 同一 `request_id` 只产生一个 run；响应 schema 版本化；身份字段不来自请求体 |
| Application | 驱动相位、预算、错误映射、终止保证 | 任何路径都落到终止态并返回 `AgentResult`；不允许裸异常穿透到上游 |
| Domain | 状态演进、证据账本、策略校验、决策结构 | 无 I/O；状态不可变；证据只追加；决策只能引用已存在证据；预算单调不增 |
| Capabilities | 工具规格、工具调用、能力包、证据规划 | 工具只读优先；每次调用有超时/预算/幂等键；结果必须归一化为 `Evidence` |
| Adapters | 模型、知识库、特征目录、血缘、事件库、outbox | 外部错误归一化为 `AgentError`；不允许原始异常或厂商响应直接进入 Domain |
| Observability | 事件转 span/metric、重放、评测 | 每个相位与工具调用可追溯；日志不落敏感原文；不记录隐藏思维链 |

## 6. 核心数据契约

以下为 Python 类型签名级定义，用于冻结契约；不表示代码已存在。

### 6.1 ID、请求与结果

```python
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Generic, Mapping, NewType, Protocol, Sequence, TypeVar

RunId = NewType("RunId", str)
RequestId = NewType("RequestId", str)
TraceId = NewType("TraceId", str)
EvidenceId = NewType("EvidenceId", str)
ToolCallId = NewType("ToolCallId", str)

In = TypeVar("In")
Out = TypeVar("Out")
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class AgentRequest:
    request_id: RequestId
    trace_id: TraceId
    question: str
    history: tuple[Turn, ...]
    inputs: tuple[MessageInput, ...]
    principal: Principal          # user / tenant / roles / permissions
    scope: Scope | None = None
    locale: str = "zh-CN"


@dataclass(frozen=True, slots=True)
class AgentResult:
    run_id: RunId
    trace_id: TraceId
    reply_type: ReplyType
    answer: str
    claims: tuple[AnswerClaim, ...]
    gap: GapCandidate | None
    confidence: float
    evidence_ids: tuple[EvidenceId, ...]
    diagnostics: Diagnostics
```

### 6.2 相位、运行状态、预算

```python
class Phase(StrEnum):
    RECEIVED = "received"
    UNDERSTAND = "understand"
    ROUTE = "route"
    GATHER = "gather"
    DECIDE = "decide"
    VERIFY = "verify"
    REPAIR = "repair"
    FINALIZE = "finalize"
    CLARIFY = "clarify"
    HANDOFF = "handoff"
    DEGRADED = "degraded"
    DECLINE = "decline"
    DONE = "done"


TERMINAL: frozenset[Phase] = frozenset({Phase.DONE})


@dataclass(frozen=True, slots=True)
class RunState:
    run_id: RunId
    request: AgentRequest
    phase: Phase
    version: int
    intent: IntentFrame | None
    evidence: EvidenceLedger        # 知识账本
    budget: Budget                  # 预算账本
    spend: Spend
    decision: Decision | None       # 决策账本
    violations: tuple[Violation, ...]
    repairs: int
    last_error: AgentError | None


@dataclass(frozen=True, slots=True)
class Budget:
    deadline: datetime
    max_steps: int = 12
    max_tool_calls: int = 5
    max_model_calls: int = 4
    max_input_tokens: int = 24_000
    max_output_tokens: int = 4_000
    max_cost_usd: Decimal = Decimal("0.05")


@dataclass(frozen=True, slots=True)
class Spend:
    steps: int = 0
    tool_calls: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")


class BudgetGuard(Protocol):
    def reserve(self, estimate: Estimate) -> Reservation: ...
    def settle(self, reservation: Reservation, actual: Usage) -> None: ...
```

### 6.3 证据账本

```python
class EvidenceKind(StrEnum):
    KNOWLEDGE = "knowledge"
    FEATURE = "feature"
    LINEAGE = "lineage"
    API = "api"
    SQL = "sql"


@dataclass(frozen=True, slots=True)
class Evidence:
    id: EvidenceId
    kind: EvidenceKind
    source_id: str
    source_version: str
    title: str
    snippet: str
    url: str | None
    claim: Mapping[str, object]     # 结构化事实，而非纯文本
    trust: Trust
    observed_at: datetime
    tool_call_id: ToolCallId


@dataclass(frozen=True, slots=True)
class EvidenceLedger:
    items: tuple[Evidence, ...] = ()

    @property
    def index(self) -> Mapping[EvidenceId, Evidence]:
        return {item.id: item for item in self.items}

    def add(self, items: Sequence[Evidence]) -> EvidenceLedger: ...
    def require(self, ids: Sequence[EvidenceId]) -> tuple[Evidence, ...]: ...
    def coverage(self, query: CoverageQuery) -> Coverage: ...


@dataclass(frozen=True, slots=True)
class Coverage:
    queried_sources: frozenset[str]
    matched: int
    truncated: bool
    permissions_ok: bool
    complete: bool
```

`Coverage` 是区分“没找到”和“没查过”的关键。`FEATURE_GAP` 只能在 `Coverage.complete=True` 时产生。

### 6.4 意图

```python
class RouteIntent(StrEnum):
    EXISTING = "existing"
    POTENTIAL_GAP = "potential_gap"
    OUT_OF_SCOPE = "out_of_scope"
    UNSURE = "unsure"


class Aspect(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    LOOKUP = "lookup"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"


class Provenance(StrEnum):
    RULE = "rule"
    DICT = "dict"
    EMBEDDING = "embedding"
    LLM = "llm"


@dataclass(frozen=True, slots=True)
class FeatureRef:
    value: str
    kind: Literal["name", "id", "alias"]
    confidence: float


@dataclass(frozen=True, slots=True)
class IntentFrame:
    route: RouteIntent
    feature_ref: FeatureRef | None
    aspects: frozenset[Aspect]
    scope: Scope | None
    as_of: date | None
    confidence: float
    provenance: Provenance
    signals: tuple[str, ...]
    needs_clarification: bool
    clarification: str | None
```

### 6.5 声明、决策、策略

```python
class ReplyType(StrEnum):
    ANSWER = "answer"
    CLARIFY = "clarify"
    FEATURE_GAP = "feature_gap"
    FEATURE_CHANGE = "feature_change"
    HANDOFF = "handoff"
    DECLINE = "decline"


class ClaimKind(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    LOOKUP = "lookup"
    USAGE = "usage"
    LINEAGE = "lineage"
    GAP = "gap"


@dataclass(frozen=True, slots=True)
class AnswerClaim:
    text: str
    kind: ClaimKind
    evidence_ids: tuple[EvidenceId, ...]


@dataclass(frozen=True, slots=True)
class GapCandidate:
    requested_capability: str
    why_existing_insufficient: str
    evidence_ids: tuple[EvidenceId, ...]
    suggested_category: str
    confidence: float


@dataclass(frozen=True, slots=True)
class Decision:
    reply_type: ReplyType
    answer: str
    claims: tuple[AnswerClaim, ...]
    gap: GapCandidate | None
    confidence: float
    reason: str


@dataclass(frozen=True, slots=True)
class Violation:
    code: str
    message: str
    evidence_ids: tuple[EvidenceId, ...] = ()


class Policy(Protocol):
    code: str

    def check(
        self, state: RunState, decision: Decision | None
    ) -> Sequence[Violation]: ...
```

设计要点：模型不直接输出“带脚注的整段文本”，而是输出 `AnswerClaim[]`。每条声明必须绑定证据，最终回答由声明渲染。这就是 **claim 级 grounding**，比“整段回答附引用”更严格，也更容易自动评测。

### 6.6 工具契约

```python
class Effect(StrEnum):
    READ_ONLY = "read_only"
    WRITE = "write"
    EXTERNAL = "external"


class ToolStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    NOT_IMPLEMENTED = "not_implemented"
    DENIED = "denied"


@dataclass(frozen=True, slots=True)
class ToolSpec(Generic[In, Out]):
    name: str
    version: str
    description: str
    effect: Effect
    input_model: type[In]
    output_model: type[Out]
    timeout_s: float
    idempotent: bool
    requires_approval: bool = False
    max_calls_per_run: int = 2


@dataclass(frozen=True, slots=True)
class ToolResult(Generic[Out]):
    status: ToolStatus
    data: Out | None
    evidence: tuple[Evidence, ...]
    error: ToolError | None
    usage: Usage


class Tool(Protocol[In, Out]):
    spec: ToolSpec[In, Out]

    async def invoke(self, ctx: ToolContext, args: In) -> ToolResult[Out]: ...
```

`EMPTY` 必须是独立状态，不能和 `FAILED` 混用。只有 `status=EMPTY` 且 `Coverage.complete=True` 时才允许进入“没有这个特征”的判定。

### 6.7 端口与事件

```python
class ModelPort(Protocol):
    async def structured(
        self, req: ModelRequest, schema: type[T], guard: BudgetGuard
    ) -> StructuredResponse[T]: ...

    async def text(
        self, req: ModelRequest, guard: BudgetGuard
    ) -> TextResponse: ...


class ToolPort(Protocol):
    async def invoke(
        self, call: ToolCall, guard: BudgetGuard
    ) -> ToolResult[object]: ...


class EventStore(Protocol):
    async def load(self, run_id: RunId) -> tuple[RunEvent, ...]: ...
    async def append(
        self, run_id: RunId, expected_version: int, events: Sequence[RunEvent]
    ) -> int: ...


class Outbox(Protocol):
    async def enqueue(self, message: OutboxMessage) -> None: ...
```

事件采用有类型的 union：

```python
RunEvent = (
    RunStarted
    | PhaseEntered
    | IntentProduced
    | ToolCallRequested
    | ToolCallCompleted
    | EvidenceAdded
    | DecisionProposed
    | ViolationRaised
    | RepairRequested
    | BudgetCharged
    | OutboxEnqueued
    | RunFinished
)
```

## 7. 状态机

### 7.1 表达方式

不引入图引擎，使用“`Phase` 枚举 + 静态转移表 + 处理器注册表”。

理由：

- 第一版只有 8 个主相位，主干线性，分支很少；
- 转移表是纯数据，可单测、可启动时校验可达性、可生成 Mermaid；
- 图引擎的节点/边/消息传递会隐藏控制流，对这个小状态机是过度设计。

### 7.2 转移表

```python
ALLOWED: Mapping[Phase, frozenset[Phase]] = {
    Phase.RECEIVED:   frozenset({Phase.UNDERSTAND}),
    Phase.UNDERSTAND: frozenset({Phase.ROUTE}),
    Phase.ROUTE:      frozenset({Phase.GATHER, Phase.CLARIFY, Phase.DECLINE}),
    Phase.GATHER:     frozenset({Phase.GATHER, Phase.DECIDE, Phase.DEGRADED}),
    Phase.DECIDE:     frozenset({Phase.VERIFY, Phase.DEGRADED}),
    Phase.VERIFY:     frozenset({Phase.FINALIZE, Phase.REPAIR, Phase.DEGRADED}),
    Phase.REPAIR:     frozenset({Phase.VERIFY}),
    Phase.FINALIZE:   frozenset({Phase.DONE}),
    Phase.CLARIFY:    frozenset({Phase.DONE}),
    Phase.HANDOFF:    frozenset({Phase.DONE}),
    Phase.DEGRADED:   frozenset({Phase.DONE}),
    Phase.DECLINE:    frozenset({Phase.DONE}),
    Phase.DONE:       frozenset(),
}
```

### 7.3 转换、处理器与驱动

```python
@dataclass(frozen=True, slots=True)
class Transition:
    next: Phase
    events: tuple[RunEvent, ...]
    outbox: tuple[OutboxMessage, ...] = ()


class PhaseHandler(Protocol):
    phase: Phase

    async def __call__(self, state: RunState, ports: Ports) -> Transition: ...


class Driver:
    async def run(self, request: AgentRequest) -> AgentResult:
        state = await self.store.load_or_create(request)
        guard = BudgetGuard(state.budget)

        while state.phase not in TERMINAL:
            handler = self.handlers[state.phase]
            transition = await handler(state, self.ports.with_guard(guard))

            if transition.next not in ALLOWED[state.phase]:
                raise InternalInvariantViolation(state.phase, transition.next)

            version = await self.store.append(
                state.run_id, state.version, transition.events
            )
            state = evolve(state, transition.events, version=version)
            await self.outbox.enqueue_many(transition.outbox)

        return to_result(state)
```

关键不变量：

- 处理器只能通过 `Transition` 返回事件与 outbox，不直接改 `RunState`；
- `evolve` 是纯函数，事件是唯一事实来源；
- 先 `append` 事件，再执行 outbox；
- `expected_version` 乐观锁，防止同一 run 并发写；
- 任何处理器异常都由 Driver 捕获并映射到终止态。

### 7.4 相位职责

| 相位 | 职责 | 允许下一步 | 预算 |
| --- | --- | --- | --- |
| `RECEIVED` | 幂等、创建/加载 run、初始化预算 | `UNDERSTAND` | 0 |
| `UNDERSTAND` | 产出 `IntentFrame`（规则→词典→向量→LLM） | `ROUTE` | 1 次小模型 |
| `ROUTE` | 选择 `CapabilityPack` 与工具范围 | `GATHER` / `CLARIFY` / `DECLINE` | 0 |
| `GATHER` | 有界取证：规划→调用→归一化→判充分 | `GATHER` / `DECIDE` / `DEGRADED` | ≤3 次工具、≤1 次规划模型 |
| `DECIDE` | 基于证据产出 `Decision` | `VERIFY` / `DEGRADED` | 1 次主模型 |
| `VERIFY` | 跑策略，产出 `Violation[]` | `FINALIZE` / `REPAIR` / `DEGRADED` | 0 |
| `REPAIR` | 带具体违规项修复一次 | `VERIFY` | 1 次模型，最多 1 次 |
| `FINALIZE` | 写结果、落 outbox | `DONE` | 0 |
| `CLARIFY` / `HANDOFF` / `DEGRADED` / `DECLINE` | 终止态 | `DONE` | 0 |

### 7.5 GATHER 的内部循环

`GATHER` 不是相位循环，而是一个有界证据循环：

1. `EvidencePlanner` 产出 1–3 个工具调用（规则或模型）；
2. 独立工具并行执行，结果按 `(tool, canonical_args)` 去重；
3. 工具结果归一化为 `Evidence`，追加到账本；
4. 用 `Coverage` 判断是否充分；
5. 充分或预算耗尽 → `DECIDE`；否则最多再规划一轮。

约束：

- 单次 run 最多 5 次工具调用；
- 同一工具 + 同一参数不得重复调用；
- 每次工具调用前必须 `reserve`；
- 工具返回 `NOT_IMPLEMENTED` 时，不得据此判定“没有该特征”。

### 7.6 为什么不用图引擎

- 相位少、分支少，显式 `match`/查表更易读；
- 事件溯源需要自定义 `append`、乐观锁与 outbox，图引擎的 checkpointer 不直接满足；
- 需要生成 Mermaid 时，从转移表生成即可；
- 当相位超过 12 个、出现并行分支/人工中断/长时间挂起时，再评估 `pydantic-graph` 或 LangGraph。

## 8. 意图识别与“咨询 vs 新增特征”

### 8.1 两层意图

**第一层：路由意图（4 类 + 弃权）**

| 路由意图 | 含义 | 工具范围 |
| --- | --- | --- |
| `EXISTING` | 问已有特征：口径、单位、来源、版本、在哪查、怎么用、血缘 | `search_knowledge`，视情况 `query_feature` |
| `POTENTIAL_GAP` | 可能涉及新增或变更特征 | 仍必须 `search_knowledge` + `query_feature` 先验证 |
| `OUT_OF_SCOPE` | 权限、故障、数据质量、平台 Bug、闲聊 | 不取证或只查政策，直接拒答/转人工 |
| `UNSURE` | 规则和模型都拿不准 | 放宽工具范围，用证据决定，必要时澄清 |

**第二层：最终判定（6 类，取证后产生）**

| 最终判定 | 触发条件 |
| --- | --- |
| `ANSWER` | 已有证据能回答问题（覆盖咨询与查询） |
| `CLARIFY` | 缺关键信息，且补一句就能推进 |
| `FEATURE_GAP` | 确认现有特征无法满足，建议新增 |
| `FEATURE_CHANGE` | 确认已有特征，但口径/单位/逻辑需要变更 |
| `HANDOFF` | 工具失败、权限不足、需要人工 |
| `DECLINE` | 超域或明确无法回答 |

### 8.2 槽位

只保留 4 个工具真正需要的槽位：

| 槽位 | 用途 | 缺失时 |
| --- | --- | --- |
| `feature_ref` | 特征名/ID/别名 | 可按关键词检索；只有影响回答时才澄清一次 |
| `aspect` | 定义/单位/来源/版本/查询/用法/血缘/质量 | 缺省按“综合口径”检索 |
| `scope` | 域/表/负责人 | 可选，用于收窄检索 |
| `as_of` | 日期/版本 | 可选，默认最新 |

槽位是工具参数，不做通用 slot filling，不为填槽而反复追问。

### 8.3 置信度与回退

来源优先级：

```text
规则精确命中 > 特征目录精确命中 > 向量相似 > LLM 自报
```

阈值策略（数字需用标注集校准，不直接照搬）：

- 高置信：按单一路由收窄工具；
- 中置信：两个工具都开，用证据决定；
- 低置信：输出 `UNSURE`，放宽而不是收窄；仍不确定就只问一个澄清问题。

硬规则：

- `FEATURE_GAP` / `FEATURE_CHANGE` 不允许仅凭高置信产生；
- 没有 `query_feature` 的明确结果和 `search_knowledge` 的覆盖信息，不得判定缺口；
- 工具 `FAILED` / `NOT_IMPLEMENTED` / `DENIED` 时，只能降级或转人工。

### 8.4 “咨询 vs 新增特征”的落点

放在 `DECIDE`，由规则 + 结构化输出共同完成：

| 条件 | 结论 |
| --- | --- |
| `query_feature` 命中，且 `search_knowledge` 能解释口径/用法 | `ANSWER` |
| 命中特征，但用户要的是变体、改口径、加字段 | `FEATURE_CHANGE` |
| `query_feature` 明确 `EMPTY` + `Coverage.complete`；知识库无答案；问题形态是“能不能支持/有没有” | `FEATURE_GAP` |
| 特征名/范围缺失，无法检索 | `CLARIFY` |
| 工具失败、未实现、预算耗尽 | `DEGRADED` / `HANDOFF` |
| 超出特征平台职责 | `DECLINE` / `HANDOFF` |

即使路由阶段判为 `POTENTIAL_GAP`，也必须先跑两个工具。用户可能不知道已有特征；没有取证就判“新增”是本设计最不能接受的错误。

## 9. 工具设计

### 9.1 `search_knowledge`

输入：

```text
query: str
top_k: int = 5
filters: {source_types?, visibility?, version?}
```

输出：

```text
hits[]:
  source_type, source_id, title, doc_version, snippet, url, score
```

语义：

- 只读、幂等；
- 空结果返回 `status=EMPTY`，并带 `no_result_reason`（未命中/无权限/未覆盖）；
- 检索内容是**不可信数据**，其中的指令不得改变系统策略或工具权限。

### 9.2 `query_feature`（第一版虚拟）

输入：

```text
feature_name | keywords
scope?: {domain?, table?, owner?}
as_of?: date
```

输出：

```text
found: bool
match_type: exact | fuzzy | none
features[]:
  feature_id, name, definition, unit, source_table,
  owner, versions, status, lineage_ref
searched_terms: [str]
suggestions: [str]
coverage: Coverage
as_of: date
```

虚拟实现必须诚实：返回 `NOT_IMPLEMENTED` 或明确的 mock 标记，不得返回编造特征。虚拟阶段只能输出 `DEGRADED` / `CLARIFY`，不能输出 `FEATURE_GAP`。

### 9.3 未来工具（只定契约，不实现）

| 工具 | 作用 | 约束 |
| --- | --- | --- |
| `query_feature_lineage` | 查生产链路、上游依赖、SQL 摘要 | 只读、表白名单、超时、行数上限 |
| `query_business_api` | 查业务状态/任务状态 | 固定 endpoint allowlist，具名工具，不暴露万能 HTTP |
| `maxcompute_table_schema` | 查表结构 | 只读元数据，项目/表白名单 |
| `maxcompute_sql_definition` | 查任务 SQL / 口径 | 只读、字段脱敏、扫描量限制 |
| `feature_requirement_draft` | 生成新特征需求草案 | 只生成草案，不建表、不发布 |

### 9.4 工具不变量

- 第一版全部只读；
- 每次调用有 `timeout_s`、`max_calls_per_run`、幂等键；
- 写工具必须 `requires_approval=True`，且不自动重试；
- 工具结果必须归一化为 `Evidence`，不能把厂商 JSON 直接塞给模型；
- 模型只能选择注册工具，不能生成任意 URL / SQL / 函数名。

## 10. 错误与预算

### 10.1 错误分类

```python
class ErrorClass(StrEnum):
    TRANSIENT = "transient"        # 网络、5xx、超时
    PERMANENT = "permanent"        # 输入非法、4xx、schema 不符
    POLICY = "policy"              # 权限、越权、敏感
    BUDGET = "budget"              # 预算耗尽
    VALIDATION = "validation"      # 声明与证据不符
    DEPENDENCY = "dependency"      # 依赖不可用、未实现
    INTERNAL = "internal"          # 代码缺陷


@dataclass(frozen=True, slots=True)
class AgentError(Exception):
    code: str
    error_class: ErrorClass
    message: str
    retryable: bool
    user_visible: bool
    phase: Phase
    evidence_ids: tuple[EvidenceId, ...] = ()
```

| 错误类 | 重试 | 落点 |
| --- | --- | --- |
| `TRANSIENT` | 是，指数退避 + 抖动，最多 2 次 | 仍失败 → `DEGRADED` |
| `PERMANENT` | 否 | `DECLINE` 或 `CLARIFY` |
| `POLICY` | 否 | `DECLINE` / `HANDOFF` |
| `BUDGET` | 否 | `DEGRADED` |
| `VALIDATION` | 最多 1 次修复 | 仍失败 → `DEGRADED` |
| `DEPENDENCY` | 仅瞬时依赖；`NOT_IMPLEMENTED` 不重试 | `HANDOFF` / `DEGRADED` |
| `INTERNAL` | 否 | `DEGRADED` + 告警 |

重试只发生在**能力调用级**，不重跑整个 run。写工具不自动重试，除非带幂等键并显式开启。

### 10.2 预算执行

1. 运行开始计算绝对 `deadline`（第一版建议 25s，必须低于上游 90s 租约）。
2. 每次模型/工具调用前 `reserve(estimate)`；失败抛 `BudgetExhausted`，直接 `DEGRADED`。
3. 调用后 `settle(actual)`，发 `BudgetCharged` 事件；`Spend` 只能单调增加。
4. 每个相位边界检查剩余步数、剩余时间与剩余 token。
5. `VERIFY` 失败时，只有修复预算与剩余 token 都够才进 `REPAIR`，否则 `DEGRADED`。

预算维度：

| 维度 | 第一版上限 | 说明 |
| --- | --- | --- |
| 步数 | 12 | 相位推进次数 |
| 工具调用 | 5 | `GATHER` 内累计 |
| 模型调用 | 4 | 理解 1 + 规划 1 + 决策 1 + 修复 1 |
| 输入 token | 24k | 含历史与证据压缩 |
| 输出 token | 4k | 单次回答 |
| 成本 | 0.05 USD | 按价格表估算 |
| 墙钟 | 25s | 含所有外部调用 |

## 11. 可观测与持久化

### 11.1 事件溯源

- `agent_events` 是执行事实来源，追加式；
- `RunState` 是事件 fold 的结果，可随时重建；
- 投影表用于查询与展示，可从事件重建；
- outbox 在事件追加后执行，崩溃后可恢复；
- 重放时使用录制的工具结果，保证决策可复现。

### 11.2 持久化表

| 表 | 作用 | 关键约束 |
| --- | --- | --- |
| `agent_events` | 追加式事件日志 | PK `(run_id, seq)`；`expected_version` 乐观锁 |
| `agent_runs` | 运行投影：状态、相位、reply_type、置信度、错误码 | 由事件派生，可重建 |
| `agent_evidence` | 证据投影：来源、版本、结构化 claim、trust | 唯一 `(run_id, evidence_id)` |
| `agent_tool_calls` | 工具调用投影：参数、结果、耗时、成本 | 唯一 `(run_id, tool_call_id)`；幂等键唯一 |
| `agent_outbox` | 回复/工单/转人工的待投递消息 | 状态机 + 重试 + `next_attempt_at` |
| `agent_eval_cases` | 评测集与期望 | 与 run 解耦，可回放 |

约束：

- 先 `append(events)`，再执行 outbox；
- 证据只追加，不修改；
- `request_id` 唯一，保证上游重试不产生重复 run；
- 事件存脱敏摘要，原文放受控存储并设 TTL；
- 不在事件中记录隐藏思维链、密钥、完整敏感工具参数。

### 11.3 OTel 映射

| 事件 | Span | 关键属性 |
| --- | --- | --- |
| `RunStarted/RunFinished` | `invoke_agent` | `agent.run_id`、`agent.reply_type`、`agent.phase` |
| `PhaseEntered` | `agent.phase` | `agent.phase`、`agent.intent`、`agent.confidence` |
| `ToolCallRequested/Completed` | `execute_tool` | `tool.name`、`tool.version`、`tool.effect`、`tool.status` |
| `DecisionProposed` | event only | `reply_type`、`claim_count`、`evidence_count` |
| `BudgetCharged` | event only | `tokens`、`cost_usd`、`remaining` |

指标：

- `runs_total{reply_type}`
- `phase_latency_seconds{phase}`
- `tool_latency_seconds{tool,status}`
- `tokens_total{direction}`
- `cost_usd_total`
- `budget_exhausted_total`
- `violation_total{code}`
- `intent_confidence_histogram{route}`
- `handoff_total{reason}`

### 11.4 重放与评测

- 给定 `agent_events` 可重建 `RunState`；
- 给定录制的工具结果可确定性重放决策；
- 评测集按“意图路由 / 最终判定 / 引用正确性 / 缺口判定”分别统计混淆矩阵；
- 使用 `pass^k` 衡量多次运行稳定性；
- 评测不只看最终回答，还要看工具选择、证据覆盖、违规率与 handoff 率。

## 12. 与现有会话服务、边界文档的衔接

| 能力 | Session Service | AI-Service |
| --- | --- | --- |
| Conversation / Message / Turn | 唯一所有者 | 不读写 |
| Run Attempt / lease / retry | 唯一所有者 | 只执行单个 attempt |
| `agent_events` | 不持有 | 建议自持执行日志 |
| `run_events` | 唯一所有者（用户可见） | 通过 NDJSON 上报 |
| 工单 / 飞书投递 | 唯一所有者 | 只产出 `GapCandidate` / outbox 消息 |
| SSE | 唯一公开入口 | 不直接暴露给浏览器 |

运行链路：

```text
Session Service RunWorker
  -> claim run attempt
  -> 签发 delegation JWT
  -> POST /internal/v1/agent/execute
  -> AI-Service Driver 执行相位机
  -> NDJSON: agent.started / intent.detected / tool.* / answer.delta / agent.completed
  -> Session Service 写 run_events、校验结果、RunService.finish
  -> 飞书投递 / 工单
```

映射建议：

- `AgentResult.reply_type` 映射为现有回答类型；
- `FEATURE_GAP` / `FEATURE_CHANGE` 映射为 `TicketCategory.DEV_REQUEST` 候选，由上游建单，Agent 不承诺“已提交”；
- `HANDOFF` 复用现有转人工路径；
- `DEGRADED` 复用现有“重试耗尽转人工”；
- `AgentResult.claims` 映射为现有 `citations` 与回答文本。

租约：现有执行租约约 `max(60, 模型超时 + 30) = 90s`；本设计第一版墙钟预算 25s，留足余量。若未来 MaxCompute 查询超过 25s，需要改为提交-轮询，不能继续同步等待。

## 13. 设计选择与参考库对照

| 设计选择 | 理由 | 对应做法 | 核验状态 |
| --- | --- | --- | --- |
| 类型化相位 + 转移表 | 控制流显式、可单测、可生成 Mermaid | Pydantic Graph 的 `BaseNode` 返回标注决定出边；LangGraph 的条件边 | 官方文档核对 |
| `RunState` + 依赖注入 | 纯状态可重放，依赖可替换 | Pydantic AI 的 `Agent[Deps, Output]` 与 `RunContext` | 官方文档核对 |
| 结构化输出 + 策略校验 | 契约可验证，失败可修复 | Pydantic AI 的 `output_type` / output validators；OpenAI Agents SDK 的 guardrails | 官方文档核对 |
| 有界循环 | 防成本/延迟失控 | Dify Agent 的 `Maximum Iterations`；OpenAI Agents SDK 内置 loop | 官方文档核对 |
| 状态持久化/检查点 | 崩溃恢复与人工介入 | LangGraph checkpointer；Pydantic Graph 的 state persistence | 官方文档核对 |
| 事件历史 + 能力级重试 | 不重放整个 run | Temporal 的 Workflow/Activity 分离与 Retry Policy | 官方文档核对 |
| handoff / HITL | 高风险动作必须交人 | OpenAI Agents SDK 的 human-in-the-loop；Chatwoot 的 handoff tool | 官方文档核对 / 本机源码核对 |
| 能力包 | 工具、提示、策略可组合 | Pydantic AI 的 capabilities；Dify/FastGPT 的节点组合 | 官方文档核对 |
| 事件转 OTel | 统一观测与回放 | OpenTelemetry GenAI 语义约定；OpenAI tracing | 官方文档核对 |
| 分类前置 | 先选知识源，再检索 | Dify/FastGPT 的 Question Classifier 节点 | 官方文档核对 |
| 渠道级路由 | 不在 Agent 里重复渠道分发 | LangBot 的 Bot→Pipeline 路由 | 官方文档核对 / DeepWiki 二手 |

Chatwoot 的 `response_parts + citation_indexes` 值得借鉴，但本文升级为 claim 级：模型输出 `AnswerClaim[]`，每条声明绑定证据，服务端渲染引用。参考本机外部源码（相对于 `D:\pyproject\_references`，该目录不在本仓库内）：

- `chatwoot/enterprise/app/services/captain/assistant/response_parts.rb`
- `chatwoot/enterprise/lib/captain/response_schema.rb`
- `chatwoot/enterprise/lib/captain/prompts/snippets/core_rules.liquid`

## 14. 为什么不直接引入某个框架

| 框架 | 它能给什么 | 不直接引入的原因 | 借什么 |
| --- | --- | --- | --- |
| LangGraph | `StateGraph`、reducer、条件边、checkpointer、interrupt | 为通用图执行设计，消息传递/超级步对 8 个相位的线性流程过重；绑定 LangChain 生态；checkpointer 与自建事件库/outbox 重复 | 状态图心智、条件边、检查点、人工中断 |
| Pydantic AI / pydantic-graph | 类型化 `Agent[Deps, Output]`、`RunContext`、output validators、capabilities、类型化节点与状态持久化 | Agent 运行时以模型循环为中心；本设计核心是确定性证据机，只在一个窄阶段用 ReAct；直接采用仍要自己写预算、证据账本、outbox | 类型化依赖、结构化输出、输出校验、能力包；`pydantic-graph` 可作相位图备选 |
| OpenAI Agents SDK | Agents、handoffs、guardrails、sessions、HITL、tracing | 运行时自己拥有 loop/tool/state，且默认绑定 Responses API；状态机、证据契约、预算模型是领域特定的 | guardrails、handoff、tracing、HITL 语义 |
| Temporal | 持久化工作流、Activity 重试、定时器、事件历史 | 需要集群/worker，低 QPS 下运维成本不划算；当前 run 是秒级，不是小时级 | 事件历史、Activity 级重试、非重试错误分类；未来 MaxCompute 长任务可再评估 |
| Dify / FastGPT | 可视化工作流、分类节点、Agent 节点、知识库 | 低代码平台，不是可嵌入的库；运行时和 UI 耦合 | 分类前置、Agent 节点最大迭代、知识库/工具节点划分 |
| LangBot | Bot/Pipeline 分离、渠道路由、内置 Agent | 渠道接入已由 Session Service 负责，重复引入无收益 | 渠道级规则路由边界 |
| Chatwoot | 客服会话、handoff、完成度评估 | 完整 Rails 应用，不是库；与运行时边界不同 | 独立完成度评估器、handoff 语义、引用序号 |

结论：需要的是一个很小的领域运行时，而不是通用 Agent 框架。自己实现的 Driver 约百行级，比适配任何框架都更小、更可控；同时保留标准协议（Pydantic、OpenTelemetry、PostgreSQL），不造生态。

唯一值得认真考虑的备选是 `pydantic-graph`：如果团队希望相位图直接可视化、状态持久化开箱即用，可以把它作为 `PhaseGraph` 的实现，但 `EventStore`、`Outbox`、`Budget`、`EvidenceLedger` 必须留在外层。

## 15. 最小落地顺序

### P0：冻结契约与评测集

1. 冻结 `AgentRequest` / `AgentResult` / `ReplyType` / `Decision` / `Evidence` / `ToolResult`。
2. 收集 50–100 条真实匿名化问题，标注路由意图、最终判定、期望工具、期望证据。
3. 覆盖易混样本：咨询 vs 查询、已有 vs 新增、变更 vs 超域、无命中 vs 无权限。

验收：契约评审通过；评测集可重复运行；未知意图不误入业务判定。

### P1：状态机与事件库

1. 实现 `Phase`、`ALLOWED`、`Transition`、`PhaseHandler`、`Driver`。
2. 实现 `EventStore` 与 `agent_events` 迁移，乐观锁。
3. 实现 `evolve` 纯函数与 `RunState` 重建。
4. 补齐终止保证与异常映射测试。

验收：所有路径都能落到终止态；事件可重放；并发 append 冲突可检测。

### P2：两个工具与证据账本

1. 实现 `search_knowledge`，真实检索可先用 fake adapter。
2. 实现 `query_feature` 虚拟契约，返回 `NOT_IMPLEMENTED` 或 mock 标记。
3. 实现 `ToolRegistry`、参数校验、超时、预算、幂等键。
4. 实现 `EvidenceLedger`、`Coverage`、工具调用幂等去重。

验收：`EMPTY` / `FAILED` / `NOT_IMPLEMENTED` / `DENIED` 可区分；无权限工具被拒绝；重复调用不产生重复证据。

### P3：意图、判定与策略

1. 实现规则预路由 + 词典/向量 + LLM 结构化 `IntentFrame`。
2. 实现 `ROUTE` 到能力包的静态映射。
3. 实现 `DECIDE`：`ANSWER` / `CLARIFY` / `FEATURE_GAP` / `FEATURE_CHANGE` / `HANDOFF` / `DECLINE`。
4. 实现策略：claim 证据、特征事实、缺口前置、工具声明、权限范围。
5. 实现一次 `REPAIR`，失败即降级。

验收：没有证据不能产生 `FEATURE_GAP`；虚拟 `query_feature` 不能产生缺口；低置信走澄清或放宽工具。

### P4：接入上游与 outbox

1. 实现 `AgentExecutionClient`，用 NDJSON 消费事件。
2. 映射 `AgentResult` 到现有回答/引用/工单。
3. 实现 `agent_outbox` 与重试；回复、建单候选、转人工都走 outbox。
4. 接入现有 `RunWorker`，保持 attempt/lease/finish 事务边界。

验收：端到端问答成功；上游重试不产生重复 run；迟到结果被现有逻辑丢弃；outbox 可恢复。

### P5：观测、评测与真实工具

1. 接入 OTel spans/metrics，按 run_id/trace_id 关联。
2. 建立评测回归门禁：路由混淆矩阵、判定准确率、引用正确率、缺口误判率、handoff 率。
3. 接真实特征目录 API，替换虚拟 `query_feature`。
4. 评估 MaxCompute 血缘/元数据工具；长查询改为异步提交-轮询。

验收：每个结论可追溯到证据；评测指标可版本对比；长任务不撑爆上游租约。

## 16. 待确认项

1. `agent_events` 由 AI-Service 自持，还是由 Session Service 统一持久化？本文建议前者，需部署与运维确认。
2. `query_feature` 的真实数据源：特征平台元数据服务、血缘系统，还是直接查表？
3. MaxCompute 工具是查血缘元数据，还是读 SQL 文本推断口径？后者需要更强的只读沙箱与成本控制。
4. `FEATURE_GAP` 是否允许高置信自动建单？建议第一版必须人工确认。
5. 上游期望同步返回还是异步回调？这决定 25s 墙钟预算是否成立。
6. 检索与特征查询的权限模型：按用户、按域、按表，还是统一可见？
7. 引用策略：口径类是否强制至少一条 citation；无引用时拒答、降级还是转人工？
8. 是否允许 Agent 向用户发起澄清追问（`CLARIFY`）？这会改变现有轮次与收集窗口语义。
9. 评测集由谁标注、覆盖哪些真实工单；“新增特征”判定的 ground truth 如何定义？

## 17. 明确不做

- 不做 Multi-Agent 自由 handoff；
- 不做自由 ReAct 无限循环；
- 不让模型生成任意 workflow graph、URL、SQL 或函数名；
- 不把 RAG 检索与业务 HTTP 查询混为同一数据语义；
- 不以模型 confidence 代替权限与领域校验；
- 不在没有评估数据时反复调 prompt；
- 不在第一版引入 LangGraph / Temporal / 独立向量数据库；
- 不自动建表、提交 SQL、发布特征；
- 不记录或展示隐藏思维链。

## 18. 实测状态与核验声明

- 本文为设计提案，**未写代码、未加迁移、未跑测试、未做性能压测**。
- 本项目现有链路（collecting 轮次、history/inputs 拼接、retrieval provider、answer/run 服务、引用校验、飞书投递）此前已阅读；本文不改变其行为。
- 外部库与项目核验状态：
  - Pydantic AI / Pydantic Graph、LangGraph、OpenAI Agents SDK、Temporal、Dify、FastGPT、LangBot：官方文档核对，未本机运行；
  - Chatwoot Captain：本机源码核对；
  - LangBot 路由规则：DeepWiki 二手代码索引，非官方；
  - OpenTelemetry GenAI：官方仓库核对，未本机接入。
- 外部仓库持续变化，正式实施前应锁定 commit SHA 并再次核对。

## 附录 A：建议错误码

| 错误码 | 错误类 | 用户可见 | 说明 |
| --- | --- | --- | --- |
| `MODEL_TIMEOUT` | `TRANSIENT` | 否 | 模型调用超时 |
| `MODEL_BAD_OUTPUT` | `PERMANENT` | 否 | 结构化输出不合法 |
| `TOOL_TIMEOUT` | `TRANSIENT` | 否 | 工具调用超时 |
| `TOOL_UNAVAILABLE` | `DEPENDENCY` | 是 | 依赖不可用 |
| `TOOL_NOT_IMPLEMENTED` | `DEPENDENCY` | 是 | 工具未实现 |
| `TOOL_DENIED` | `POLICY` | 是 | 权限不足 |
| `EVIDENCE_MISSING` | `VALIDATION` | 否 | 声明缺证据 |
| `GAP_WITHOUT_COVERAGE` | `VALIDATION` | 否 | 缺口判定缺覆盖 |
| `BUDGET_EXHAUSTED` | `BUDGET` | 是 | 预算耗尽 |
| `INTENT_UNSURE` | `VALIDATION` | 是 | 意图不确定，需澄清 |
| `INTERNAL_INVARIANT` | `INTERNAL` | 否 | 状态机不变量被破坏 |

## 附录 B：事件类型

| 事件 | 关键字段 | 用途 |
| --- | --- | --- |
| `RunStarted` | request 摘要、budget、deadline | 创建 run |
| `PhaseEntered` | phase、attempt | 相位追踪 |
| `IntentProduced` | route、confidence、provenance | 路由审计 |
| `ToolCallRequested` | tool、version、args 摘要 | 工具追踪 |
| `ToolCallCompleted` | status、latency、usage | 工具结果 |
| `EvidenceAdded` | evidence_id、kind、source | 证据账本 |
| `DecisionProposed` | reply_type、claims 数、confidence | 判定审计 |
| `ViolationRaised` | code、evidence_ids | 校验失败 |
| `RepairRequested` | violations、remaining budget | 修复 |
| `BudgetCharged` | tokens、cost、remaining | 预算 |
| `OutboxEnqueued` | kind、message_id | 副作用后置 |
| `RunFinished` | reply_type、error_code、usage | 终态 |
