# 刀卡 G0：外部调用盘点与候选定档（2026-12-11）

> 专项：复杂度与一致性治理
> 上游：[总体方案](20261211-governance-complexity-consistency-plan.md)
> 性质：**只读审计 + 新建审计报告，不改生产代码、不删任何符号**
> 下游：G1 只执行本卡定为 A/B-删除 的项；G2 只处理本卡明确列入的观测缺口。

## 0. 启动提示词

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261211-task-card-g0-call-inventory.md（G0）
总案：discuss/20261211-governance-complexity-consistency-plan.md

本卡只做盘点和定档，禁止修改 ai_service/feature_assistant 的生产代码，禁止删除。
先记录 git status 与 HEAD；工作树非空不是停手理由，不得回滚他人改动。
产出：discuss/20261211-governance-call-inventory.md，并在 CODE_GUIDE 登记。
所有“可删/缺失”结论必须给符号或配置名、引用核查范围和证据；不确定一律 C 类保留。
最终回复：调用总数、A/B/C/D 数量、建议 G1/G2 处理项、测试/ruff 真实结果、未验证项。
```

## 1. 开卡与基线

1. `git status --porcelain`、`git rev-parse HEAD`：记录即可；
2. 运行：

   ```powershell
   .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
   .\.venv\Scripts\python.exe -m pytest -q
   ```

3. pytest 若因沙箱文件权限、SQLite DDL 等环境问题在 collection/setup 阶段失败：
   - 保留真实错误首段；
   - 不到处改环境，不把它写成代码失败；
   - G0 可继续只读审计，但必须在报告中把“基线未确认”标为 G1 前置阻塞；
4. 不设置“用例数不得低于某数字”的硬门槛；以当前工作区实际结果为基线。

## 2. 必读输入（禁止无边界翻全仓）

- 总案 §3 范围、§4 判定、§5 矩阵；
- `ai_service/runtime/agent_runtime.py`；
- `ai_service/understanding/service.py`；
- `ai_service/execution/generation.py`、`ai_service/execution/engine.py`；
- `ai_service/tools/{catalog,rag,base}.py`；
- `ai_service/cancellation.py`、`ai_service/observability/{events,metrics}.py`；
- `ai_service/settings.py`、`ai_service/contracts/event.py`；
- `feature_assistant/services/{run_service,run_event_service,run_diagnostics}.py`；
- `feature_assistant/routers/internal_agent.py`；
- `feature_assistant/infrastructure/`、`feature_assistant/common/settings.py`；
- 卡内点名的测试、数据集脚本、打包和 env 模板只做引用搜索，不逐文件通读。

## 3. 任务

### T1 外部调用矩阵

按总案 §5 输出实际表格，至少覆盖：

- 理解模型；
- 生成模型（含 repair，如适用）；
- catalog；
- 计划内 RAG；
- 澄清候选 RAG；
- SOP 本地读取（标为本地数据，不按 HTTP 调用）；
- 租约检查；
- 事件上报；
- Session 侧 Agent execute 客户端（如存在，补充 Session → AI-Service 的 HTTP 调用）。

每行必须写清：触发分支、计划内外、deadline/超时、开始/结束事件、指标、usage、
失败语义、测试、处置结论。没有证据的格子写“未确认”，不得猜。

### T2 旧链路与死配置候选

重点核查总案 §6 的线索：

1. `feature_assistant/infrastructure/model_client.py`、`retrieval.py` 是否仍有
   生产、测试、脚本、打包或文档消费者；
2. `feature_assistant/common/settings.py` 的旧 `model_*` / `retrieval_provider`
   是否仍被读取；与 `ai_service/settings.py` 的同名/近似配置严格区分；
3. 旧 `feature_assistant/services/answer_service.py` 是否仍存在、是否还有装配引用；
4. 仅被这些旧链路使用的 schemas、测试、导出、env 模板条目；
5. `ai_service/` 中无 emit 的事件、无 observe 的指标、无消费者配置、不可达分支；
6. `feature_assistant/services/run_event_service.py` 中通用 payload 校验分支是否仍有现行事件使用。

### T3 usage 数据流专项

单独画一条字段流：

```text
模型响应 usage
→ UnderstandingResult / GenerationResult
→ runtime 事件或 outcome.diagnostics
→ AgentExecuteResponse / Session finish_attempt
→ runs.prompt_tokens/completion_tokens 或 run_events.payload
→ RunDiagnosticsService
```

明确：

- 理解与生成是否都解析；
- repair/多次尝试是最后一次值还是累计值；
- 事件字段名是 `input_tokens/output_tokens` 还是 `prompt_tokens/completion_tokens`；
- Session 实际读哪些键、是否写 run 字段；
- 是否存在重复累计或诊断回退重复相加；
- G2 最小改动点（只列位置，不改代码）。

### T4 文档漂移候选

只记录会误导施工的事实冲突：

- 工具调用次数与计划外候选召回；
- 事件名与事件字段；
- 已删模块/配置仍被当前态文档引用；
- token 口径与实际不符；
- 旧 Session 模型链路仍被写成现行主链路。

`discuss/` 历史文档只记录“可在索引加已删除标注”的候选，不要求改写历史正文。

## 4. 定档规则

每个候选项必须且只能归入一类：

- **A 可删**：四级引用核查完成，无生产/测试/脚本/打包/部署有效依赖；
- **B 测试独占**：生产无调用，需进一步区分：
  - `B1`：只测待删符号本身，可随符号删除；
  - `B2`：仍覆盖通用行为，必须保留行为覆盖或迁移测试入口，不得直接删；
- **C 保留/待确认**：动态调用、外部脚本、历史数据、部署兼容或无法排除的引用；
- **D 历史资料**：`discuss/`、迁移、历史事件和报告，不删。

“零引用”结论必须写明搜索范围与关键词；必要时同时查符号名、字符串配置键、文件名和 env 变量名。

## 5. 报告格式

新建 `discuss/20261211-governance-call-inventory.md`，至少包含：

1. 基线：HEAD、工作区差异摘要、ruff/pytest 实际结果；
2. 外部调用矩阵；
3. usage 字段流与问题清单；
4. 候选清单：符号/配置、位置、引用证据、档位、建议处理、影响文件；
5. G1 施工包：按文件分组的 A/B1 项，明确不能碰的 C/D 项；
6. G2 施工包：按优先级列出必须补、可选补、明确不补的观测项；
7. G3 文档同步清单；
8. `FOLLOW-UP`：需要行为变更、迁移或更大重构的事项；
9. 未确认项与阻塞。

报告中的路径使用仓库相对路径；不得复制 `.env` 密钥、token 或真实用户/群 ID。

## 6. 白名单 / 黑名单

白名单：

- 新建 `discuss/20261211-governance-call-inventory.md`；
- `docs/CODE_GUIDE.md`（只新增本报告登记行）。

黑名单：

- `ai_service/**`、`feature_assistant/**`、`tests/**`、`datasets/**`、`migrations/**`；
- `docs/` 除 `CODE_GUIDE.md` 外的当前态文档；
- `.env*`、`deploy/**`、`docker*`、`requirements*.txt`、`pyproject.toml`、`dist/**`。

## 7. 验收与交接

- 矩阵覆盖总案要求的全部调用；无证据项标“未确认”；
- 每个 A/B1 项都能直接被 G1 按符号定位；
- 每个 C 项都有不能删的具体原因或待确认对象；
- G2 的任务不得包含新增 EventType、数据库迁移或状态机改动；
- 报告和索引已落盘；
- 不自动 git commit。

## 8. 停手条件

- 需要修改生产代码才能确认结论 → 不修改，标“需动态验证”；
- 发现疑似线上安全/数据一致性问题 → 单独高优先级回报，不混入删除清单；
- 工作区差异导致无法判断某文件是否现行 → 标 C，不猜。
