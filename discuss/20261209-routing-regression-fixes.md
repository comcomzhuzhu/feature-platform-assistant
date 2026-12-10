# ON 路由两类回归修复（2026-12-09）

> 依据：任务卡 H 部署验证 T1。ON 模式 10 条金标中 3 条 ANSWER→DEGRADED：
> G003 `BUSINESS_QUERY_DISABLED`；G005/G007 `VERSION_TEXT_MISMATCH`。
> 本变更只修这两类回归，不改 claims 校验器、不改 `CONTRACT_VERSION`/`AgentEventType`。

## 1. 根因

- **G003**（「我想了解下近7天退款金额」）：ON 的 LLM 理解判成 `business_query`，
  策略层按设计在检索前返回 `BUSINESS_QUERY_DISABLED`（model/tool 调用均为 0）；
  规则模式判为 `feature_consultation` 并正常回答。
- **G005/G007**：`claims.py::_verify_version_claim` 会移除证据 `source_version`
  和固定连接词，剩余任何字符都报 `VERSION_TEXT_MISMATCH`。ON 的 VERSION claim
  多写了内容（repair 后仍失败）；事件只存 claim_id/evidence_ids，不存 claim 原文。

## 2. 变更

### 2.1 G003：定义类问法不再误判 business_query

- `understanding.py` prompt 增加规则：
  “了解/含义/是什么/介绍/口径”+ 特征或指标 → `feature_consultation`；
  只有“查一下…是多少”等显式数值查询才用 `business_query`。
- 新增确定性 `_normalize_understanding`：
  - 仅当 `task_intent=business_query`；
  - 问题含定义措辞（了解/含义/是什么/什么意思/介绍/口径/定义/怎么算/如何计算/怎么计算/怎么统计/计算方式/怎么得出/如何得出）；
  - 且不含显式数值查询措辞（查一下/查询一下/查询结果/统计一下/统计结果/统计值/是多少/数值/给我看/拉数/跑数）；
  - 改为 `feature_consultation`。
  - 真实数值查询保持 `business_query`；不直接关闭 `BUSINESS_QUERY_DISABLED`。
- 2026-12-10 补丁：G008「用户近7天活跃天数是怎么算的？」暴露“怎么算/如何计算”
  未在定义措辞内；已补齐，并把宽泛的“查询/统计”从数值查询措辞中移除，
  避免“查询含义/怎么统计”被误判为数值查询。

### 2.2 G005/G007：VERSION claim 归一到证据版本

- `model_builder.py` 在 `AnswerDraft` 解析后新增 `_normalize_version_claims`：
  - 只处理 `ClaimKind.VERSION`；
  - 收集该 claim 绑定 evidence 的 `source_version`；
  - 文本归一为 `资料版本为 <v1>、<v2>`；无版本证据时不改写。
- prompt 同步强调：不得添加“当前/最新/有效/更新”等词，不得写证据外版本。
- **未修改** `ai_service/contracts/claims.py`，未放宽 `VERSION_TEXT_MISMATCH`。

### 2.3 G002：证据数据类型补齐

- `model_builder.py` 在 draft 解析后新增 `_ensure_data_type_claim`：
  - 扫描证据 snippet 的“数据类型：X”（兼容“数据类型为 X”）；
  - 若所有 claim 文本都未覆盖该基础类型（如 `BIGINT`、`DECIMAL`），
    补一条 `DEFINITION` claim，绑定该证据 `evidence_id`；
  - 已有数据类型 claim 时不重复；插在 VERSION claim 之前。
- prompt 增加：定义类问题若证据含“数据类型：X”，必须写出“数据类型为 X”。
- 只补金标 key point 数据类型，不改其他 claim、不放宽校验器。
- **2026-12-10 复跑修正**：首版按“第一条含数据类型的证据”补齐，
  G002 同批检索到 `order_pay_amount_1d` 时多写了 `数据类型为 DECIMAL(18,2)。`，
  与所问 `order_cnt_1d`（BIGINT）不一致。收紧为：
  - 只处理草稿已引用的证据；
  - 只处理 `source_id` 或 snippet 含 intent 特征名（`normalized_feature_ref`/
    `feature_ref`）的证据；拿不到特征名时不补；
  - claim 文本带特征名：`<feature_ref> 的数据类型为 X。`；
  - prompt 同步要求“只写当前问题特征的数据类型，不得写入其他特征的数据类型”。
- 实测（2026-12-10）：`e656ee4` 部署后 ON 出现 G003/G009 降级；`57ef275`
  收紧部署后第三轮 ON 为 10/10 ANSWER、0 DEGRADED、0 存在性违规，
  9 条用例由模型自行写出数据类型，G002 仅保留 BIGINT，跨特征 DECIMAL 已消除。

### 2.4 G009 间歇降级诊断（MODEL_INVALID_OUTPUT）

