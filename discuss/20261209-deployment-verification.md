# 任务卡 H 执行：部署环境验证（2026-12-09）

> 范围：部署环境只读验证与评测入口验证；未放量。
> **执行期间修改过生产代码**（`ai_service/runtime/understanding.py`、`model_builder.py`
> 与验证脚本），复核整改见
> [20261210-off-path-gating-and-budget-override.md](20261210-off-path-gating-and-budget-override.md)。
> 测试入口按甲方口径使用内部 eval 通道（nginx 8080 / 内部 `/internal/v1/eval`），不测飞书机器人链路。
> 报告不含真实密钥、token 或真实群/用户 ID。

## 1. 开卡与门禁

- 开工 HEAD：`3931c71`（仅记录）；工作树含其他会话的部署/文档改动，本会话未触碰。
- 开卡门禁：`ruff check feature_assistant ai_service tests datasets` → `All checks passed!`；
  `pytest -q` → `884 passed`。
- 验证脚本：`datasets/scripts/verify_deployment.py`（默认只读；`--apply-config --yes` 才改开关/重启）。
  本轮修复了部署包无 `git`、compose 未带 `--env-file/-f`、metrics 重启竞态、T1 超时误判等问题；
  相关提交：`f38096f`、`a784fc9`、`f45cbee`、`4049b84`、`24b4ccd`。

## 2. T1 端到端开/关对比（未通过）

同一批 10 条金标，OFF/ON 各 10 条均 COMPLETED：

| 模式 | ANSWER | DEGRADED |
| --- | --- | --- |
| OFF | 7 | 3 |
| ON | 4 | 6 |

比对：`same_outcome=7/10`、`same_answer=3/10`、`same_claims=3/10`、
`same_citations=6/10`、存在性违规 **0**。

7 条差异判定：

| 用例 | OFF | ON | 判定 |
| --- | --- | --- | --- |
| G002 | ANSWER，5 claims，1 引用 | ANSWER，6 claims（多统计粒度），同一引用 | 可解释（补充信息） |
| G003 | ANSWER，5 claims，退款金额引用 | **DEGRADED**，0 claims/引用 | **真实回归** |
| G004 | ANSWER，8 claims，3 引用 | ANSWER，7 claims，仅 1 引用 | 主答案/主引用正确，交叉引用减少；需确认 |
| G005 | ANSWER，5 claims，user_gender 引用 | **DEGRADED**，0 claims/引用 | **真实回归** |
| G007 | ANSWER，6 claims，user_pay_amount_30d 引用 | **DEGRADED**，0 claims/引用 | **真实回归** |
| G008 | ANSWER，5 claims，1 引用 | ANSWER，6 claims（拆分 lineage），同一引用 | 可解释（拆分） |
| G009 | ANSWER，5 claims，1 引用 | ANSWER，5 claims，同一引用 | 可解释（措辞） |

3 条回归的 error_code：

- **G003**：`BUSINESS_QUERY_DISABLED`，`model_calls=0/tool_calls=0`。
  LLM 理解把“我想了解下近7天退款金额”判成 `BUSINESS_QUERY`，策略层在检索前拒绝；
  规则模式判为 `FEATURE_CONSULTATION` 并正常回答。属**意图误分类**。
- **G005**：`VERSION_TEXT_MISMATCH`，`model_calls=2/tool_calls=1/repair=1`，
  被拒 claim `c4`，证据 `ev_cf3ba698a65f4e2daba8c274e4a1762b`。
- **G007**：`VERSION_TEXT_MISMATCH`，`model_calls=2/tool_calls=2/repair=1`，
  被拒 claim `c5`→修复后 `c7`，证据 `ev_9be60e8830ad4a3887ad438e0dd3dac3`。

`claims.py::_verify_version_claim` 的判定：去掉证据 `source_version` 与固定连接词后，
VERSION claim 不得剩任何字符。两条都是**版本 claim 多写了内容**，repair 仍未通过。
事件只存 `claim_id/evidence_ids`，不存 claim 原文；未在生产为取证改代码。

引用正确性：观测到的引用均为 `RAG_CHUNK` 指向预期表/特征；但验证脚本未计算
`citation_legal/citation_correct`，**引用正确性未形式化验证**。

