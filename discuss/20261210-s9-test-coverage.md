# S9：测试补齐（跨服务协议、runtime 验收与 S7 回归）

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §13（验收标准）、§9（Runtime）；
> 任务卡：[20261210-task-card-s9-test-coverage.md](20261210-task-card-s9-test-coverage.md)。
> 结论：**T1–T3 全部完成，新增 3 个测试文件 / 34 例**；未改生产代码、未放宽既有断言、未删除既有测试；未发现生产缺陷。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `b067c84abfba0ea6e94e19b5dafa587ecaaa09f6` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `547 passed, 2 warnings in 33.91s` |

卡内 §6 两项均采用推荐项：**A 用 `httpx.MockTransport`**；**A 测试暴露缺陷即停手另开卡**（本次未命中）。

## 2. 新增测试文件与用例

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `tests/test_cross_service_protocol.py` | 22 | `HttpEventSink`、`HttpLeaseChecker`、`SharedHttpClients` |
| `tests/test_runtime_acceptance.py` | 10 | 理解/工具降级、§13.3、预算与 deadline |
| `tests/test_runtime_regressions.py` | 2 | S7 引用标记回归（runtime 层） |

### T1 跨服务协议

`HttpEventSink`：

- NDJSON 逐行上报：`content-type: application/x-ndjson`、Bearer、每行一个 `Event`、`event_id/client_seq` 正确；
- durable ack：200 必须返回与事件数一致的 NDJSON ack；数量不匹配、`accepted=false` 均 `EventSinkFailure`；
- 重试策略：4xx 不重试（1 次调用）；5xx / 超时按 `max_attempts=3` 重试后失败；重试发送的 `event_id` 与 `client_seq` 不变（幂等键保持）；
- 部分 ack：500 返回 `{"acks":[...]}` 时保留已确认 ack，仅对剩余事件重试；全部确认时不再重试；
- 序号与幂等：`EventEmitter` 每次 emit 递增 `client_seq`（1、2）、`event_id` 唯一、ack `seq` 对应；sink 抛非 `EventSinkFailure` 异常被包装为 `EventSinkFailure`。

`HttpLeaseChecker`：

- 有效租约：200 + `active=true` 返回 `available/active` 与归属字段，请求路径与 Bearer 正确；
- 失效：404 → `available=True, active=False, run_id` 回显；200 `active=false` → 可确认但未激活；
- 不可确认：5xx、坏 JSON、缺 `active` 字段、超时 → `available=False, reason=LEASE_CHECK_UNAVAILABLE`；
- 注入 client 不被适配器关闭。

`SharedHttpClients`：

- 四个 client 的 `trust_env` 边界：model / rag / catalog 分别取各自配置，internal 保持默认 `True`；
- `close()` 统一释放四个 client，且可重复调用；
- 单个 `aclose` 抛错时仍释放其余 client，并把首个异常抛给调用方。

### T2 链路与验收标准

- 理解层失败（超时 / 非法 JSON / 禁止内容）→ `SETTLED` + `DEGRADED(UNDERSTANDING_UNAVAILABLE)`，`draft=None`、`evidence=[]`、渲染为固定降级文案；**无未捕获异常**；RAG 与生成均零调用；事件含 `UNDERSTANDING_FINISHED` / `RUN_SETTLED`，不含 `PLAN_CREATED`。
- 工具 `FAILED` / `DENIED` / `TIMEOUT` → `DEGRADED`（`RAG_UPSTREAM_UNAVAILABLE` / `RAG_DENIED` / `RAG_TIMEOUT`），生成层零调用。
- §13.3：`resolved_query` 只进入 RAG 检索 `query`；生成 prompt 的 `当前问题` 仍是原始 `question`；`request.question` 运行前后不变。
- 预算：生成层非法输出固定 repair 1 次（生成调用恰好 2 次，`MODEL_CALL_FINISHED.payload` 为 `attempts=2, repairs=1`）后 `DEGRADED(MODEL_INVALID_OUTPUT)`；2 步计划（catalog+rag）在 `max_tool_calls=2` 下正常执行，`RuntimeBudget(max_tool_calls=1)` 直接 `ValueError`；deadline 在理解后、生成前耗尽 → `DEGRADED(DEADLINE_EXCEEDED)`，已发生的理解/工具保留、生成零调用。

### T3 S7 回归

- runtime 层：模型 claim 写 `[S9]` → 生成层 repair 后仍失败 → `DEGRADED(MODEL_INVALID_OUTPUT)`，最终文本不含 `[S9]`/`[S1]`；
- runtime 层：合法 claim → 最终文本恰为 `"... [S1]"`，`[S` 只出现 1 次；
- 其余 S7 回归（绕过生成层的 renderer 剥离、`Evidence.title` 双路径、`agent_sop_inconsistent` 指标）已由 `tests/test_hard_constraints_and_contract.py` 的 13 个测试函数（19 例）锁定，本卡全量运行通过，未重复新增。

## 3. 缺陷与观察

- **未发现生产代码缺陷**；本次未触发「停手另开卡」。
- 观察（非缺陷，未改代码）：
  1. `AgentRuntime` 的 `TOOL_BUDGET_EXHAUSTED` 分支在当前契约下不可达——`ExecutionPlan.steps` 上限为 2，`RuntimeBudget.max_tool_calls` 下限为 2，故 `len(plan.steps) > max_tool_calls` 恒不成立；属防御性分支，若未来放宽步数上限需补用例。
  2. `HttpEventSink` 在未注入 client 时每次重试新建 `AsyncClient`（既有行为，本卡不改）；已通过注入 client 的用例覆盖重试语义。
  3. `SharedHttpClients` 的 lifespan 装配（`app.py` 创建并在 `yield` 后 `close()`）只读核对；测试直接验证 `close()` 契约，未启动 FastAPI 进程（避免全局 settings 与环境耦合）。

## 4. 测试与门禁

- 全量 `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`；
- 全量 `pytest -q`：`581 passed, 2 warnings in 33.60s`（基线 547 + 34 例）；
- 生产代码零改动：`git status --porcelain ai_service feature_assistant datasets docs` 无输出。

新增文件 SHA256（实测）：

| 文件 | SHA256 |
| --- | --- |
| `tests/test_cross_service_protocol.py` | `70e7bb8c69f213f4d0af766faaa302eff1f28e9c431de3cd78e2a0f98f070d91` |
| `tests/test_runtime_acceptance.py` | `5deaafb440783fe789bb6156ff15ee0204bbafc5fd65bbc8a893ae59d350a159` |
| `tests/test_runtime_regressions.py` | `79bdbaf7170427309a29673a7d1421c474a0ca2b5aed5bc7abd086100b218191` |

## 5. 卡间交接

1. **新基线**：`581 passed`；ruff 全绿；生产代码哈希不变。
2. **接口/契约变化**：零。
3. **待裁定/后续**：
   - `TOOL_BUDGET_EXHAUSTED` 为不可达防御分支，是否删除归 S8 类清理卡（本卡不改代码）；
   - S10 文档同步仍需处理 S8 列出的过期条目（`RETRIEVAL_FINISHED`、两个 histogram、`sop_mode` 描述、CODE_GUIDE 任务卡状态行）；
   - §13.6「回滚路径（回退部署版本）可执行」当前无应用内开关，属部署流程，未自动化（沿用任务卡 §2 记录）。
