# 2026-12-08：文档一致性校正与 L3 回放门禁

> 范围：按 `review/20261208-code-design-consistency-review.md` 修复 6 项「文档落后于代码」，
> 并补齐 DESIGN §14.5 要求的 L3 定期评测。未改业务逻辑、未改数据库迁移、未改部署拓扑。

## 1. 文档校正（F1–F6）

| 项 | 处理 |
| --- | --- |
| F1 `services/answer` 已删除 | DESIGN §3.2 删除该行；`services/run` 行补充 `finish_attempt` 落库回答/claims/citations；新增 `services/agent_client` 行 |
| F2 `infrastructure` 描述过时 | 改为「数据库会话与连接」；明确检索/模型实现已全部迁至 AI-Service |
| F3 CI 状态冲突 | README、FEATURES、DESIGN §9 与 §14.1 统一为「2026-12-08 实跑通过」，并说明 L3 每日定时 |
| F4 缺 `PLATFORM_API` | DESIGN §6.3 `KnowledgeSourceType` 补该值；§7.2 补「权威特征目录」行与 `source_ref/doc_version` 口径 |
| F5 缺 `EvidenceKind` | DESIGN §6.3 新增 `EvidenceKind` 行，注明 `CATALOG_COVERAGE` 只支撑否定 `EXISTENCE` |
| F6 版本锁退出码 | `check_retrieval.py` 在 `reproducible=false` 时打印配置错误并返回 2，与 §14.4/§14.5 对齐 |

## 2. L3 回放评测（F7）

新增三件套：

- `datasets/l3/agent_replay_cases.jsonl`：6 条固定用例，覆盖定义问答（RAG）、
  存在性唯一命中、完整覆盖否定、覆盖不足降级、多候选澄清、无证据降级。
- `datasets/scripts/check_agent_replay.py`：直接驱动 `AgentDriver`，
  模型草稿、RAG 证据与目录结果全部来自用例文件；断言 outcome、claim 类型、
  证据类型、RAG/目录调用次数与最终文案；报告写 `last_l3_report.json`。
- `.github/workflows/eval-l3.yml`：每日 03:10 UTC 与手动触发，托管 runner 执行，
  归档报告；不进 push 阻塞门禁（DESIGN §14.5）。

### 2.1 判定口径

- 结论判定为确定性：同一用例重复运行结果一致，不依赖真实模型或外部服务。
- 每条用例断言：`outcome`、`claim_kinds`、`evidence_kinds`、`rag_calls`、
  `catalog_calls`，可选 `answer_contains` / `answer_excludes`。
- 退出码沿用 §14.4：0 全部通过；1 有 FAIL/ERROR；2 用例文件缺失或格式非法。

### 2.2 版本锁

`collection` / `source_version` 写 `not_applicable`（回放不依赖集合），
`model` 写 `replay`，`prompt_version` 取 `ai_service.telemetry.PROMPT_VERSION`，
`contract_version` 取 `ai_service.CONTRACT_VERSION`；缺项即不可复现。

### 2.3 限制

- 仅覆盖固定夹具内的路径，不评估真实模型输出质量、中英文真实语料与新问法泛化。
- 用例较少（6 条），扩充真实脱敏样本后才有统计意义；不得把 6/6 当作线上质量结论。

## 3. 实测

- `python datasets/scripts/check_agent_replay.py`：6/6 PASS，报告生成
  `datasets/expected/last_l3_report.json`。
- `ruff check datasets/scripts/check_agent_replay.py`：通过。
- 未执行：GitHub Actions 上的 eval-l3 首跑、真实模型/目录联调。

## 4. 影响面

- 公开接口、数据契约与数据库迁移：无变化。
- 新增退出码行为：`check_retrieval.py` 在版本锁缺失时由 0/1 变为 2；
  L1 工作流的前置校验已保证该路径不会在 CI 正常触发，属更严格口径。
