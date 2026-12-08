# 任务卡 A 收口：真实网关探针、失败归因与 §8 判定（A2 待真实样本）

> 日期：2026-12-08
> 任务来源：[20261208-task-card-evidence-and-s8-verdict.md](20261208-task-card-evidence-and-s8-verdict.md)
> 性质：只取证与新增只读评测脚本/测试/文档；**未改 `ai_service/**`、`feature_assistant/**`、迁移、现行选型结论或既有意图样本**。
> 结论边界：A1 已完成；A2 因未提供 ≥50 条真实脱敏问法而停在输入缺失；A3 按推荐 A 做了
> “意图层 + L3 录制回放 + 既有金标 E2E 汇总”；A4 五条均给出确定判定，其中条件 1 为证据不足。
> **本卡不是全部验收通过：A2 未收口，卡 B 不应把本记录当作真实分布或阈值依据开工。**

## 1. 开卡检查与 HEAD 偏差

- 初次 `git status --porcelain` 非空：`docs/CODE_GUIDE.md` 修改，两张任务卡未跟踪。
  经用户选择“先提交这些改动”，提交 `4a308c0`（仅任务卡 A/B 与索引），工作树转干净。
- `git rev-parse HEAD` 一度为 `4a308c0f48f3c2cbbcdbcdbc518bb228c7f799a4`，与卡内预期
  `e2ab54032ceaf0c8e1d55d8c34130936d96c4fc7` 不一致；用户明确授权按该纯文档新 HEAD 执行。
- 不可改文件 SHA256 前 12 位复核 **10/10 全部匹配**：

```text
OK ai_service/runtime/intent.py f83baf953106
OK ai_service/runtime/driver.py c7f754f76ec8
OK ai_service/contracts/claims.py c1095b78fe93
OK ai_service/runtime/tools.py abe5ecd77753
OK ai_service/runtime/workflows.py 2f01d49aad60
OK ai_service/runtime/model_builder.py cd38e935e093
OK feature_assistant/services/run_service.py 6fd920e374b0
OK feature_assistant/services/run_event_service.py d9399a63516b
OK datasets/intent/intent_cases.jsonl 887196a79466
OK datasets/expected/last_intent_report.json 5f762529b8b9
```

- Ruff：`All checks passed!`
- 沙箱内 pytest 曾为 `2 warnings, 778 errors in 484.29s`（SQLite DDL `no such table: main.conversations`），
  按卡停手并请用户在沙箱外复跑。用户回传真实结果：
  **`778 passed, 2 warnings in 68.14s (0:01:08)`**。该结果作为开卡基线，不把沙箱 error 写成通过。

## 2. A1 真实模型网关 tool calling 探针：通过

配置来自本地 `.env.production`，仅在当前进程注入，未打印/提交密钥。真实执行：

```powershell
.\.venv\Scripts\python.exe -m ai_service.gateway_probe --live --output qoder/gateway-probe-live.json
```

首次真实报告：`probe_version=gateway-tool-calling-v1`、`mode=live`、`overall=passed`、
模型 `deepseek-chat`、`first_tool_call=http 200`、`tool_result_followup=http 200`、
`elapsed_ms=1791`、退出码 0。

卡内验收还要求记录 usage，而当前 `gateway_probe.py` CLI 报告未输出 usage。因 `ai_service/**`
属黑名单，未修改探针源码；改用一次性进程内只读观察器包装同一 `_post`，复跑同一真实探针，
把两次响应的 usage 补入报告。第二次真实往返：

- overall=`passed`，两轮 HTTP 200，`elapsed_ms=2298`；
- 第一轮 usage：`prompt_tokens=339, completion_tokens=42, total_tokens=381`；
- 第二轮 usage：`prompt_tokens=407, completion_tokens=78, total_tokens=485`。

**明确结论：当前网关与模型 `deepseek-chat` 支持 Chat Completions `tools` / `tool_choice`，
并支持把 `role=tool` 结果回传后的第二轮调用。** 该结论只覆盖本次模型、base_url 与探针的
单工具串行调用；未验证并行工具调用、复杂 schema 成功率、限流/断连或其它模型。

- 报告：`qoder/gateway-probe-live.json`（qoder 已忽略，不入库），SHA256 前 12：`95bedc1e130d`。
- 报告不含密钥、Authorization、问题正文、工具参数值或响应正文；仅记录模型名、状态、耗时与 usage。
- 源码缺口（不在本卡修改）：CLI 默认报告仍不含 usage；后续若卡 B 需要长期留档，应另开白名单变更补齐。

