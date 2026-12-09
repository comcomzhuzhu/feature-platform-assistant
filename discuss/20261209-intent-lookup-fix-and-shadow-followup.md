# 任务卡 C 执行记录：lookup 误判修复、shadow 口径补齐与灰度前置

> 任务卡：[20261209-task-card-intent-lookup-fix-and-shadow-followup.md](20261209-task-card-intent-lookup-fix-and-shadow-followup.md)
> 执行日期：2026-12-09
> 口径：本文所有样本数字均来自「该窗口 70 条普查 + LLM 预标注经甲方复核」，
> 不是线上误判率、准确率或长期趋势；窗口内 25/70 是 6 个问题的重复，另有 12 条问候、4 条噪声。

## 1. 范围与结论

| 项 | 状态 | 结论 |
| --- | --- | --- |
| T1 修「X 是哪个特征」误判 existence | 完成 | `POP-0004` / `POP-0055` 规则输出改为 `aspects=["lookup"]`；总体报告 `aspect_forbidden:existence` 2→0、`aspect_missing:lookup` 2→0；存在性漏判 0/5 |
| T1 复跑 B4 门禁 | 完成 | `existence_high_risk.count == 0`，下一卡门禁解除 |
| T2 补 aspects 精确率与多标分布 | 完成 | 精确率 0.6234；多标 28/70 行（40%），超过 20% 阈值；接路由前必须修 prompt 或 policy 层过滤 |
| T3 端到端 / 限流 / P95 / 20s 预算 | 部分完成 | 20s 预算核算完成；前三项缺真实环境，按未验证记录 |
| T4 并行小项 | 延后 | 窗口与环境不足，未执行 |

本卡未改 `CONTRACT_VERSION`、未新增 `AgentEventType`、未新增依赖、未把 LLM 理解接入路由；
除 `ai_service/runtime/intent.py` 的 lookup / existence 分支外，未修改其他生产代码。

## 2. T1：规则修复

### 2.1 改动

`ai_service/runtime/intent.py`：

- `_NAME_LOOKUP_QUESTION` 去掉「是哪个特征」，保留「叫什么 / 叫啥 / 名字是什么」，
  维持既有构造集「口语名称查询走存在性名称查询」的契约；
- 新增 `_WHICH_FEATURE_QUESTION`（中文「是哪个特征 / 哪一个特征」、英文 `which/what feature`）；
- 在存在性分支之前新增 lookup 早退：命中且无其他存在性信号时，返回
  `task_intent=feature_consultation`、`feature_route=existing`、`aspects=[lookup]`，
  并用既有 `_feature_ref` / `_extract_name_phrase` 取得特征引用。

未改动：存在性严格单名称校验、residual 词元白名单、`_extract_name_phrase` 本体、
兼容矩阵、澄清逻辑；未改 `claims.py`、`workflows.py`。

### 2.2 验收证据

- 两条样本规则输出（来自 `datasets/expected/last_intent_report_population.json` 的 `rows`）：

| id | question | rule aspects | rule feature_ref |
| --- | --- | --- | --- |
| POP-0004 | 用户近1天点击次数是哪个特征？ | `["lookup"]` | 用户近1天点击次数 |
| POP-0055 | 实付金额是哪个特征？ | `["lookup"]` | 实付金额 |

- 总体意图报告（`eval_intent_confusion.py --cases datasets/intent/intent_cases_population.jsonl`）：
  - `aspects.existence.forbidden_fp`：2 → **0**（`forbidden_checked=65`）；
  - `aspects.lookup.fn`：2 → **0**（`tp=2`，recall 1.0）；
  - `existence.expected_existence_cases=5`，`missing_existence_aspect=0`，高危漏判 **0/5**；
  - `feature_ref`：tp 20 / fn 1 / fp 0，precision 1.0、recall 0.9524（20/21）。
- 既有构造集回归：`tests/test_feature_intent_ref.py`、`tests/test_intent_confusion_eval.py`、
  `tests/test_intent_robustness.py` 与新增测试合计 45 passed；未放宽或删除任何既有断言。
- 新增 `tests/test_intent_lookup_rule.py`（5 条）：中文「是哪个特征」×2、英文等价问法、
  礼貌前缀、以及「叫什么」仍走 existence 与普通存在性问法不受影响的边界断言。

