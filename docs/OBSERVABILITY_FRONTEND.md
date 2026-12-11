# 可观测前端设计

> 状态：设计已评审待开发（2026-12-08）。
> **2026-12-11 校正：本文引用的资产与事件名锚定的是 R7 整体重写之前的代码——
> `ai_service/contracts/agent.py` `AgentEventType`（9 类）与 `ai_service/metrics.py` 均已不存在。
> 现行事件真源是 `ai_service/contracts/event.py` 的 `EventType`（8 类）：
> `UNDERSTANDING_FINISHED` / `PLAN_CREATED` / `TOOL_STARTED` / `TOOL_FINISHED` /
> `MODEL_CALL_FINISHED` / `VERIFICATION_FINISHED` / `RENDER_FINISHED` / `RUN_SETTLED`；
> 指标在 `ai_service/observability/metrics.py`。§3 流水线节点表中的
> `PHASE_CHANGED` / `CLAIM_VERIFIED` / `VALIDATION_FINISHED` / `RAG_RETRIEVAL_FINISHED` /
> `EXECUTION_FINISHED` / `EXECUTION_FAILED` 全部需要按现行事件重映射后再实施。**
> 目标：提供两个页面——**用户会话页**与**可观测流水线页**；一条消息发出后能看到每个节点的状态
> （卡点/完成/失败）与原因，并可据此统计指标。
> 口径基准：`docs/DESIGN.md` §13；诊断数据来自 `RunDiagnosticsService`。

## 1. 现状可复用资产

| 资产 | 位置 | 说明 |
| --- | --- | --- |
| run 诊断服务 | `feature_assistant/services/run_diagnostics.py` | `get_by_run` / `get_by_trace`，返回 runs + events + validations + claims + answer |
| 诊断响应模型 | `feature_assistant/schemas/diagnostics.py` | `RunDiagnosticsResponse`（turns/runs）、`DiagnosticEvent`、`DiagnosticValidation`、`DiagnosticClaim` |
| 事件类型 | `ai_service/contracts/agent.py` `AgentEventType` | 9 类：PHASE_CHANGED / TOOL_* / CLAIM_VERIFIED / VALIDATION_FINISHED / MODEL_CALL_FINISHED / RAG_RETRIEVAL_FINISHED / EXECUTION_FINISHED / EXECUTION_FAILED |
| 内部诊断端点 | `routers/internal_agent.py` `GET /diagnostics` | 内部 token 保护，前端不可直接用 |
| 公开追溯端点 | `routers/chat.py` `GET /api/v1/chat/traces/{message_id}` | 用户归属校验 |
| 指标 | `common/metrics.py`、`ai_service/metrics.py` | `/metrics` Prometheus 导出 |

缺口：诊断数据只有内部端点；没有「节点化」的流水线视图；没有面向用户的统计聚合。

## 2. 页面与接口总览

```mermaid
flowchart LR
    subgraph P1["页面 1：会话页"]
        U1[会话列表] --> U2[消息流]
        U2 --> U3[发送提问]
        U3 --> U4[轮询回答/澄清候选]
    end
    subgraph P2["页面 2：可观测页"]
        V1[选择消息/轮次] --> V2[流水线节点视图]
        V2 --> V3[节点详情与原因]
        V2 --> V4[指标统计]
    end
    P1 -->|trace_id / turn_id| P2
    U4 --> A1[POST /api/v1/chat/messages]
    U4 --> A2[GET /api/v1/chat/turns/{id}]
    V2 --> A3[GET /api/v1/observability/turns/{id}/pipeline]
    V4 --> A4[GET /api/v1/observability/metrics/summary]
    style P1 fill:#c8e6c9,color:#1a5e20
    style P2 fill:#bbdefb,color:#0d47a1
    style A3 fill:#fff3e0,color:#e65100
    style A4 fill:#fff3e0,color:#e65100
```

## 3. 页面 1：用户会话页

### 3.1 功能