## 3. A2 真实脱敏样本：未完成（输入缺失）

- `datasets/intent/` 仅有既有 `intent_cases.jsonl`，没有 `intent_cases_real.jsonl`；
- 未提供甲方脱敏真实问法 JSONL，也未提供 PostgreSQL 只读连接/授权；
- 按卡 §1/§6，未用 L3、金标或其它合成样本冒充 `real_desensitized`；
- 因此**未生成** `datasets/intent/intent_cases_real.jsonl` 与
  `datasets/expected/last_intent_report_real.json`，也未添加会因文件不存在而失败的“真实样本必须 ≥50”测试。

现有基线继续有效，且未重算为新结论：64 条问法 + 7 条陈述句；
any_mismatch `20/64=0.3125`，task macro-F1 `0.6818`，definition 召回 `13/28=0.4643`，
existence `27/27`、forbidden 误标 0，feature_ref P=1.0/R=0.9655，域外召回 0。

**来源口径澄清（按卡 §8）**：7 条陈述句样本来自 R1–R18 绕过样本；31 条回归问法来自
R7–R19；均截至 R19。后续新增样本必须标注来源轮次与用例 id。既有归档文档不改写。

## 4. A3 失败归因：已按推荐 A 完成有限范围归因

新增只读脚本 `datasets/scripts/eval_failure_attribution.py` 与
`datasets/expected/last_failure_attribution.json`。

输入：

- `datasets/expected/last_intent_report.json`（既有规则基线）；
- `datasets/expected/last_eval_suite.json`（33 条金标 E2E 汇总，16 ANSWER / 17 DEGRADED）；
- `datasets/expected/last_l3_report.json` 与 `datasets/l3/agent_replay_cases.jsonl`（6 条录制回放）。

主类别封闭为：`INTENT_ERROR` / `NO_EVIDENCE` / `INSUFFICIENT_COVERAGE` /
`CATALOG_UNAVAILABLE` / `CLAIM_VALIDATION` / `MODEL_ERROR` / `OTHER`。每个未解决用例恰好一个主类别。
ANSWER 不计失败；成功 CLARIFY 单独列入 `resolved_clarification_ids`。

### 4.1 分布表（分母 19）

| 类别 | 数量 | 占比 | 样例 id |
| --- | ---: | ---: | --- |
| `INTENT_ERROR` | 8 | 42.11% | G008 |
| `NO_EVIDENCE` | 1 | 5.26% | L3-06 |
| `INSUFFICIENT_COVERAGE` | 1 | 5.26% | L3-04 |
| `CATALOG_UNAVAILABLE` | 0 | 0% | 无 |
| `CLAIM_VALIDATION` | 0 | 0% | 无 |
| `MODEL_ERROR` | 0 | 0% | 无 |
| `OTHER` | 9 | 47.37% | G001 |

计数之和 `8+1+1+0+0+0+9=19`，等于未解决用例数（17 个 E2E DEGRADED + 2 个 L3 预期降级）。
L3-04 的覆盖不足由输入夹具 `coverage.complete=false` 确定；L3-06 的无证据由 `rag=[]`、
`draft=null` 确定。其余 9 个 E2E 降级没有 error_code/诊断，**不得猜测为 NO_EVIDENCE**，故归 OTHER。

### 4.2 意图与后续层占比

| 分组 | 数量 | 占比 |
| --- | ---: | ---: |
| 意图错误 `INTENT_ERROR` | 8 | 42.11% |
| 意图正确但最终失败 | 2 | 10.53% |
| 意图是否正确未知（缺诊断/未标注） | 9 | 47.37% |

这里的“意图正确但最终失败”只包括 L3-04/L3-06 两个录制用例；9 个 OTHER 的意图正确性未知。
因此本组数字**不能**回答真实线上“瓶颈在理解层还是知识层”，只能说明：
当前历史 E2E 汇总缺少错误码，现有证据不足以完成该拆分。

### 4.3 测试

新增 `tests/test_failure_attribution.py` 5 条：类别封闭与计数守恒、意图错误优先且
ANSWER/CLARIFY 不计失败、历史未知降级归 OTHER、缺输入退出码 2、真实仓库报告计数一致。

## 5. A4 §8 五条触发条件判定

依据 `docs/agent-runtime-selection.md` §8（只判定，不修改结论）：