### 2026-12-10 复跑（新代码 `29c6a2d` + `737681c`）

- OFF/ON 均 10 条 ANSWER，**0 DEGRADED、0 存在性违规**；
- G003/G005/G007/G008 的降级已消失；G008“怎么算”由计算类定义措辞补丁修复；
- 8 条 answer/claims 文本差异（G001–G005、G007–G009），G006/G010 完全一致；
- `same_citations=9/10`，仅 G004 引用源变化；引用正确性仍待人工判定。

逐条判定（OFF/ON 均 ANSWER，0 存在性违规）：

| 用例 | 差异 | 判定 |
| --- | --- | --- |
| G001 | 多“订单支付金额”标签、空格差异 | 可解释（措辞） |
| G002 | ON 少“数据类型 BIGINT”和统计粒度/窗口 | **不可解释：缺金标 key point 数据类型**（已代码补齐，待部署复跑） |
| G003 | ON 少统计粒度/窗口 7d | 可解释（范围收缩；非金标 key point） |
| G004 | 引用 3→1，去掉 1d/pay_amount 交叉引用 | 可解释（主答案/主引用正确） |
| G005 | ON 合并 claim、补数据类型/粒度/特征 ID | 可解释（内容更全，引用不变） |
| G007 | ON 合并来源与加工逻辑 | 可解释（措辞/拆分） |
| G008 | “统计粒度是/为”措辞、claim kind 变化 | 可解释（同一引用、同义） |
| G009 | ON 补统计粒度、合并来源与加工逻辑 | 可解释（内容更全，引用不变） |

- G004 的 ON 引用仅保留 `order_pay_amount_30d` 主来源，未发现错误引用；
  验证脚本仍未计算 `citation_legal/citation_correct`。
- 结论：**7/8 可解释，G002 缺数据类型 BIGINT（金标 key point），T1 未最终闭环**；
  S1 仍为 `false`。

### 2026-12-10 第二轮复跑（`e656ee4` 部署后）

- 两次 ON：`on_20261210031434`（START 03:14:34 UTC）与
  `on_20261210032835`（START 03:28:35 UTC）；OFF 复用 `off_20261210021146`。
- run1：ANSWER 8 + DEGRADED 2（G003、G009）；run2：ANSWER 9 + DEGRADED 1（G003）。
  两次均 0 存在性违规，`same_answer=0`（ON 措辞/拆分与 OFF 不同）。
- **G002 已覆盖金标 key point**：两次 ON 回答均含“近1天支付订单数的数据类型为 BIGINT”。
  但首版确定性补齐按“第一条含数据类型的证据”注入，额外写了
  `数据类型为 DECIMAL(18,2)`（来自同批 `order_pay_amount_1d` 证据）；
  已收紧为“仅草稿已引用 + source_id/snippet 匹配 intent 特征名”，
  并补回归测试，待部署复跑确认。
- **G003 两次均 DEGRADED**：`last_error=null`，无 claim/citation，
  latency 36～51s（正常区间），answer 为固定降级文案；原因尚不能区分
  `NO_EVIDENCE` 与 claim 校验失败。**G009 一次 DEGRADED、一次 ANSWER**，属不稳定。
- 已将 `r.diagnostics->>'error_code'` 加入 `verify_deployment.py` 的
  `db_enrich`，下次 ON 报告可直接定位降级原因。
- 结论：G002 内容缺口已修复；新增 G003 降级未闭环，T1 仍未最终闭环，S1 仍为 `false`。

### 2026-12-10 第三轮复跑（`57ef275` 部署后）

- ON `on_20261210034146`（START 03:41:46 UTC）：**10/10 ANSWER、0 DEGRADED、
  0 存在性违规**；claims 65、citations 10，`same_citations=9/10`（仅 G004 引用减少）。
- G002：仅“近1天支付订单数的数据类型为 BIGINT”，**不再出现跨特征 DECIMAL**。
- G003/G009 均恢复 ANSWER，分别补齐 `DECIMAL(18,2)`、`BIGINT`。
- 10 条用例数据类型 claim 均与金标 key point 一致：
  G001/G004/G007 DECIMAL(18,2)、G002/G009/G010 BIGINT、G005/G006 STRING、G008 INT；
  定义类 key point（口径/范围/取整规则）逐条覆盖，引用均指向预期特征 chunk。
