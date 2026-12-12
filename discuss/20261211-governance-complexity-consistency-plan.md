# 复杂度与一致性治理专项总案（2026-12-11）

> 状态：**待评审；G0–G3 刀卡已生成，尚未执行**
> 上游计划：[20261211-next-iteration-quality-observability-plan.md](20261211-next-iteration-quality-observability-plan.md)
> 专项顺序：**G0 调用盘点与候选定档 → G1 有证据的删除 → G2 调用观测与契约收口 → G3 文档同步与总验收**
> 定位：这是上游计划阶段 1 的独立治理专项，不提前进入评测改造和会话级监控建设。

## 1. 为什么单独立项

AI-Service 拆分后，主链路已经形成独立契约、策略、工具、claims、校验、render 和 run events。
当前主要问题不再是“缺少模块”，而是：

1. 一次外部调用可能绕过计划，导致事件、指标、预算和文档同时失真；
2. 旧 Session 模型链路、旧配置和新 AI-Service 链路可能并存，形成无效理解成本；
3. 模型 usage 已在理解/生成结果中解析，但事件与诊断是否拿到同一份数据尚未闭环；
4. 文档经过多轮增量修改，仍可能残留旧事件名、旧调用上限和旧模块引用。

2026-12-11 的“澄清候选召回不可见”和“事件校验死分支”就是同类问题的具体样本。
本专项要建立一次可审计的收口，并把“新增调用必须过闸”固化下来。

## 2. 目标与非目标

### 2.1 目标

1. **一张矩阵说清楚**：范围内每个外部调用的入口、超时/deadline、事件、指标、usage、失败语义和测试；
2. **一份证据化删除清单**：只删可证明无消费者的代码、配置、导出和测试残留；
3. **一条一致的观测链**：真实发生的调用与事件、指标、阶段耗时、诊断、文档一致；
4. **一个固定闸门**：以后新增外部调用时，必须同时检查契约、事件、指标、预算、测试和文档；
5. **一次可复核验收**：ruff、全量 pytest、引用核查、文档链接核查和变更记录齐全。

### 2.2 非目标

- 不重写 Agent Runtime，不改变 outcome、claims、evidence、verification 的业务语义；
- 不调整 Turn/Run 状态机、租约、重试次数和转人工策略；
- 不做全仓格式化、大规模改名、目录迁移或“顺便优化”；
- 不引入 LangChain/LangGraph、消息队列、OpenTelemetry、APM 或新数据库；
- 不做评测集改造、会话级监控 UI、模型 fallback、Web 链路；
- 不深入审计飞书 client、通讯录、消息投递等成熟渠道实现；只在矩阵中标注其既有边界；
- 不删除 `discuss/` 历史记录，不回滚其他会话的未提交改动。

## 3. 范围边界

### 3.1 必查范围

```text
ai_service/
  understanding/        理解模型
  execution/             生成模型、执行引擎、SOP 本地供给
  tools/                 catalog / rag
  cancellation.py        租约检查
  observability/         事件上报、metrics
  runtime/               调用编排、阶段事件、预算
  settings.py            上述调用的配置
  contracts/             事件与响应字段

feature_assistant/
  services/run_service.py          Agent 结果结算与 diagnostics
  services/run_event_service.py    事件校验和持久化
  services/run_diagnostics.py      诊断聚合与 token 回退
  routers/internal_agent.py        内部事件/诊断/租约入口
  infrastructure/                  仅核查是否仍有旧模型/检索链路残留
  common/settings.py               仅核查旧 model_*/retrieval_* 配置消费者

tests/、datasets/、deploy/、.env.example、.env.production.example/
  只作为引用核查、测试归属和打包配置的验证范围
```

### 3.2 明确不展开

- `feature_assistant/channels/feishu/**`；
- 工单群、CSAT、提醒、网页桥接等渠道业务；
- 权威目录与 RAG 的召回质量；
- 生产环境密钥值、真实用户/群 ID；
- `.env`、`.env.production` 等真实配置内容的复制和公开。