### 2.3 已知契约冲突（需下一卡知晓）

`datasets/intent/intent_cases.jsonl` 的 G055 / G057 仍把同样问法标为 `aspects=["existence"]`。
该文件与本卡禁止修改，因此未改；`datasets/expected/last_intent_report.json`（71 条构造集报告）
也未重跑，相对新规则已过期。总体样本金标（经甲方复核）与本卡一致：这两条是
`aspect_forbidden:existence` + `aspect_missing:lookup`。

## 3. T2：aspects 精确率与多标

`datasets/scripts/eval_understanding_shadow.py` 报告新增：

- `aspects_precision`：LLM 标出的方面实例中属于金标 `expected.aspects` 的比例；
- `aspects_overlabel`：多标方面分布（方面 → 条数，按条数降序）；
- `aspects_evaluation`：`compared_rows / llm_instances / matched_instances /
  overlabel_instances / overlabel_rows / overlabel_row_rate / overlabel_instance_rate /
  threshold / threshold_basis / threshold_status`。

本次实测（70/70 可比）：

| 指标 | 数值 |
| --- | --- |
| aspects 精确率 | 0.6234（48/77） |
| 多标实例 | 29 / 77（37.66%） |
| 多标行 | 28 / 70（40%） |
| 多标分布 | usage 17、definition 7、lookup 3、quality 2 |
| 阈值判定 | `EXCEEDS_THRESHOLD`（阈值 0.2） |

判定：多标率高于 §6 裁定项 2 的 20% 阈值，**接路由之前必须修 prompt 或在 policy 层过滤**；
本卡不做任何路由改动。关于「多标是否会把无关方面带进检索与回答」：当前 LLM 理解只做 shadow，
不进入检索与回答；若未来接入路由，`usage`（17 条）会把无关方面的检索意图带进召回规划，
扩大证据面并增加无关引用风险，因此不能直接透传。新增
`tests/test_understanding_shadow_aspects.py`（2 条）锁定字段存在性与计数自洽
（`sum(aspects_overlabel) == overlabel_instances`）。

## 4. 复跑 B4（门禁）

脚本：`datasets/scripts/eval_understanding_shadow.py`，模型 `deepseek-chat`，
生成时间 `2026-12-09T03:39:08Z`，报告 `datasets/expected/last_understanding_shadow.json`。

| 指标 | 本次 | 卡 B |
| --- | --- | --- |
| 样本 / 可比 | 70 / 70 | 70 / 70 |
| fallback / schema 失败 | 0 / 0 | 0 / 0 |
| task 一致率 | 0.6286 | 0.6286 |
| aspects 一致率 | 0.5143 | 0.5143 |
| feature_ref 一致率 | 0.6571 | 0.6571 |
| needs_clarification | 0.8571 | 0.8429（LLM 重跑波动） |
| out_of_scope | 0.9429 | 0.9429 |
| 全字段一致 | 0.2857 | 0.2857 |
| 延迟 P50 / P95 | 682ms / 1029ms | 725ms / 1191ms |
| tokens prompt / completion | 17005 / 6949 | 17005 / 6971 |
| `existence_high_risk.count` | **0** | 2 |

`POP-0004` / `POP-0055` 的 LLM 输出仍为 `definition+lookup`；规则改为 `lookup` 后不再出现
存在性不一致，门禁解除。两处差异（多一个 definition）继续计入 aspects 全等比较，
不影响 `existence_high_risk` 的门禁定义。

## 5. T3：上线前置

已完成：

- 20s 总预算核算（按卡内口径与 `settings.py` 实测默认值）：
  - shadow 超时 3s（`agent_understand_timeout_seconds`），本次 B4 P95 1029ms；
  - RAG 超时 8s（`rag_retrieval_timeout_seconds`）；
  - 回答模型超时 15s（`ai_model_timeout_seconds`）；
  - 运行预算 20s（`agent_run_budget_seconds`）。
  - P95 叠加：1.029 + 8 + 15 = **24.029s > 20s**；三者同时打满：3 + 8 + 15 = **26s > 20s**。
  - 结论：存在超预算风险。若 RAG 接近 8s 超时，回答模型只剩约 10.97s，低于其 15s 超时。
  - 待调整配置清单（本卡不改）：`AGENT_RUN_BUDGET_SECONDS`（提高）、
    `RAG_RETRIEVAL_TIMEOUT_SECONDS`（降低）、`AI_MODEL_TIMEOUT_SECONDS`（降低）、
    `AGENT_UNDERSTAND_TIMEOUT_SECONDS`（降低）；或将 shadow 改为异步/后置（产品改造，非配置）。