- 2026-12-10 同代码 ON 对比中 G009 降级；DB 查询 `diagnostics->>'error_code'`
  为 `MODEL_INVALID_OUTPUT`：模型首次输出与唯一一次修复输出都无法通过
  `AnswerDraft` 严格解析（`_parse_draft`），不是 `NO_EVIDENCE`，也不是 claim 校验失败。
- 原有解析失败不区分原因（JSON 错误、claims 为空、多余顶层键、非法 kind 等）。
  新增 `model_builder` 安全日志：
  `draft_parse_failed run=<id> reason=<异常类型+自有文案> evidence=<n>`；
  - `ValidationError` 只记异常类型，避免 pydantic 消息携带输入值入日志；
  - 不记录模型正文，不改变 `MODEL_INVALID_OUTPUT` 错误码与一次修复语义。
- 根因（2026-12-10 日志取证）：`draft_parse_failed ... reason=JSONDecodeError:
  Extra data: line 1 column 832/967`，模型在一个完整 JSON 对象后追加了重复对象
  或说明文本；首答与修复各一次，故整轮 `MODEL_INVALID_OUTPUT`。
- 修复：`_decode_first_json` 使用 `JSONDecoder.raw_decode` 解析首个完整对象，
  尾部内容仅告警 `draft_trailing_data_ignored chars=<n>` 并丢弃；
  `claims` 非空、kind、evidence_ids、VERSION/数据类型等校验全部不变。
- 限制：只容忍“对象后有多余内容”，不改变截断 JSON、空 claims、非法 kind 等
  既有拒绝语义。

## 3. 契约与边界

- 未改 `CONTRACT_VERSION`、`AgentEventType`、claims/存在性门禁、workflow 映射。
- `UnderstandingShadow` 的 fallback/超时/指标语义不变；新增纠偏只作用于成功解析的 understanding。
- `AnswerDraft` 的 VERSION claim 文本会被确定性归一；其他 claim 不动。
- 若 LLM 未抽取 feature mention，G003 纠偏后可能走澄清而非回答；需部署后复跑确认。

## 4. 测试

新增 10 条：

- `tests/test_understanding_shadow.py`：
  - 定义措辞 + `business_query` → 归一为 `feature_consultation`；
  - “用户近7天活跃天数是怎么算的？” → 归一为 `feature_consultation`；
  - “查一下…是多少”保持 `business_query`。
- `tests/test_ai_service_metrics.py`：
  - VERSION claim “资料版本为 v1，当前有效”归一为“资料版本为 v1”；
  - 证据含“数据类型：BIGINT”且草稿未覆盖时补 claim（带特征名）；
  - 已有数据类型 claim 时不重复补；
  - 同批检索含其他特征 DECIMAL 时不得注入当前回答（G002 回归）。
- `tests/test_structured_draft_builder.py`：
  - 解析失败日志只含异常类型，不含模型正文；
  - 完整对象后追加重复对象 → 取首个对象；
  - 完整对象后追加说明文本 → 取首个对象。

执行：

```text
ruff check feature_assistant ai_service tests datasets
All checks passed!

pytest -q tests/test_structured_draft_builder.py
31 passed

pytest -q
894 passed, 2 warnings
```

合计 **894 passed**（884 基线 + 10 新增）。

## 5. 未验证 / 下一步

1. 2026-12-10 已部署 `57ef275` 并复跑 ON：10/10 ANSWER、0 DEGRADED、
   0 存在性违规；G002 只保留 BIGINT、不再出现 DECIMAL；G003/G009 均恢复 ANSWER。
   G009 在同代码对比中偶发 DEGRADED，已定位 `error_code=MODEL_INVALID_OUTPUT`，
   日志显示为 `JSONDecodeError: Extra data`（对象后追加内容）；已改为取首个
   完整 JSON 对象并丢弃尾部，部署 `fde9930` 后 G008/G009 恢复，
   同代码 OFF/ON 均 10/10 ANSWER，T1 闭环。
2. 同代码 OFF 基线已补跑（`off_20261210060103` vs `on_20261210060256`）：
   6 条文本差异可解释、0 存在性违规；G009 ON 间歇 DEGRADED，
   详见 [20261209-deployment-verification.md](20261209-deployment-verification.md)
   第四轮，T1 仍未闭环。
3. T2 outbox（`AGENT_HANDOFF_ENABLED=false`）、T3 生产样本、T4 histogram 样本
   仍按卡 H 记录处理，本次未改变。

## 6. 2026-12-10 复核整改

- 验收复核指出：`_normalize_version_claims`、`_ensure_data_type_claim` 与
  `Extra data` 容错、prompt 收紧会无条件改变 OFF 路径。
- 已全部收进 `routing_fixes_enabled`（由 `AGENT_UNDERSTAND_ROUTING_ENABLED` 驱动）：
  OFF 路径恢复严格 `json.loads`、不改写 VERSION、不补数据类型、使用改动前 prompt；
  ON 路径保留上述修复。
- 详见 [20261210-off-path-gating-and-budget-override.md](20261210-off-path-gating-and-budget-override.md)。