如必须修改范围外文件才能完成刀卡，执行会话应停手回报，而不是自行扩大白名单。

## 4. 治理对象与判定标准

### 4.1 外部调用分类

| 类别 | 示例 | 必须记录的内容 |
| --- | --- | --- |
| 模型调用 | 理解、生成、repair | model、阶段、超时、token、attempt/repair、错误分类 |
| 知识/目录调用 | catalog、计划内 RAG、澄清候选 RAG | purpose、source scope、deadline、coverage、evidence 数、错误码 |
| 租约/取消调用 | lease check | 调用时机、失败是否放行/停止、超时处理 |
| 内部事件调用 | NDJSON event sink | durable ack、重试、失败是否终止执行 |
| 本地外部数据读取 | SOP JSONL、mock catalog | 数据版本、缺失/解析失败语义；不按网络调用处理 |

### 4.2 “死代码”不能靠单次 grep 定罪

每个候选必须经过四级引用核查：

1. 生产代码：`ai_service/`、`feature_assistant/`；
2. 测试与工具：`tests/`、`datasets/`、`scripts/`；
3. 装配与部署：`app.py`、worker、Docker、打包脚本、env 模板；
4. 文档与契约：`docs/`、README、当前态设计、HTTP/JSON 示例。

最终分为四档：

| 档位 | 判定 | 处理 |
| --- | --- | --- |
| **A：可删** | 生产无调用，测试/脚本/打包也无有效依赖；或配置无任何消费者 | G1 删除，并清掉独占测试/导出/模板条目 |
| **B：测试独占** | 生产无调用，仅测试或数据集脚本引用 | 先判断测试是否仍覆盖现行行为；若只是在测待删符号，连同删除；若覆盖的是通用行为，保留测试并把被测对象迁回现行入口，不能直接删断言 |
| **C：不确定/外部依赖** | 可能被动态导入、外部脚本、部署 env、历史数据或 API 客户端使用 | 保留，写明证据、负责人和复查条件；本轮不赌 |
| **D：历史资料** | `discuss/`、历史迁移、历史事件 payload、旧报告 | 永不因“现在没引用”删除；读取兼容逻辑也需保留到确认无历史读取需求 |

补充原则：

- **写入侧不可达 ≠ 历史数据可删**；
- **测试里出现 ≠ 生产仍需要**，但也不能为了删代码而删除有价值的行为测试；
- **预留配置 ≠ 死配置**，但必须有明确未来消费者或保留理由，否则优先删除误导项；
- 不设“必须删多少行”的指标；没有 A 类项时，如实报告零删除。

## 5. 外部调用矩阵模板

G0 必须产出实际矩阵，至少包含以下列：

| 字段 | 说明 |
| --- | --- |
| 调用 ID | 如 `LLM-UNDERSTAND`、`RAG-CLARIFY-CANDIDATES` |
| 入口符号 | 文件 + 函数/类，按符号定位，不依赖行号 |
| 用途/触发条件 | 哪类 template、哪个分支会触发 |
| 计划内/外 | 计划步骤、理解/生成固定阶段、计划外追加、基础设施调用 |
| 超时与 deadline | 配置键、默认值、是否受 request.deadline_at 约束 |
| 开始事件 | 事件类型；无则写“缺失”或“不适用”并说明 |
| 结束事件 | 事件类型、purpose/stage、错误码与 coverage 字段 |
| 指标 | counter/histogram 名称及标签；无则写“缺失” |
| usage | 是否解析、是否进入 response/diagnostics、是否落事件 |
| 失败语义 | retryable / DEGRADED / DENIED / CANCELLED / 放行 |
| 测试 | 成功、失败、超时、空结果、覆盖不足等现有用例 |
| 结论 | 一致 / 需补观测 / 需补测试 / 需改文档 / 保留并说明 |

矩阵中的“缺失”不能只写问题，还要给出处置：