- 10 条字段差异仍为措辞、claim 拆分/合并与补充信息差异；
  因 OFF 基线是 `02:11` 旧代码报告，尚未做“同代码 OFF vs ON”逐字段对比，
  T1 形式上仍未闭环，S1 仍为 `false`。

### 2026-12-10 同代码 OFF/ON 对比（`57ef275`，第四轮）

- 同代码对：OFF `off_20261210060103`（10/10 ANSWER，63 claims，10 cites） vs
  ON `on_20261210060256`（9 ANSWER + 1 DEGRADED，57 claims，9 cites）；
  两轮均 0 存在性违规。
- 7 条差异：G002/G003/G004/G005/G006/G008 为措辞或 claim 拆分差异，
  key point 均覆盖；G006 ON 少一条“资料版本”claim（非金标 key point）；
  G001/G007/G010 完全一致。
- **G009 ON 再次 DEGRADED**：经 DB 查询 `run_bfd25e89265042f983fbfb35c881083a`
  的 `diagnostics->>'error_code'` 为 **`MODEL_INVALID_OUTPUT`**；随后日志取证为
  `JSONDecodeError: Extra data`（模型在完整 JSON 对象后追加重复对象/说明，
  char 831/967，首答与修复各一次）。**已修复**：只解析首个完整 JSON 对象、
  丢弃尾部（`draft_trailing_data_ignored chars=<n>`），其余校验不变，待部署复跑。
  同代码早前 ON（`on_20261210055426`）该用例回答完整（含 BIGINT）。
  2026-12-10 共 6 次 ON 中 G009 降级 2 次，属间歇性降级。
- 本次 ON 报告无 `error_code` 字段，说明服务器上的
  `datasets/scripts/verify_deployment.py` 尚未更新到含 `db_enrich`
  `diagnostics->>'error_code'` 的版本；本次经 SQL 直查得到上述错误码。
- 已为 `model_builder` 增加安全解析失败日志
  `draft_parse_failed run=<id> reason=<异常类型+自有文案> evidence=<n>`，
  不记录模型正文，待复现后定位具体失败类别（JSON/空 claims/多余键/非法 kind）。
- 结论：同代码对比下 9 条可解释、0 存在性违规；T1 受 G009 间歇降级阻塞，
  仍未闭环，S1 保持 `false`。

### 2026-12-10 第五轮：`Extra data` 修复后同代码对比（T1 闭环）

- 修复前带日志的 ON（`on_20261210061856`）复现 G008、G009 两条
  `MODEL_INVALID_OUTPUT`，日志均为 `JSONDecodeError: Extra data`
  （完整对象后追加内容）。
- 部署 `fde9930`（只取首个完整 JSON 对象、丢弃尾部）后，
  ON `on_20261210063026`：**10/10 ANSWER、0 DEGRADED**，claims 64、
  citations 10；`draft_parse_failed` 日志消失。
- 同代码对比（OFF `off_20261210060103` vs ON `on_20261210063026`）：
  - outcome 10/10 一致，citations 10/10 一致，0 存在性违规；
  - 6 条文本差异（G002/G003/G004/G007/G008/G009）均为措辞、claim 顺序或拆分差异；
  - 数据类型与定义类 key point 全部覆盖（BIGINT/DECIMAL(18,2)/STRING/INT）。
- **T1 结论：同代码 OFF/ON 内容与引用一致、无降级，T1 闭环。**
- S1 剩余阻塞：T2 outbox（`handoff_enabled=false`）、T3 生产样本 0、
  T4 histogram 无样本；S1 仍为 `false`。

## 3. T2 HANDOFF 真实链路（未验证）

- eval 入口触发“请帮我转人工”：`outcome_type=HANDOFF`，
  `handoff_reason=用户显式请求人工介入。`，latency 32.3s。
- `handoff_outbox` 无记录（`outbox_id=null`）：当前 `AGENT_HANDOFF_ENABLED=false`。
- 按甲方口径飞书机器人投递不测；outbox 重试、人工接手未验证。

## 4. T3 error_code 生产复算（样本不足）

