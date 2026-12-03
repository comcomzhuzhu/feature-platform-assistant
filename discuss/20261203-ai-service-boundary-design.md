# AI-Service 边界与落地设计提案

> 状态：设计提案，尚未实现；不得将本文接口描述当成当前生产接口。
> 基线仓库：\`comcomzhuzhu/feature-platform-assistant\`，分支 \`main\`。
> 核验基线：2026-12-03；以本次读取的代码为依据，代码变化后需重新核对。
> 目标：在保留现有会话/轮次/Run Attempt 状态机的前提下，将智能执行能力抽离为独立 AI-Service。

## 1. 结论摘要

**保留当前仓库作为 Session Service；新增独立 Python / FastAPI AI-Service。**

当前仓库已实现：
- \`conversations\`、\`messages\`、\`turns\`、\`runs\`、\`tickets\`、\`citations\` 等会话与工单模型；
- \`POST /api/v1/chat/messages\` 返回 202，问题异步进入轮次；
- \`RunService\` 负责 Run Attempt 领取、CAS、租约、失败重试与结算；
- \`RunWorker\` 在事务外调用 \`AnswerService\`，成功后再调用 \`RunService.finish\`；
- \`AnswerService\` 目前执行 placeholder retrieval → model → 引用校验；模型支持 placeholder 和 OpenAI-compatible Chat Completions；
- 飞书建群回调已有 HMAC 服务间签名校验实现。

当前尚未实现：
- 生产 SSO / JWT。当前 \`services/auth.py\` 只读取 \`X-User-Id\`，\`AUTH_MODE\` 只有 \`dev_header\` / \`disabled\`；
- 真实检索。当前 \`infrastructure/retrieval.py\` 只有 placeholder；
- Agent / Tool Calling / Agent Loop；
- 用户可消费的 SSE 事件流。

因此不重建会话服务、不复制 Turn / Run 状态机，也不把尚未存在的 RAG、Agent 或 SSO 描述成现有能力。

## 2. 服务职责与状态所有权

| 能力 | Session Service（当前仓库） | AI-Service（新增） |
|---|---|---|
| 用户登录 / SSO 验证 | 验证上游 SSO Token，建立内部用户身份 | 不处理登录 |
| 用户身份委托 | 为单次 Run 签发短时 delegation JWT | 验证 JWT 并建立可信执行上下文 |
| Conversation / Message / Turn | 唯一所有者 | 不读写会话表 |
| Run Attempt / lease / retry / cancel | 唯一所有者 | 只接收一个 attempt 执行 |
| Agent 规划与循环 | 不负责 | 负责 |
| Tool Registry / Tool Executor | 不负责 | 负责工具选择、参数校验、权限二次校验与执行 |
| 领域分析 | 保存最终回答与引用 | 特征咨询、需求解析、语义比对和证据整理 |
| SSE 对前端暴露 | 唯一公开入口，做事件代理 | 不直接暴露给浏览器 |
| 工单、飞书消息投递 | 唯一所有者 | 不处理渠道投递 |

### 2.1 为什么沿用当前 Run Worker

当前 \`RunWorker.run_once\` 已经按以下顺序工作：

1. 维护 COLLECTING 窗口、回收过期租约、处理提醒；
2. 通过 \`RunService.claim_next()\` 领取一个 Run Attempt；
3. 在数据库事务外加载 history / inputs 并执行 \`AnswerService.answer()\`；
4. 通过新的短事务调用 \`RunService.finish()\` 保存结果。

第一版只替换第 3 步的执行实现：把本地 \`AnswerService\` 替换为远程 \`AgentExecutionClient\`。领取、attempt、租约、重试、轮次作废检查、回答落库和飞书投递继续复用当前实现。

AI-Service 第一版保持无状态执行服务，不建立第二套 Conversation / Turn / Run 数据模型。Agent 中间事件由 Session Service 接收并持久化。长流程检查点等需求出现后，再评估独立持久化，不在 MVP 预建。

### 2.2 运行时调用链

\`\`\`text
Frontend
  -> Session Service POST /api/v1/chat/messages
  -> ConversationService.ask()：消息落库、Turn/Run 入队，返回 202
  -> RunWorker.claim_next()：领取当前 run attempt
  -> Session Service 签发短时 delegation JWT
  -> mTLS + delegation JWT
  -> AI-Service POST /internal/v1/agent/execute
  -> NDJSON 事件流：agent/tool/progress/result
  -> Session Worker 消费事件；结果校验后 RunService.finish()
  -> Session Service 持久化 run_events / citations / outbound message
  -> Frontend GET /api/v1/chat/turns/{turn_id}/events
  -> Session Service SSE proxy（回放持久化事件）
\`\`\`

外部模型、知识检索、业务 API、MaxCompute 调用均不得占用 Session Service 的数据库事务。AI-Service 的工具执行也不得持有 Session Service 的数据库连接。

## 3. 内部 API 契约

内部接口只允许 Session Service 服务身份调用；部署在内网，推荐 mTLS。delegation JWT 代表具体用户在某个会话 / 轮次 / Run 上下文中的授权，两种身份同时验证，不能互相替代。

### 3.1 执行 Agent

\`POST /internal/v1/agent/execute\`

请求头：

| Header | 说明 |
|---|---|
| \`Authorization: Bearer <delegation_jwt>\` | Session Service 签发的用户委托 JWT |
| mTLS client certificate | 证明调用方是 Session Service |
| \`Idempotency-Key: <run_id>\` | 当前 Run Attempt 的幂等键 |
| \`X-Request-ID\` | 跨服务请求追踪 ID |
| \`Accept: application/x-ndjson\` | 请求 NDJSON 事件流 |

请求体：

\`\`\`json
{
  "run_id": "run-attempt-id",
  "conversation_id": "conversation-id",
  "turn_id": "turn-id",
  "message_id": "message-id",
  "query": "用户近30天支付金额的特征是否存在？",
  "history": [],
  "inputs": ["[M1] 用户近30天支付金额的特征是否存在？"],
  "locale": "zh-CN"
}
\`\`\`

身份字段不允许放在请求体中。用户 ID、租户 ID、角色和权限只从已验证 JWT claims 生成。请求中的 run / conversation / turn ID 必须与 JWT claims 完全一致。

响应为 \`application/x-ndjson\`，每行一个 JSON 对象：

\`\`\`json
{"type":"agent.started","run_id":"run-attempt-id","sequence":1}
{"type":"intent.detected","intent":"feature_consultation","sequence":2}
{"type":"tool.started","tool":"feature_catalog_search","sequence":3}
{"type":"tool.completed","tool":"feature_catalog_search","success":true,"sequence":4}
{"type":"answer.delta","content":"已找到一个候选特征。","sequence":5}
{"type":"agent.completed","result":{"answer":"...","citations":[]},"sequence":6}
\`\`\`

MVP 中的 \`answer.delta\` 可以先发送完整回答文本，不承诺 token 级实时生成。模型真正启用 stream 后再逐 token 发 delta。事件协议先固定，避免前端绑定模型厂商流式格式。

结果 Schema 复用当前 \`schemas.AssistantReply\` 的语义：

\`\`\`json
{
  "answer": "非空回答",
  "citations": [
    {
      "source_type": "document",
      "source_id": "source-id",
      "title": "来源标题",
      "doc_version": "version",
      "snippet": "证据片段",
      "url": "https://..."
    }
  ],
  "generated_by": "model"
}
\`\`\`

AI-Service 只返回本次工具 / 检索实际取得的 evidence。Session Service 仍执行最终结果校验：回答非空、引用来源属于本次结果、Run 仍处于可结算状态。不能因为远程服务返回成功就跳过当前的 \`AnswerService._validate\` 等价校验。

### 3.2 错误协议

| HTTP / event | 含义 | Session Service 处理 |
|---|---|---|
| 400 | 请求 Schema 错误 / ID 与 claims 不匹配 | 不重试，记录协议错误 |
| 401 | delegation JWT 无效或过期 | 重新签发一次；仍失败则终止 attempt |
| 403 | 服务身份 / 用户权限不足 | 不重试，记录权限拒绝 |
| 409 | 同一幂等键已有执行或请求冲突 | 按返回的执行状态恢复，不重复启动 |
| 429 | AI-Service 限流 | 退避重试 |
| 5xx / 连接中断 | 执行服务暂时失败 | 由现有 Run Attempt 重试机制接管 |
| \`agent.failed\` | Agent 内部失败 | 转成当前 Run 的失败原因 |
| \`agent.completed\` | 得到完整结果 | 校验并调用 \`RunService.finish\` |

MVP 工具全部只读、无外部副作用；断线重试可能重新执行 Agent，因此工具必须可重复执行。未来出现写操作时，必须单独引入审批和幂等执行记录，不能直接复用只读调用约定。

## 4. 前端 API 与 Session SSE Proxy

保留现有 API：
- \`POST /api/v1/chat/messages\`：继续返回 202 + conversation_id / turn_id / message_id / run_id；
- \`GET /api/v1/chat/turns/{turn_id}\`：继续查询轮次与回答；
- 现有会话、工单、飞书 API 不改变身份归属规则。

新增：

\`GET /api/v1/chat/turns/{turn_id}/events\`

请求：
- 用户登录 Token 仍由 Session Service 验证；
- \`Last-Event-ID\` 用于断线续传；
- Session Service 校验 turn 所属会话和当前用户权限，跨用户仍返回 404。

SSE 格式：

\`\`\`text
id: 17
event: tool_started
data: {"run_id":"run-attempt-id","tool":"feature_catalog_search"}

id: 18
event: tool_completed
data: {"run_id":"run-attempt-id","tool":"feature_catalog_search","success":true}

id: 19
event: answer_delta
data: {"text":"已找到一个候选特征。"}

id: 20
event: run_completed
data: {"turn_id":"turn-id","status":"COMPLETED"}
\`\`\`

建议新增 \`run_events\` 表，字段：
- \`id\`：全局事件 ID（字符串）；
- \`run_id\`：关联当前 Run Attempt；
- \`sequence\`：同一 run 内严格递增；
- \`event_type\`：事件类型；
- \`payload\`：脱敏 JSON；
- \`created_at\`：naive UTC。

约束：UNIQUE(run_id, sequence)，索引 (run_id, sequence)。事件写入与 Run 最终结算分开提交，不能在长模型调用事务中写事件。Session Service 的 SSE 端点按权限查询事件、按 sequence 回放、发送 heartbeat；终态后发送 \`run_completed\` / \`run_failed\` 并关闭连接。事件存储只保留必要进度与结果摘要，不持久化思维链、密钥或完整敏感工具参数。

Session Service 是唯一对浏览器暴露 SSE 的服务。第一版可用 PostgreSQL 事件表 + 短间隔轮询实现单实例 SSE，不引入 Redis Pub/Sub 或 MQ；后续多实例部署再增加事件通知机制。SSE 路由需设置 no-cache / no-buffering，并处理客户端断开取消订阅。

## 5. Delegation JWT 认证设计

### 5.1 两层身份

1. **服务身份**：mTLS 客户端证书证明请求来自 Session Service；网关或服务网格验证证书身份与 SAN。
2. **用户委托身份**：Session Service 为当前 run 签发短时 RS256 JWT；AI-Service 用固定 JWKS / 公钥验证。

禁止只验证其中一层。禁止信任客户端提交的 \`X-User-Id\`、\`X-Tenant-Id\`、\`X-Roles\` 或 \`X-Permissions\`。

Session Service 的生产用户认证仍需先接入公司 SSO。委托 JWT 的 claims 必须从已验证的 SSO 身份及服务端权限系统生成，而不是把未验证的请求头签名后转发。

### 5.2 Claims

建议：

| Claim | 说明 |
|---|---|
| \`iss\` | \`session-service\` |
| \`aud\` | \`ai-service\` |
| \`sub\` | Session Service 映射后的稳定内部 user_id |
| \`tenant_id\` | 用户所属租户 / 组织；当前数据模型未持久化 tenant，启用多租户隔离前须补数据模型和查询约束 |
| \`roles\` | 角色列表 |
| \`permissions\` | 本次执行允许的权限集合 |
| \`conversation_id\` / \`turn_id\` / \`run_id\` | 绑定本次执行资源，防止 token 跨 run 重放 |
| \`scope\` | 例如 \`agent:execute\` |
| \`jti\` | 唯一 token ID |
| \`iat\` / \`nbf\` / \`exp\` | 签发、生效、过期时间 |

TTL 建议 2–5 分钟，只用于建立执行请求；长任务不应要求模型持有或刷新 token。AI-Service 验证通过后建立内存中的不可变 principal；后续工具调用使用 principal，不把原 JWT 传给模型或工具。

### 5.3 Session Service 签发代码骨架

依赖建议：\`PyJWT[crypto]\`。私钥通过 Secret Manager / 只读挂载注入，不提交到仓库、不写入日志。

\`\`\`python
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import jwt


def issue_agent_delegation(
    *,
    private_key: str,
    kid: str,
    user_id: str,
    tenant_id: str,
    roles: list[str],
    permissions: list[str],
    conversation_id: str,
    turn_id: str,
    run_id: str,
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "iss": "session-service",
        "aud": "ai-service",
        "sub": user_id,
        "tenant_id": tenant_id,
        "roles": roles,
        "permissions": permissions,
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "run_id": run_id,
        "scope": "agent:execute",
        "jti": str(uuid4()),
        "iat": now,
        "nbf": now - timedelta(seconds=5),
        "exp": now + timedelta(minutes=3),
    }
    return jwt.encode(
        claims,
        private_key,
        algorithm="RS256",
        headers={"kid": kid, "typ": "JWT"},
    )
\`\`\`

上面是签发逻辑骨架，不是可直接上线的完整 SSO。正式实现还需密钥轮换、kid 管理、权限映射、时钟同步、审计和密钥加载失败时 fail-closed。若当前数据库没有 tenant / permission 权威来源，先明确其来源并限制为已确认的单租户权限，不要虚构 claims。

### 5.4 AI-Service 验证代码骨架

\`\`\`python
from dataclasses import dataclass
from typing import Annotated
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials


@dataclass(frozen=True)
class AgentPrincipal:
    user_id: str
    tenant_id: str
    roles: frozenset[str]
    permissions: frozenset[str]
    conversation_id: str
    turn_id: str
    run_id: str


bearer = HTTPBearer(auto_error=True)


async def get_agent_principal(
    credentials: Annotated[
        HTTPAuthorizationCredentials, Depends(bearer)
    ],
) -> AgentPrincipal:
    try:
        # public_key 必须来自受信任、带缓存和轮换策略的 JWKS resolver。
        claims = jwt.decode(
            credentials.credentials,
            key=await jwks_resolver.get_key(credentials.credentials),
            algorithms=["RS256"],
            issuer="session-service",
            audience="ai-service",
            options={"require": [
                "iss", "aud", "sub", "iat", "nbf", "exp", "jti",
                "tenant_id", "conversation_id", "turn_id", "run_id", "scope"
            ]},
            leeway=5,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="invalid delegation token") from exc

    if claims["scope"] != "agent:execute":
        raise HTTPException(status_code=403, detail="insufficient scope")

    return AgentPrincipal(
        user_id=claims["sub"],
        tenant_id=claims["tenant_id"],
        roles=frozenset(claims.get("roles", [])),
        permissions=frozenset(claims.get("permissions", [])),
        conversation_id=claims["conversation_id"],
        turn_id=claims["turn_id"],
        run_id=claims["run_id"],
    )
\`\`\`

\`jwks_resolver\` 是异步公钥解析器的接口占位，必须校验固定 issuer 的 JWKS 地址、缓存公钥并按 kid 轮换；不得按 JWT header 中的任意 \`jku\` / \`x5u\` 地址下载密钥。示例代码只展示验证边界，需补齐真实 resolver 和单测后才能合并。

执行端还需校验请求体中的 \`run_id\` / \`turn_id\` / \`conversation_id\` 与 principal 完全相同。服务身份 mTLS 应在 ingress / service mesh 层强制验证；若暂时没有 service mesh，则使用独立的短期 client-credentials token，不复用用户 delegation token。

### 5.5 授权与密钥规则

- Tool Executor 每次执行前检查 \`required_permissions\`；资源级检查还要校验用户是否能访问指定 feature / project / table。
- 第一版仅开放知识检索、特征目录读取、业务查询和 MaxCompute 元数据 / SQL 读取。
- MaxCompute 使用独立只读服务身份，限制 project、table、字段、扫描量和超时；Agent 不接触 AccessKey。
- LLM API Key、数据库凭证和服务私钥仅从 Secret Manager / 环境注入；不进入 prompt、tool schema、checkpoint、event payload 或日志。
- Prompt injection 不能改变权限；检索文档与工具输出都是不可信数据。
- \`dev_header\` / \`disabled\` 只能在本地开发配置启用，公网 / 测试 / 生产环境启动校验必须拒绝这两种模式。

## 6. Agent 与工具设计

### 6.1 单 Agent + 有界循环

MVP 采用一个 Agent Runtime + 确定性业务 Workflow，不先引入 Multi-Agent。

执行阶段：
1. intent：识别咨询、特征查询、特征缺口 / 新特征需求、权限 / 故障等意图；
2. planner：选择直接回答、澄清或调用工具；
3. tool executor：Schema 校验、权限检查、超时和审计；
4. verifier：核对工具证据与用户问题；
5. reflection：只允许有限次补充检索 / 校验，不输出内部思维链；
6. finalizer：返回回答、引用、证据与状态。

初始限制建议：最多 6 次工具调用、最多 8 次规划迭代、单次执行总超时 90 秒；具体值通过压测调整。工具失败按错误类型处理，不允许 Agent 无限重试。

### 6.2 首批工具

| Tool | 输入 | 权限 | MVP |
|---|---|---|---|
| \`knowledge_search\` | query / source filters / top_k | \`knowledge:search\` | 接入数据源后启用 |
| \`feature_catalog_search\` | entity / feature keywords / filters | \`feature:read\` | 优先 |
| \`feature_detail_get\` | feature_id | \`feature:read\` | 优先 |
| \`business_api_query\` | allowlisted API + typed args | 业务域权限 | 后续 |
| \`maxcompute_table_schema\` | project / table | \`maxcompute:metadata:read\` | 后续只读 |
| \`maxcompute_sql_definition\` | task / feature id | \`maxcompute:sql:read\` | 后续只读 |
| \`feature_requirement_draft\` | FeatureRequirement | \`feature:requirement:create\` | 只生成草案 |
| \`feature_publish\` | approved requirement id | 独立审批 | MVP 禁止 |

每个 Tool 声明 JSON Schema、required permissions、risk level、timeout、最大结果量、审计字段。模型只选择注册工具，执行器拒绝未注册工具、额外参数和越权资源。

### 6.3 特征业务 Workflow

将用户自然语言解析为结构化 \`FeatureRequirement\`：
- entity / subject；
- business_definition；
- feature_name（可选）；
- time_window；
- aggregation；
- filters；
- granularity；
- freshness；
- expected_data_type。

匹配不能只看特征名称。至少比较实体、统计粒度、时间窗口、聚合、过滤条件、去重规则、空值语义和数据新鲜度。

候选特征匹配后再取定义、来源表和生产 SQL。SQL 通过 AST Parser（可评估 SQLGlot）提取 SELECT、JOIN、WHERE、GROUP BY、窗口与聚合；规则代码给出结构事实，LLM 只辅助解释语义。输出 \`match / partial_match / no_match / insufficient_evidence\` 与逐项 evidence。新特征只生成需求草案，不自动建表、发布或修改生产任务。

## 7. 项目目录与依赖

建议新建独立目录 / 独立部署单元 \`ai_service/\`，但保留当前 \`feature_assistant/\` 的目录边界与代码风格。不要把 AI-Service 代码塞进当前 Session Service 的 \`services/\`。

\`\`\`text
ai-service/
├── pyproject.toml
├── Dockerfile
├── .env.example
├── app/
│   ├── main.py
│   ├── api/internal/agent.py
│   ├── core/config.py
│   ├── security/delegation.py
│   ├── security/service_identity.py
│   ├── agent/runtime.py
│   ├── agent/loop.py
│   ├── agent/planner.py
│   ├── agent/verifier.py
│   ├── agent/state.py
│   ├── tools/registry.py
│   ├── tools/executor.py
│   ├── tools/knowledge/
│   ├── tools/feature/
│   ├── tools/maxcompute/
│   ├── workflows/feature_consultation.py
│   ├── domain/feature/requirement.py
│   ├── domain/feature/matcher.py
│   └── integrations/llm/
└── tests/
    ├── unit/
    ├── security/
    └── contract/
\`\`\`

Session Service 现有目录仅增加：
- \`feature_assistant/infrastructure/agent_client.py\`：内部 HTTP / mTLS / NDJSON 客户端；
- \`feature_assistant/services/delegation.py\`：短时 delegation JWT 签发；
- \`feature_assistant/models/run_event.py\`：运行事件模型；
- \`feature_assistant/routers/chat.py\`：新增受权限保护的 SSE endpoint；
- \`feature_assistant/worker/run_worker.py\`：将本地 AnswerService 注入替换为远程 Agent Client，并持久化事件；
- \`migrations/versions/\`：新增 run_events 表迁移；
- \`tests/security\`、\`tests/integration\`：认证、代理、重试和事件回放测试。

技术建议：
- 沿用 FastAPI / Pydantic v2 / httpx / pytest / ruff；
- Session Service 继续沿用 SQLAlchemy 2 async / PostgreSQL / Alembic；
- AI-Service 第一版可不需要自己的数据库；
- 使用 \`PyJWT[crypto]\`（RS256）或等价维护良好的 JWT 库；增加依赖前同步 requirements 与 lock；
- Agent Runtime 先封装自有 Protocol。可用简单 Python loop 起步；只有需要持久化图状态 / 人工中断时再引入 LangGraph。
- 不增加 MQ、多智能体框架、独立向量数据库或第二套会话模型。

## 8. 配置建议

Session Service：
- \`AUTH_MODE=oidc_jwt\`（替换 dev_header；只在本地 profile 保留 dev_header）；
- \`SSO_ISSUER\`、\`SSO_AUDIENCE\`、\`SSO_JWKS_URL\`；
- \`DELEGATION_PRIVATE_KEY_FILE\`、\`DELEGATION_KID\`；
- \`AI_SERVICE_BASE_URL\`、\`AI_SERVICE_TIMEOUT_SECONDS\`；
- \`AI_SERVICE_MTLS_CERT_FILE\`、\`AI_SERVICE_MTLS_KEY_FILE\`、\`AI_SERVICE_CA_FILE\`；
- \`AI_DELEGATION_TTL_SECONDS=180\`。

AI-Service：
- \`DELEGATION_ISSUER=session-service\`；
- \`DELEGATION_AUDIENCE=ai-service\`；
- \`DELEGATION_JWKS_URL\`（固定配置）；
- \`SESSION_SERVICE_CLIENT_ID=session-service\`（mTLS SAN / service identity 映射）；
- \`AGENT_MAX_ITERATIONS=8\`、\`AGENT_MAX_TOOL_CALLS=6\`、\`AGENT_TIMEOUT_SECONDS=90\`；
- 各 LLM / Knowledge / Feature / MaxCompute provider 配置走 Secret Manager 或运行环境注入。

启动时校验：生产环境禁止 dev auth；缺失密钥、issuer、audience、JWKS 或 mTLS 配置时 fail closed。示例 env 只放变量名和无效占位，不放任何真实 secret。

## 9. 数据与事件

现有会话表保持不变。为 SSE 增加 \`run_events\`：
- 每个事件属于某个 run attempt，而不是 conversation；
- sequence 由 Session Service 原子分配；
- 事件 payload 做字段白名单和脱敏；
- 对每个 run 记录 agent started、intent、tool started/completed、answer delta、terminal；
- 事件只存运行进度、结构化结果和引用摘要，不存 prompt 中的密钥、完整私有文档或隐藏思维链；
- 事件保留期由后续运维策略配置；过期事件删除不影响 messages / runs / citations。

第一版可以通过数据库轮询向 SSE 客户端推送事件。不能在 HTTP 请求生命周期里持有长数据库事务；每次读取使用短 session。若需要并发客户端较多，再引入 Redis Pub/Sub 作为通知层，数据库仍是事件事实源。

## 10. 第一版开发任务与验收标准

按依赖顺序交付，先打通一条端到端链路，不要同时实现所有业务工具。

### P0：认证与服务间契约
1. 明确 SSO issuer、audience、JWKS 地址、用户 ID 映射、tenant / permissions 的权威来源。
2. 将当前 \`services/auth.py\` 的开发占位替换为可配置的生产 JWT 验证；本地 dev_header 仅允许显式 local profile。
3. 新增 delegation JWT 签发服务，claims 绑定 user / tenant / conversation / turn / run / scope。
4. 配置 Session → AI mTLS；AI 端验证 mTLS service identity + delegation JWT。
5. 加入认证安全测试：签名错误、错误 issuer / audience、过期、未生效、缺少 claims、scope 不符、资源 ID 不一致、kid 轮换、dev 模式生产启动拒绝。

验收：伪造 X-User-Id 无法冒充用户；无 delegation 或无服务身份均拒绝；Token 不能跨 run / conversation 重用。

### P1：AI-Service 最小执行器
1. 新建独立 FastAPI 应用与 Dockerfile。
2. 实现 \`POST /internal/v1/agent/execute\`、Pydantic request / result schema、NDJSON event writer。
3. 实现 Agent Runtime Protocol + bounded loop；先提供 deterministic placeholder planner / tool，后接模型。
4. 实现 Tool Registry / Executor、参数 Schema 校验、permission 检查、超时和结果脱敏。
5. 实现一个最小 \`feature_catalog_search\` fake adapter 测试替身；不把 fake 数据标成真实生产数据。

验收：无权限工具调用 403；未知工具拒绝；迭代和工具次数上限有效；NDJSON 顺序与终态正确；取消和超时能结束执行。

### P2：接入现有 Run Worker
1. 新增 \`AgentExecutionClient\`，使用 mTLS 和 delegation JWT。
2. 替换 \`build_answer_service\` 注入点；保持 \`RunWorker\` 领取、租约、重试和 \`RunService.finish\` 的事务边界。
3. 将 AI 事件写入 \`run_events\`；为同一 run 的 sequence 做原子递增。
4. 连接断开 / 429 / 5xx 交给现有 attempt retry；401 只重新签发一次；403 不重试。
5. 确保 turn 已 SUPERSEDED / CANCELLED 时，迟到结果仍被当前 finish 逻辑丢弃。

验收：端到端问答成功；AI-Service 不可用时产生新的 attempt；历史 attempt 不覆盖；事务不跨网络调用；同会话仍串行。

### P3：SSE Proxy
1. 新增 \`GET /api/v1/chat/turns/{turn_id}/events\`；
2. 按当前用户验证 turn / conversation 归属；
3. 实现事件回放、Last-Event-ID、heartbeat、断线重连；
4. SSE 事件来自 Session Service 持久化事件，不直连 AI-Service；
5. 不泄露 tool args 中的敏感字段和内部思维链。

验收：浏览器只访问 Session Service；跨用户读取返回 404；断线后从 Last-Event-ID 继续；run 终态后 SSE 正常关闭。

### P4：首个真实领域工具
1. 与特征目录服务确认查询 API、字段定义和访问控制；
2. 实现 feature_catalog_search / feature_detail_get；
3. 定义 FeatureRequirement 和 match result；
4. 以固定测试样例验证实体、时间窗口、聚合、过滤和粒度的匹配 / 不匹配；
5. 知识库和 MaxCompute 接口在权限、审计和只读策略明确后再接入。

验收：每个匹配结论带来源和字段证据；证据不足返回 insufficient_evidence；新增特征只生成草案，不执行发布。

## 11. 风险与明确不做

- **不把 Session Service 的 worker 拆成分布式调度系统**：现有规范明确单实例、进程内 worker；先保持。
- **不让 AI-Service 自己维护会话**：会造成双写、状态漂移和跨服务一致性问题。
- **不把 Session JWT 原样转发给 AI**：由 Session Service 签发 audience 限定的短期 delegation JWT。
- **不把权限放在 Prompt 中**：权限由服务端 Tool Executor 强制执行。
- **不开放任意 SQL 执行**：先只读元数据、血缘和经过 allowlist 的查询。
- **不让模型自动发布新特征**：必须经过用户确认和独立审批。
- **不在 MVP 引入 Multi-Agent / MQ / 向量数据库**：先验证真实检索和特征目录工具能带来业务价值。

## 12. 待业务方确认

以下信息当前仓库无法推断，开发前必须确认：
1. 公司 SSO 的 issuer、audience、JWKS / 公钥获取方式，以及 user_id 如何映射到当前 \`owner_user_id\`；
2. tenant_id、roles、permissions 的权威来源和租户边界；当前模型以 user_id 做资源归属，尚无 tenant_id 列；
3. 部署环境是否支持 mTLS / service mesh；若不支持，确定 OAuth2 client credentials 的 issuer 与 token endpoint；
4. 特征目录、知识库、MaxCompute 元数据 / SQL 任务分别由哪个 API 提供；
5. Agent 的模型供应商、允许传输的数据等级、数据出境与脱敏要求。

**设计冻结建议：** 先冻结服务边界、内部执行 API、delegation claims 和事件协议；SSO / tenant 权限来源未确认前，不进入生产认证实现；真实工具接口未确认前，只完成工具框架和 contract tests。