- `G1`：死代码/死配置，删除；
- `G2`：本轮补事件、指标、usage 或测试；
- `G3`：只改文档；
- `FOLLOW-UP`：涉及行为变化、迁移、新配置或较大重构，另开任务；
- `ACCEPTED`：明确设计为不需要，写清理由和批准人。

## 6. 已确认的候选线索（不是删除结论）

以下只作为 G0 的起点，执行时必须重新全仓核查：

1. `feature_assistant/infrastructure/model_client.py`、`retrieval.py`：
   在 `feature_assistant/` 生产包内未检出 `ChatModel`、`AnswerService`、
   `OpenAICompatibleChatModel`、`PlaceholderRetrieval` 等引用；
   但仍需核查 `tests/`、`datasets/`、打包清单和历史 API 兼容面。
2. `feature_assistant/common/settings.py` 中旧 `model_provider`、`model_base_url`、
   `model_api_key`、`model_name`、`model_timeout_seconds`、`retrieval_provider`：
   在 `feature_assistant/` 内未检出消费点；需核查测试、部署模板和 AI-Service 同名但独立配置，
   **不得误删 `ai_service/settings.py` 的现行模型配置**。
3. 理解层与生成层都已解析 token，但当前 runtime 的
   `UNDERSTANDING_FINISHED` / `MODEL_CALL_FINISHED` 所示 payload 未包含 model/token 字段；
   需核实是否由其他通道进入 `outcome.diagnostics`。
4. `RunDiagnosticsService` 已会汇总 `MODEL_CALL_FINISHED` 的
   `input_tokens/output_tokens`，并在 `runs.prompt_tokens/completion_tokens` 为空时回退；
   G2 应优先复用该口径，不先加数据库字段。
5. `run_event_service._PAYLOAD_RULES` 当前只使用 `str` 与 `nonnegative_int`，
   但校验函数还保留 `bool/str_list/list/optional_*` 分支；
   是否属于低价值通用分支由 G0 判断，不要求为了精简而删除。
6. 旧事件名、旧预算分支、旧模块引用在 2026-12-10/11 已清理过一轮；
   不得凭旧文档再次把已删项列入清单。

## 7. 新增外部调用检查闸门

G2 完成后，在当前态文档中保留一份短清单。新增/修改外部调用的 PR 或任务卡必须回答：

1. **触发权**：它属于哪个 template/阶段？是计划内还是计划外？谁授权？
2. **时限**：超时、连接超时、总 deadline、取消检查是否明确？
3. **事务边界**：是否在数据库事务外？是否占用连接等待外部响应？
4. **事件**：是否有必要的开始/结束事件？能否用 `stage/purpose` 与同类调用区分？
5. **指标**：调用次数、状态、错误码、阶段耗时是否可聚合？标签是否有界？
6. **usage**：模型调用的 model、输入/输出 token、attempt/repair 是否可归因、是否避免重复累计？
7. **失败语义**：超时、4xx/5xx、429、空结果、覆盖不足、无权限分别如何处理？
8. **预算**：是否计入单轮工具/模型调用上限？若不计入，理由是什么？
9. **测试**：成功、失败、超时、空结果/覆盖不足、取消是否有覆盖？
10. **文档**：`AI_SERVICE.md` / `ARCHITECTURE.md` / env 模板是否同步？

任一问题回答“不知道”时，不得标为“已完成可观测”。

## 8. 刀卡拆分与依赖

| 刀卡 | 内容 | 是否改生产行为 | 前置 |
| --- | --- | --- | --- |
| [G0 调用盘点与候选定档](20261211-task-card-g0-call-inventory.md) | 基线、矩阵、候选 A/B/C/D 定档、施工清单 | 否，只新增审计报告 | 无 |
| [G1 死代码与死配置删除](20261211-task-card-g1-dead-code-config.md) | 只处理 G0 的 A/B 类项及独占测试/模板 | 不应改变现行行为 | G0 验收 |
| [G2 调用观测与 usage 收口](20261211-task-card-g2-call-observability.md) | 补事件/指标/token 字段、测试、检查清单 | 只允许观测字段与测试变化；行为变化另停手 | G0；可与 G1 顺序执行 |
| [G3 文档同步与专项总验收](20261211-task-card-g3-doc-closure.md) | 当前态文档、env 模板残留、链接、矩阵归档、总报告 | 原则上不改业务代码 | G1、G2 |