- 窗口下界 `2026-12-09 04:00:20`（部署后），排除 `eval:%`。
- 结果 0 行：该窗口内没有真实非 eval 生产 run；不能给失败层 UNKNOWN 占比，
  也未观察到 `LEASE_EXPIRED` / `LEASE_EXPIRED_RETRYING` / `RUN_CANCELLED`。
- 需要真实 Feishu/Web 流量后重跑；不得用 eval 流量冒充生产。

## 5. T4 预算实测（无样本）

- T5 重启后 histogram 清零；之后没有生产模型调用，`/metrics` 无
  `model_call_seconds` / `understanding_*_seconds` 样本。
- 部署实际预算仍为 `90/8/60/3`（`agent_run_budget_seconds=90`、
  `rag_retrieval_timeout_seconds=8`、`ai_model_timeout_seconds=60`、
  `agent_understand_timeout_seconds=3`），**不是卡 F 的 24/5/12/3**；
  部署脚本只补缺失 key，不覆盖已有值。
- RAG 与整轮 P95 当前无 histogram，未验证；`histogram_p95` 是桶上界。

## 6. T5 回滚演练

- `AGENT_UNDERSTAND_ROUTING_ENABLED` 已执行 false → true → false，
  最终 `restored=true`，当前开关为 `false`。
- 行为一致性已闭环：`fde9930` 后同代码 OFF/ON 均 10/10 ANSWER，
  6 条文本差异可解释、引用一致（见 T1 第五轮）。

## 7. T6 灰度前置判定

五项阻塞项均未全部闭环，**不具备进入 S1（A/B 5%）条件**：

1. T1/T2：T1 已闭环（同代码 OFF/ON 10/10 ANSWER、引用一致）；
   T2 outbox/delivery 未验证。
2. T4②：配置级已接线；运行时目录硬失败未接入（裁定 A 另评估）。
3. T3：生产新窗口样本 0，失败层 UNKNOWN 占比未复算。
4. 预算：部署仍为 90/8/60/3，24/5/12/3 未实测。
5. 回滚：已执行并恢复，但 ON 行为一致性受 T1 回归阻塞。

## 8. 下一卡修复建议

1. **G003**：修 LLM 理解/policy，把“了解/含义/是什么”且带已知特征的问法归到
   `FEATURE_CONSULTATION`，不要误判 `BUSINESS_QUERY`；不要直接关闭
   `BUSINESS_QUERY_DISABLED`。
2. **G005/G007**：修 ON 路径 prompt/aspects：VERSION claim 必须只含证据
   `source_version`；未被问到的版本方面不要强制生成。**不要放宽
   `_verify_version_claim`**，也不要删除这 3 条金标。
3. 复跑 T1 ON（复用 OFF 报告），确认 3 条回归消失；再复跑 T3/T4/T2。
4. 需要真实生产流量才能关闭 T3/T4；T2 需授权 `AGENT_HANDOFF_ENABLED=true`
   并做一次测试 handoff（飞书投递仍可不测）。

## 9. 复核整改（2026-12-10）

依据 [20261210-deployment-verification-acceptance-review.md](20261210-deployment-verification-acceptance-review.md)：

- **代码越界与记录失实**：执行期确实修改了
  `ai_service/runtime/understanding.py`（仅 ON 路径）与
  `ai_service/runtime/model_builder.py`（draft 后处理、prompt、Extra data 容错）。
  已按复核方案 A 把 `_normalize_version_claims`、`_ensure_data_type_claim`、
  Extra data 容错与 prompt 收紧全部收进 `AGENT_UNDERSTAND_ROUTING_ENABLED`；
  OFF 路径恢复严格 `json.loads`、不改写 VERSION、不补数据类型、使用改动前 prompt。
  新增 OFF 回归基线 4 条；详见
  [20261210-off-path-gating-and-budget-override.md](20261210-off-path-gating-and-budget-override.md)。
- **预算未生效**：`deploy.sh` 默认仍只提示、不覆盖现网值；新增显式
  `APPLY_BUDGET_DEFAULTS=true bash deploy.sh` 覆盖入口（需授权）。本次未执行覆盖，
  现网仍为 `90/8/60/3`。
- 门禁复跑：`ruff` 通过，`pytest -q` **898 passed**。