未验证（缺真实环境，不编造数字）：

1. 真实飞书 / Web 入口开启 shadow 后 answer / citations / claims 与关闭时逐字段一致：
   需要部署环境、飞书测试群与真实模型/RAG；当前只有 Driver 层隔离测试（卡 B）。
2. 限流 / 重试下 shadow P50 / P95 与 fallback 率：需要模型网关 429/超时注入与压测工具。
3. shadow 关闭时热点问句 P95 无回归：需要生产等价流量回放或基准环境。

## 6. T4：延后

- T4a `error_code` 落库补齐：需改 `feature_assistant/**`，且卡内 §6 裁定项 3 未确认，未执行；
- T4b A2 报告 95% 置信区间 / 分层 / 排除 `exclude_from_rate`：未执行；
- T4c 时间窗扩到 30 天并重跑 A0a/A0b/A2：缺 30 天窗口数据，未执行。

三项均按「可延后」处理，未砍断言。

## 7. 接口与数据契约

- `RuleBasedIntentClassifier.classify`：仅「X 是哪个特征」类问法由 `existence` 改为 `lookup`；
  「X 叫什么」与全部既有存在性问法行为不变。
- shadow 报告新增字段见 §3；`schema_version` 仍为 `understanding-shadow-v1`。
- 未改 `CONTRACT_VERSION`、未新增 `AgentEventType`、未新增依赖、未改路由。

## 8. 限制

1. 70 条窗口重复与噪声明显（25/70 重复、12 问候、4 噪声），不能外推为线上分布；
2. 金标与 shadow 均由 LLM 产出（金标经甲方复核），存在共享偏差；
3. 总体报告的 `cases_with_any_mismatch=31`、`any_mismatch_rate=0.4429` 是评测器自身的
   分歧计数，不是线上准确率；
4. aspects 精确率按金标 `expected.aspects`（必须命中的方面）计算，多标不等于语义错误，
   但足以说明接线前需要收敛。

## 9. 哈希与命令

不可改文件复核（sha256 前 12 位，与卡内一致）：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/contracts/claims.py` | `c1095b78fe93` |
| `ai_service/runtime/workflows.py` | `2f01d49aad60` |
| `datasets/intent/intent_cases.jsonl` | `887196a79466` |

本卡产物实测哈希：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/runtime/intent.py` | `acae7034ad30`（改前卡内记录 `f83baf953106`） |
| `datasets/scripts/eval_understanding_shadow.py` | `9b4f99f3a894` |
| `datasets/expected/last_understanding_shadow.json` | `ba2ef6639706` |
| `datasets/expected/last_intent_report_population.json` | `86e281a7e9a9` |

关键命令：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_confusion.py `
  --cases datasets\intent\intent_cases_population.jsonl `
  --output datasets\expected\last_intent_report_population.json
# B4 复跑前在进程内从 .env.production 载入配置，不打印、不落盘密钥
.\.venv\Scripts\python.exe datasets\scripts\eval_understanding_shadow.py
```

收口门禁：`ruff` All checks passed；`pytest -q` **839 passed**（卡 A 基线 804，卡 B 收口 832）。

## 10. 给下一卡的交接

1. **门禁已解除**：B4 `existence_high_risk.count == 0`；但 aspects 多标 40% 超过 20% 阈值，
   接路由前必须先修 prompt 或 policy 过滤，不能直接灰度。
2. **已知冲突**：71 条构造集的 G055/G057 金标仍是 `existence`，与总体金标相反且本卡禁止修改；
   下一卡若重跑构造集报告，需要先裁定是否更新该金标及报告。
3. **未验证项**：T3 端到端逐字段一致、限流/重试 P95 与 fallback、shadow 关闭时热点问句 P95
   三项缺真实环境；20s 预算存在 24.029s（P95 叠加）/26s（全超时）超限风险，需在灰度前调整配置。