执行规则：

- 一次只执行一张卡；上一卡的“交接”是下一卡输入；
- 不允许跳过 G0 直接全仓删代码；
- G1 与 G2 若修改同一文件，按 G1 → G2 顺序，避免并发覆盖；
- 每卡独立 ruff/pytest 和变更记录；
- 不自动 git commit；是否提交及如何拆分由负责人决定。

## 9. 统一验收口径

### 9.1 行为不变

除 G2 明确允许新增观测字段外，应保持：

- HTTP 接口状态与主要响应结构不变；
- outcome_type、错误码、claims 校验和引用规则不变；
- Turn/Run 状态流转、重试与转人工不变；
- 数据库 schema 不变（本专项原则上零迁移）；
- 部署方式与依赖不变。

### 9.2 证据齐全

- 每个删除项都有“删除前引用核查”和测试结果；
- 每个保留项都有理由，尤其是 C 类；
- 每个“事件/指标缺失”都有修复或 `FOLLOW-UP/ACCEPTED` 结论；
- token 能从模型响应追到事件/诊断，并明确多次调用的汇总口径；
- 文档中的事件名、工具上限、配置项和代码一致；
- 所有“已通过”必须来自真实命令输出；沙箱无法执行时明确写“未验证”。

### 9.3 建议工作量

| 阶段 | 参考 |
| --- | ---: |
| G0 | 0.5 天 |
| G1 | 0.5 天 |
| G2 | 1 天 |
| G3 | 0.5 天 |

以上是排期参考，不是执行承诺；若 G0 发现数据契约或部署兼容风险，应缩小批次而不是硬赶进度。

## 10. 风险与回滚

| 风险 | 控制 |
| --- | --- |
| 误删外部脚本仍依赖的模块/配置 | 四级引用核查 + C 类保留 + 打包脚本检查 |
| 为删测试而丢失行为覆盖 | B 类逐项判断；只删“被测符号专属且无现行行为”的测试 |
| 观测字段重复计数 | 明确每个阶段每次 attempt 只发一条聚合事件；repair usage 汇总口径写入卡内 |
| 治理中顺手改业务逻辑 | 白/黑名单；行为变化一律停手并另开任务 |
| 工作区已有未提交改动被覆盖 | 开卡记录 `git diff`；只做定点编辑，不回滚他人改动；冲突即停 |
| 文档历史被改写 | `discuss/` 只追加；当前态文档才允许就地更新 |
| 测试在沙箱因权限/SQLite 失败 | 区分环境错误与断言失败，到沙箱外执行并记录，不伪造通过 |
| 删除范围失控 | 单卡预算、白名单、超范围停手；不设删除行数 KPI |

回滚：

- 本专项不涉及数据库迁移和生产数据；
- 代码/配置改动按卡和文件回滚；
- 若 G2 事件新增字段引发 Session 校验问题，先回滚该字段或对应事件上报，不改变结算主链路；
- 若发现误删，优先恢复该小范围文件/符号并补回归测试，不做全仓 revert。

## 11. 完成后的交接物

1. G0 的《外部调用矩阵与候选定档》；
2. G1 的删除/保留清单及引用核查；
3. G2 的事件/指标/usage 对照与测试证据；
4. G3 的当前态文档同步、链接核查和专项总结；
5. 一份明确的 `FOLLOW-UP` 列表，供后续评测可信度和会话级监控阶段使用。

完成后再进入上游计划的“评测可信度恢复”，避免把调用链口径问题带入评测对比。
