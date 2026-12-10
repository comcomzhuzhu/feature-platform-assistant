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

## 3. 契约与边界

- 未改 `CONTRACT_VERSION`、`AgentEventType`、claims/存在性门禁、workflow 映射。
- `UnderstandingShadow` 的 fallback/超时/指标语义不变；新增纠偏只作用于成功解析的 understanding。
- `AnswerDraft` 的 VERSION claim 文本会被确定性归一；其他 claim 不动。
- 若 LLM 未抽取 feature mention，G003 纠偏后可能走澄清而非回答；需部署后复跑确认。

## 4. 测试

新增 4 条：

- `tests/test_understanding_shadow.py`：
  - 定义措辞 + `business_query` → 归一为 `feature_consultation`；
  - “用户近7天活跃天数是怎么算的？” → 归一为 `feature_consultation`；
  - “查一下…是多少”保持 `business_query`。
- `tests/test_ai_service_metrics.py`：
  - VERSION claim “资料版本为 v1，当前有效”归一为“资料版本为 v1”。

执行：

```text
ruff check feature_assistant ai_service tests datasets
All checks passed!

pytest -q tests/test_understanding_shadow.py tests/test_ai_service_metrics.py \
  tests/test_understanding_routing.py tests/test_policy_engine.py
44 passed

pytest -q
888 passed, 2 warnings in 41.85s
```

合计 **888 passed**（884 基线 + 4 新增）。2026-12-10 高负载时曾出现既有测试
模块级 `NOW+60s` 截止时间抖动；负载恢复后单进程全量 888 全过，分片（827 + 61）
也全过。`--durations` 最慢单测 4.25s，无新增慢用例。

## 5. 未验证 / 下一步

1. 部署新镜像后只重跑 ON（复用现有 OFF 报告），确认 G003 恢复 ANSWER、
   G005/G007 不再 `VERSION_TEXT_MISMATCH`；再跑 `post` 更新门禁。
2. 若 G003 变成 CLARIFY（LLM 未给 feature mention），补 mention 抽取或规则回退。
3. T2 outbox（`AGENT_HANDOFF_ENABLED=false`）、T3 生产样本、T4 histogram 样本
   仍按卡 H 记录处理，本次未改变。
