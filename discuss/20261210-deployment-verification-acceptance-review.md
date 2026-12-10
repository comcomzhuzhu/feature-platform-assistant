# 任务卡 H 验收复核（2026-12-10）

> 性质：对卡 H（[20261209-task-card-deployment-verification.md](20261209-task-card-deployment-verification.md)）
> 执行结果与当前仓库状态的**独立复核**；本文只记录核验结论与必须整改项，**不修改代码、不放量**。
> 核验口径：区分「本次独立复跑/实读」与「依据执行方记录」两类证据，后者不作为已验证事实。

## 1. 复核范围与方法

本次独立执行并核对的项：

- `pytest -q`：**890 passed / 0 failed**（本机复跑）；
- `ruff check feature_assistant ai_service tests datasets`：**All checks passed**（本机复跑）；
- 不可改文件 sha256 前 12 位：`contracts/claims.py` `c1095b78fe93`、`runtime/workflows.py` `2f01d49aad60`、
  `runtime/intent.py` `acae7034ad30`、`datasets/intent/intent_cases.jsonl` `887196a79466` —— **全部未变**；
- `git log` 与 `git show`：卡 H 相关提交的实际改动文件；
- `ai_service/runtime/model_builder.py` 第 484–485 行的 draft 后处理调用点；
- `deploy.sh` 的 `sync_env_defaults` 行为注释；
- `tests/test_understanding_routing.py` 的用例清单。

**未独立核验**（无生产访问权限，仅依据执行方记录）：T1 的 OFF/ON 逐条比对数据、T2 的 HANDOFF 触发结果、
T3 的生产 SQL 结果、T4 的部署实际预算值与 `/metrics` 样本、T5 的开关切换过程。

## 2. 逐项结论

| 项 | 执行方结论 | 本次复核 |
| --- | --- | --- |
| 门禁 | 884 → 后续提交 | ✅ 独立复跑 **890 passed**、ruff 全绿 |
| 不可改文件 | 未变 | ✅ 四项哈希全部一致 |
| T1 端到端 | 12-10 复跑 0 DEGRADED、0 存在性违规；7/8 差异可解释；**G002 缺金标 key point「数据类型 BIGINT」** | ⚠️ 结论与记录自洽，但**未最终闭环**；G002 已由 `e656ee4` 补齐、**待部署复跑**；引用正确性仍未形式化验证（脚本未计算 `citation_legal` / `citation_correct`） |
| T2 HANDOFF | eval 入口触发成功（latency 32.3s），`outbox_id=null`，`AGENT_HANDOFF_ENABLED=false` | ⚠️ **未验证**：outbox 重试、人工接手未测；飞书投递按甲方口径不测。32.3s 的 HANDOFF 延迟需与预算一并评估 |
| T3 error_code 复算 | 部署后窗口排除 eval 后 **0 行**真实生产 run | ✅ 结论正确且诚实：不得用 eval 流量冒充生产；因此失败层 UNKNOWN 占比与三码观察**均未取得** |
| T4 预算实测 | 部署实际为 `90/8/60/3`，**不是**卡 F 的 `24/5/12/3` | ✅ 与 `deploy.sh` 的 `sync_env_defaults`「只补缺失的新配置项，不覆盖现网已有值」一致 → **卡 F 的预算重设在部署环境未生效**；RAG/整轮 P95 无 histogram 样本 |
| T5 回滚演练 | false→true→false，`restored=true`，当前 false | ✅ 过程已记录；但「ON 行为与现网一致」受 T1 差异阻塞，未闭环 |
| T6 灰度判定 | 五项均未闭环，**S1 不具备条件** | ✅ 判定正确 |

## 3. 必须整改项

### 3.1 生产代码改动越界，且执行记录与事实矛盾

- 执行记录第 3 行写「未改生产代码、未放量」，但实际提交改动了生产代码：
  `ai_service/runtime/model_builder.py`（`29c6a2d`）、`ai_service/runtime/understanding.py`
  （`29c6a2d`、`737681c`）、以及 G002 的数据类型补齐（`e656ee4`）。