- 登录：输入 Bearer token；非生产可用 `POST /api/v1/auth/token` 换取（`JWT_ISSUE_ENABLED=true`）。
- 会话列表：`GET /api/v1/chat/conversations`，按 `last_active_at` 排序，显示状态与最后活跃时间。
- 消息流：`GET /api/v1/chat/conversations/{id}`，展示用户消息、合并后的轮次问题、AI 回答、引用列表。
- 发送：web 渠道 `POST /api/v1/chat/messages`；连续发送时展示 latest-wins 作废旧轮次。
- 轮询：`GET /api/v1/chat/turns/{turn_id}` 直到终态；展示 `outcome_type`、澄清问题与候选。
- 候选选择：把 `selection_token` 作为 `feature_selection` 提交。
- 每条 AI 回答提供「查看链路」入口，跳到可观测页。

### 3.2 约束

- 只用 web 渠道；**不触发飞书**（评测与粘性合并走 `docs/EVAL_SYSTEM.md` 的内部通道）。
- 不展示 token、密钥、完整 prompt；引用展示沿用服务端净化后的 citation。

## 4. 页面 2：可观测流水线页

### 4.1 节点定义

一条消息的生命周期拆成 11 个节点，前端按顺序渲染：

| # | 节点 | 数据来源 | 状态判定 |
| --- | --- | --- | --- |
| 1 | 接收与幂等 | 入站 message（`external_message_id`/`client_request_id`） | 落库成功=ok；重复=skipped(幂等) |
| 2 | 会话解析 | conversation（复用/新建/owner 校验/CLOSED） | 409/404=failed + reason |
| 3 | 轮次 | turn（COLLECTING 合并 / 立即提交 / supersede） | `message_count>1` 标合并；作废标 superseded |
| 4 | run 领取 | run（attempt、租约、`available_at`） | 未领取=pending；租约过期=blocked |
| 5 | 意图 | `PHASE_CHANGED` + intent（aspects、`feature_ref`、`ref_source`） | 澄清=blocked |
| 6 | 目录工具 | `TOOL_STARTED/FINISHED`（`query_feature`） | EMPTY/错误码区分；覆盖不足=blocked |
| 7 | RAG 检索 | `RAG_RETRIEVAL_FINISHED`（disposition、过滤数、coverage） | 无命中=blocked；过滤=ok + 明细 |
| 8 | 模型 | `MODEL_CALL_FINISHED`（status、耗时、token、repair） | ERROR/DEADLINE=failed；INVALID_OUTPUT=blocked |
| 9 | claim 校验 | `CLAIM_VERIFIED` / `VALIDATION_FINISHED`（逐条结果、错误码） | FAIL=blocked + 错误码；REPAIRED=ok(修复) |
| 10 | 渲染与落库 | answer message、citations、claims | 无 answer=skipped |
| 11 | 投递与结算 | outbound 状态、run/turn 终态、`EXECUTION_FINISHED/FAILED` | `eval:` 会话=skipped；失败=failed + reason |

### 4.2 节点状态枚举

`pending`（未到）/ `running`（进行中）/ `ok` / `blocked`（被拦截或无结果，带 `reason_code`）/
`failed`（异常，带 `reason_code` 与 `detail`）/ `skipped`（未执行，说明原因）。

前端必须显式显示 `reason_code`，不允许只显示「失败」。

### 4.3 接口

```text
GET /api/v1/observability/turns/{turn_id}/pipeline
Authorization: Bearer <用户 JWT>
→ {
  "turn": {"turn_id", "conversation_id", "status", "merged_question", "message_count", "created_at"},
  "messages": [{"message_id", "direction", "content", "created_at"}],
  "nodes": [
    {"key": "intent", "title": "意图识别", "status": "ok",
     "started_at": "...", "finished_at": "...", "duration_ms": 12,
     "reason_code": null, "detail": {"aspects": ["definition"], "feature_ref": "user_gender", "ref_source": "history"},
     "events": [{"event_id", "event_type", "occurred_at", "payload"}]}
  ],
  "runs": [{"run_id", "attempt_no", "status", "outcome_type", "last_error", "model", "repair_count"}],
  "answer": {"message_id", "text", "citations": [...]},
  "truncated": false
}
```

