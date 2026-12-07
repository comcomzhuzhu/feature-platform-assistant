# Agent Run 可观测性 - Independent Review

- [x] CP-R1: 诊断 API 鉴权、参数与跨 attempt 查询正确
  - **Type**: `rule`
  - **Covers**: AC-1、AC-2、TR-5.1～5.4、TR-RV-2/4/5/6、TR-RV2-2
  - **Evidence**: R4 评分 5/5；跨 trace/turn、历史 turn_id、400/401/404、逐 run 截断和只读/SQL 加载测试均通过。
- [x] CP-R2: 校验、模型与 RAG 事件真实反映执行过程且不破坏主链路
  - **Type**: `rule`
  - **Covers**: AC-3、AC-4、AC-5、TR-1～4、TR-RV-1/3/7、TR-RV2-1、TR-RV3-1/2
  - **Evidence**: R4 评分 5/5；FAIL/REPAIRED/DEGRADED、usage、RAG 过滤、超长 ID/循环 payload 预算均有代码和测试证据。
- [x] CP-R3: trace 上下文、隐私、只读边界与无迁移约束成立
  - **Type**: `rule`
  - **Covers**: AC-6、NFR-1～NFR-6
  - **Evidence**: R4 评分 5/5；四个 trace header、内部 token、citation 摘要、统一 payload 裁剪；无本轮迁移或依赖变更。
- [x] CP-R4: 文档、实测结论与回归证据一致
  - **Type**: `rule`
  - **Covers**: AC-7、TR-6.1～6.3
  - **Evidence**: R4 评分 4/5；最终 160 passed、Ruff passed；完整 pytest 357 个 Alembic setup errors 和真实 E2E 未验证均已披露。
- [x] CP-U1: 一次查询的排障信息完整性
  - **Type**: `rubric`
  - **Covers**: TR-6.4
  - **Scale**: 1-5
  - **Anchors**: 1 = 仍需直接查多张表且无法定位校验失败；3 = API 能还原主要事件和引用但缺少部分上下文；5 = 一次查询即可定位 attempt、阶段、失败码、repair、模型/RAG 摘要及 claim—evidence
  - **Pass Threshold**: >= 4
  - **Evidence**: R4 评分 4/5；常规数据可一次定位完整链路，扣分点为无前端、跨 run 搜索和聚合指标（本期非目标）。

## Review History

### Review R1

- **Result**: `fail`
- **Evidence**: 独立只读评审实际运行指定 10 个测试文件，149 passed；Ruff passed。通过内联脚本/SQL 复现 7 项 finding。
- **Findings**:
  - RV-1 `actionable` high：模型 repair budget 耗尽、第二次 build 返回 None 时误发 REPAIRED。
  - RV-2 `actionable` medium：repair_count 只数 REPAIRED，漏掉最终失败的 repair。
  - RV-3 `actionable` high：70,000 字符 upstream trace_id 可产生超 64 KiB 事件并触发 EventSinkFailure。
  - RV-4 `actionable` medium：run 查询限当前 turn；trace 先限 run 再组装 turn，跨 turn/截断口径不严谨。
  - RV-5 `actionable` medium：超长 query 在手动鉴权前被 FastAPI 422 拒绝。
  - RV-6 `actionable` medium：Turn/Run selectin 关系额外加载无关消息与 citation 全文。
  - RV-7 `actionable` low：RAG 超量分支 returned/filtered/upstream 数量口径不一致。
- **Route**: 已在 `tasks.md` 建立 RV-1～RV-7，全部修复并补回归；进入 R2。

### Review R2

- **Result**: `fail`
- **Evidence**: 新评审者实跑 155 passed、Ruff passed；确认 RV-1/2/4/5/6/7 闭合，RV-3 仅部分修复。
- **Findings**:
  - RV2-1 `actionable` high：70,000 字符 evidence id 仍生成约 70 KiB 事件；RAG 大候选/coverage 组合也可能超过 64 KiB。仅截断 upstream_trace/model 不足。
  - RV2-2 `actionable` medium：事件/claim 全局 LIMIT 可能漏掉单 run 尾部，且 `truncated=false`。
  - 文档中“当前 turn 全部 attempt”和“达到上限即 truncated”表述不精确，历史 149 passed 未追加后续结果。
- **Route**: 已建立 RV2-1/RV2-2 并完成修复；文档已追加跨 trace/turn、逐 run 截断、32 KiB payload 预算和后续实测。进入 R3。

### Review R3

- **Result**: `fail`
- **Evidence**: 第三轮评审实跑 157 passed、Ruff passed；确认 RV2-2 和 R1 七项闭合，发现 RV2-1 仍有中长 ID 与 Session 旁路问题，以及极端嵌套通用裁剪缺口。
- **Findings**:
  - RV3-1 `actionable` high：257–4000 字符 evidence id 未触发总字节裁剪，但被 Session 256 限制拒绝；`append_session_event` 未走 AI 出口裁剪；异常消息可能超过 ExecutionFailure.message 长度。
  - RV3-2 `actionable` medium：极端多层嵌套只递归一轮，仍可能超过预算；固定事件形状当前不可达，但共享出口需兜底。
- **Route**: 已完成 RV3-1/RV3-2 修复，新增中长 ID、Session 长 ID 和循环 payload 测试；进入 R4。

### Review R4

- **Result**: `pass`
- **Evidence**: 新评审者复跑同一组测试为 160 passed，Ruff passed；额外验证重复事件规范化后重放仍为 duplicate、正常 20 个合法 ID 原样保留、裁剪幂等。
- **Checkpoint Results**: CP-R1 5/5、CP-R2 5/5、CP-R3 5/5、CP-R4 4/5、CP-U1 4/5（阈值 4）。
- **Findings**: 无 actionable P0/P1。唯一 advisory 为文档测试计数滞后，已在本轮回填为 160。
- **Known Environment Gap**: 完整 pytest 未通过 Alembic 临时 SQLite 初始化（357 setup errors，`no such table: main.conversations`）；真实 Session + AI-Service + PostgreSQL + RAG/模型端到端未验证。该缺口不被记为代码评审 pass 或完整环境验收通过。