| 条件 | 判定 | 证据与关键数字 |
| --- | --- | --- |
| 1. 意图误判率长期高于阈值，且规则修补成本超过模型分类 | **证据不足** | 仅有合成+回归基线：any_mismatch 20/64=0.3125、task macro-F1 0.6818、definition 召回 0.4643；没有 ≥50 条 `real_desensitized` 样本，也没有长期趋势/线上分布、规则修补工时或回归成本统计；现行文档未定义“长期”和阈值，本卡不自造 |
| 2. 真正需要多轮自主探索、步骤无法预枚举的业务 | **不满足** | 当前业务为特征口径/查询/接入/工单；`ai_service/runtime/driver.py` 为静态 Phase 流程，工具只有 `search_knowledge`、`query_feature` 两个只读入口（`runtime/tools.py`）；未提供跨多数据源诊断等步骤不可枚举的真实业务证据 |
| 3. 需要人工审批中断与恢复的长流程 | **不满足** | 在 `ai_service/**` 与 `feature_assistant/**` 检索 `approval/approve/interrupt/resume/checkpoint` 无对应实现或需求记录；现有 CLARIFY 是一次性用户候选选择，不是跨小时审批 checkpoint |
| 4. 工具多到必须让模型在受限集合自主选择下一步 | **不满足** | 当前仅 2 个主要只读工具；`build_default_tool_registry` 注册 `search_knowledge` 与 `query_feature`（未启用时为 Disabled 占位），权限/资源策略和固定 Workflow 已覆盖；没有工具数量或选择错误率证据 |
| 5. 跨小时/跨天且需最终一致的工作流 | **不满足** | 当前单次 Agent 执行受 `agent_run_budget_seconds=20`、Session run/attempt 租约和重试约束；未发现跨小时/天等待恢复的业务流程。工单/会话可长期存在不等于单次执行需要 Temporal 式持久化编排 |

结论：条件 2–5 当前均不满足；条件 1 证据不足，不能写成“满足”或“不满足”。
`docs/agent-runtime-selection.md` 顶部“已被 2026-12-08 提案挑战（待确认）”标注保持原样。

## 6. 接口/契约变化与新产物哈希

- 生产接口、Agent 契约、数据库、配置、依赖：**零变化**。
- 新增脚本只读取既有 JSON/JSONL；函数签名：
  `build_attribution(*, intent_report, e2e_report, l3_report, replay_fixtures=None)`、
  `classify_case(case, *, layer, intent_row=None, fixture=None)`；不影响服务运行。
- 新产物 SHA256 前 12 位（实测）：

```text
95bedc1e130d  qoder/gateway-probe-live.json（不入库）
b02bcbbf0a4d  datasets/expected/last_failure_attribution.json
98498c83e1ed  datasets/scripts/eval_failure_attribution.py
2571a854e61d  tests/test_failure_attribution.py
```

- 新增 discuss 与 CODE_GUIDE 登记行的哈希无验收要求，提交时以 git 记录为准。

## 7. 未验证项与给卡 B 的三项交接

### 未验证

1. **真实分布误判率未验证**：A2 缺真实脱敏样本与只读库权限；不得引用 0.3125 作为线上误判率。
2. **真实端到端失败层未验证**：未连接本轮真实 PostgreSQL/RAG/目录/模型生成新诊断；9 个 E2E 降级只能归 OTHER。
3. 网关仅验证单工具串行两轮调用；复杂 schema、并行工具、限流/超时/断连未验证。

### 卡 B 交接

1. **新基线**：开卡 `778 passed / 2 warnings in 68.14s`（用户在沙箱外执行并回传）；
   本卡新增归因测试 `5 passed`，意图评测既有测试 `4 passed`，Ruff 全通过。
   提交前再次尝试全量 pytest，进程约 7 分钟无输出，与沙箱 SQLite DDL 受阻表现一致，已主动停止，
   **未取得本卡最终全量结果，不宣称最终全量通过**；10 个不可改文件哈希全部匹配。
2. **接口/契约变化**：零生产变化；仅有只读归因脚本与报告。
3. **冲突/待裁定**：
   - A1 已证明 `deepseek-chat` 支持 tools/tool_choice 与工具结果第二轮，卡 B 可据此设计
     “结构化理解 + 可选工具循环”的 shadow/竖切，但仍须保留 claims/目录/权限/结算边界；
   - **真实样本误判率、长期修补成本、§8 条件 1 与阈值均未裁定**；A2 未完成前，卡 B 不得声称
     真实质量收益或据此决定强制路由；
   - 历史 E2E 必须保留 `error_code`/诊断，否则后续归因仍会大量落入 OTHER。