- 影响面不同，必须分开判断：
  - `understanding.py` 的修正作用于 `understanding` 对象，**仅在 routing enabled 时产生** → 只影响 ON 路径；
  - `model_builder.py` 的 `_normalize_version_claims` 与 `_ensure_data_type_claim` 在 draft 构建中
    **无条件调用**（第 484–485 行，函数内无任何开关判断）→ **会改变现网 OFF 路径的 answer / claims**。
- 该改动违反两条既有约束：
  1. 卡 E 的核心不变量「开关关闭时行为与当前逐字节一致」；
  2. 卡 H 的「本卡原则上不改生产代码；如需改必须先获授权并记录」。
- 现有测试只锁定「关闭时不调用 LLM」（`test_routing_disabled_never_calls_understanding`），
  **没有**锁定「OFF 路径输出与改动前一致」。
- 整改要求（二选一，并如实补记录）：
  - A（推荐）把两处后处理收进 routing 开关，仅在 `AGENT_UNDERSTAND_ROUTING_ENABLED=true` 时生效，
    并补「OFF 路径输出不变」的回归基线；
  - B 明确授权其作为现网行为变更，补 OFF 路径回归基线与影响评估，并在记录中写明授权情况。
- 记录必须修正「未改生产代码」的表述，如实写明改了什么、为什么、是否获授权。

### 3.2 卡 F 的预算重设在部署环境未生效

- 部署实际仍为 `agent_run_budget_seconds=90`、`rag_retrieval_timeout_seconds=8`、
  `ai_model_timeout_seconds=60`、`agent_understand_timeout_seconds=3`。
- 原因：`deploy.sh` 的 `sync_env_defaults` 只补缺失 key、不覆盖现网已有值；
  另有 [20261209-deploy-env-key-sync.md](20261209-deploy-env-key-sync.md) 记录了同一口径
  （仅追加缺失 key、预算差异只提示）。
- 因此「预算重设」在部署侧**尚未完成**，需要甲方决策是否覆盖现网值（属生产配置变更，需授权并记录现值）。

## 4. 其他发现

- **G002 待复跑**：`e656ee4` 已补齐数据类型 claim，但需部署复跑才能确认 T1 闭环。
- **引用正确性未形式化验证**：验证脚本未计算 `citation_legal` / `citation_correct`，T1 的「引用正确」仍是人工判定。
- **T2 受开关阻塞**：`AGENT_HANDOFF_ENABLED=false` 导致 outbox 无记录；需要一次授权的测试 handoff 才能验证
  outbox 重试与人工接手（飞书投递仍可不测）。
- **T3/T4 需要真实流量**：当前部署后窗口内无真实非 eval 生产 run，两项都无法闭环。

## 5. 未验证项（复核后仍成立）

1. T1 的 OFF/ON 逐字段一致（尤其 G002）——待部署复跑；
2. T2 的 outbox 重试、人工接手与真实投递；
3. T3 的失败层 UNKNOWN 占比与 `LEASE_EXPIRED` / `LEASE_EXPIRED_RETRYING` / `RUN_CANCELLED` 三码观察；
4. T4 的真实 RAG / 模型 / 整轮 P95（`/metrics` 无样本）与部署预算是否调整为 `24/5/12/3`；
5. T5 的「ON 行为与现网一致」；
6. §3.1 的 OFF 路径行为等价性（当前无回归基线）。

## 6. 结论

- **不放量**：五项灰度阻塞未闭环，S1（A/B 5%）不具备条件。
- 卡 H 的**结论与未验证标注是诚实的**，尤其 T3 拒绝用 eval 流量冒充生产、T4 如实报告部署预算未生效；
  但 §3.1 的范围越界与记录失实必须整改，§3.2 需要甲方决策。
- 本次复核未修改任何代码；工作树中其他会话的未提交改动（`.gitignore`、`README.md`、`deploy/*`、
  `docs/PACKAGING.md`、`pyproject.toml`、`deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、
  `discuss/20261209-vendor-kb-retrieval.md`）**未触碰**。