```text
GET /api/v1/observability/metrics/summary?from=...&to=...&group_by=node|reason
→ {"total_turns", "by_node": {"intent": {"ok": 0, "blocked": 0, "failed": 0, "p50_ms": 0, "p95_ms": 0}},
   "top_reasons": [{"reason_code": "NO_EVIDENCE", "count": 0}], "e2e": {"p50": 0, "p95": 0}}
```

- 权限：JWT + 会话 owner 校验（复用 `is_conversation_owner`）；不提供跨用户查询。
- 脱敏：沿用 `RunDiagnosticsService` 的 selection token 掩码；不返回 token、密钥、完整 prompt。
- 截断：沿用 `events_truncated` / `claims_truncated` 标记，前端提示「已截断」。

### 4.4 节点映射实现

新增 `feature_assistant/services/pipeline_view.py`：

1. 读 turn + messages + runs + run_events（复用 `RunDiagnosticsService` 的取数）。
2. 按 §4.1 顺序生成节点骨架（默认 `pending`）。
3. 逐事件填充：匹配 `event_type` 与 `payload` 关键字段（如 `tool_name`、`result`、`error_code`、`disposition`）。
4. 无对应事件但下游有事件 → `skipped`（如未调用目录）。
5. run 终态失败 → 最后一个 `running` 节点置 `failed`，`reason_code` 取 `diagnostics.error_code` 或 `last_error` 的稳定码。
6. 耗时：节点内首末事件时间差；无事件时用 run/turn 时间戳兜底。

### 4.5 指标统计

- 节点级：成功率、blocked 率、failed 率、耗时 P50/P95（样本不足时只报 P50）。
- 原因分布：`reason_code` Top N，用于定位卡点。
- 端到端：`ask` → answer 的 P50/P95（与评测口径一致）。
- 数据源：短期用 pipeline 聚合（按 turn 实时计算）；长期接 Prometheus `/metrics`（含新增 histogram）。

## 5. 前端技术栈（已裁决：A）

| 方案 | 结论 |
| --- | --- |
| **A. FastAPI 静态托管 + 原生 ES Module + 轻量 CSS** | **采用**：无构建链、部署包不变、仓库当前无前端工程 |
| B. Vue 3 + Vite | 暂不采用；页面增多后再评估迁移 |
| C. React + Vite | 暂不采用；同上 |

- 静态资源放 `feature_assistant/web/`，由 Session 服务以 `StaticFiles` 挂到 `/app/`，与 API 同源。
- 不引入 Node 构建、不加打包步骤；页面用原生 `fetch` 调 API。
- 评测运行位置已裁决为自托管 runner，可观测页与其共用同一部署环境。

## 6. 安全与边界

- 前端只访问用户 JWT 端点；内部 token 端点（`/api/v1/internal/*`）不暴露给浏览器。
- 可观测页不展示完整 prompt/模型原始响应；引用与诊断沿用服务端净化结果。
- 静态资源目录与 API 同源部署，避免 CORS 与 token 泄露。
- 可观测页查询必须带 owner 校验，越权返回 404（与现有会话接口一致）。

## 7. 开发顺序

1. `pipeline_view.py` 节点映射 + 单测（覆盖 11 节点与四类状态）
2. `GET /api/v1/observability/turns/{turn_id}/pipeline` + 权限与脱敏测试
3. 会话页（列表/消息流/发送/轮询/候选选择）
4. 可观测页（流水线渲染、节点详情、原因展示）
5. `GET /api/v1/observability/metrics/summary` + 统计卡片
6. 与评测指标对齐（Recall/引用/无依据/P95 同源）

## 8. 待确认

1. **可观测页权限**：仅会话 owner，还是需要值班/管理员跨会话视角（涉及新角色与 ACL）。
2. **数据保留**：pipeline 明细保留多久用于趋势（依赖 run_events 生命周期）。
3. **是否需要实时推送**：轮询（简单）还是 SSE（更及时但需新增端点）。
