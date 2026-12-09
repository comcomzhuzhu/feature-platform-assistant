# 任务卡 G 执行：T4② 配置级 handoff、error_code 残余与指标分位数（2026-12-09）

> 范围：`ai_service/runtime/policy.py`（仅 handoff 触发与文案）、
> `ai_service/runtime/driver.py`（仅 `decide` 传参与可用性判定）、
> `ai_service/metrics.py`（histogram）、`feature_assistant/models/enums.py`（新增 `FailureCode`）、
> `feature_assistant/services/run_service.py` 与 `conversation_service.py`（仅 error_code / cancel_reason 写入）、
> `docs/DESIGN.md` §13.3/§13.7、`tests/`、`docs/CODE_GUIDE.md`、本文件。
> 不改路由语义、claims/存在性门禁、`CONTRACT_VERSION`、`AgentEventType`；不放量。

## 1. 开卡与裁定

- 开工 HEAD：`3931c71`（仅记录）；工作树含其他会话的 `deploy/build_deploy_zip.py`、
  `docs/PACKAGING.md`、`deploy/package.ps1`，本卡未触碰。
- 开卡门禁：`ruff check feature_assistant ai_service tests datasets` → `All checks passed!`；
  `pytest -q` → `874 passed`。
- 甲方裁定：T2 **A 授权**（仅 error_code / cancel_reason 写入与枚举）；
  T4② **A 仅配置级**；T3 **A histogram bucket**。

## 2. T1：T4② 按裁定 A 落地

- 触发条件：`risk is HIGH and not catalog_available`，不再要求 `retrieval_available=False`。
- 文案：`HANDOFF_UNAVAILABLE = "高风险问题在特征目录不可用时转人工。"`
- `driver._catalog_available()` 口径（静态、不做运行时硬失败探测）：
  - 配置级：`settings.agent_query_feature_enabled` 为真且 `catalog_base_url` 非空；或
  - 装配级：工具注册表中 `query_feature` 工具存在且 `spec.enabled` 为真
    （测试注入与显式装配场景）。
- driver 的 **4 处** `PolicyEngine.decide` 调用点全部传 `catalog_available=self._catalog_available()`：
  `_drive` 的 ROUTE 后调用、`_route_intent` 的规则快路径、规则 fallback、LLM 理解路径。
- 行为：
  - 高风险 + 目录未配置/未装配 → `HANDOFF_UNAVAILABLE`，不调用 RAG/模型；
  - 目录已装配/enabled 时不再因该条件误触发；
  - ①显式转人工、③连续澄清失败 ≥2 不变；
  - 存在性门禁不变：仍只认权威目录 + 完整 coverage + 快照。
- 既有用例 `test_existence_disabled_catalog_degrades_without_rag_or_model` 改为
  `..._hands_off_without_rag_or_model`：这是 T4② 的预期行为变化，不是放宽断言；
  仍断言 `knowledge.calls == 0`、`draft.seen_evidence == []`。
- 新增测试：`tests/test_policy_handoff_catalog.py` 3 条（文案、4 处传参、配置/装配级判定）；
  `tests/test_policy_engine.py` 新增“目录可用但 RAG 不可用不误触发”并保留“目录不可用即触发”。

## 3. T2：error_code 残余两处

- `feature_assistant/models/enums.py` 新增 `FailureCode`：
  `LEASE_EXPIRED` / `LEASE_EXPIRED_RETRYING` / `RUN_CANCELLED`；只增不改语义。
- `RunService.expire_stale_runs`：
  - 重试中过期：`diagnostics.error_code=LEASE_EXPIRED_RETRYING`、
    `cancel_reason=RETRY_SCHEDULED`，仍创建下一 attempt、turn 置 QUEUED；
  - 重试耗尽：保持 `LEASE_EXPIRED`；
  - `RUN_FAILED` 事件 payload 的 `error_code` 与上述分支一致。
  - 公开影响：重试中过期 run 的 `last_error` 现在返回 `LEASE_EXPIRED_RETRYING`
    （`schemas._public_error_text` 优先结构化码）；`tests/test_run_attempts.py` 同步。
- `ConversationService._close_turns`：对关闭 turn 的 QUEUED run 逐条条件 UPDATE，
  写 `error_code=RUN_CANCELLED`，并按目标状态写
  `cancel_reason=TURN_CANCELLED` 或 `TURN_SUPERSEDED`；仍不覆盖已 RUNNING/已结算 run。
- 新增测试：`tests/test_run_error_code_settlement.py` 2 条
  （重试中过期、批量取消），断言状态、码、原因与下一 attempt。

## 4. T3：histogram 与 P95/成本口径

- `ai_service/metrics.py`：
  - `model_call_seconds`、`understanding_shadow_seconds` 及
    `understanding_routing_<provenance>_seconds` 增加累计 bucket；
  - bucket 边界：`0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 12, 20, 30` 秒；
  - 导出保持 `<name>_count` / `<name>_sum`，新增 `<name>_bucket{le="..."}`
    与 `le="+Inf"`；上述指标 `# TYPE` 为 histogram，其余仍 summary；
  - 新增 `histogram_p95(name, **labels)`：返回累计 bucket 达到 95% 的上界，
    非 histogram/无样本/超过最大有限 bucket 返回 `None`；
  - `ALLOWED_LABELS` 未变，未登记维度仍抛 `ValueError`。
- P95 口径：Prometheus `histogram_quantile(0.95, sum by (le) (rate(<name>_bucket[5m])))`；
  本地可用 `histogram_p95`（桶上界，非插值）。
- 按 run 成本口径：同窗口 `model_tokens_total` / `understanding_*_tokens_total`
  分别除以 Session 侧结算 run 数（`runs_succeeded_total + runs_failed_total`）；
  不把 `run_id` 作为标签。
- 新增测试：`tests/test_ai_service_metrics_histogram.py` 4 条
  （bucket/count/sum 导出、P95 上界、非 histogram 仍 summary、未知维度回归）。

## 5. 公开接口 / 契约变化

- `HANDOFF_UNAVAILABLE` 文案变更；`PolicyEngine.decide` 签名未变，
  `retrieval_available` 保留但不再影响 ②。
- driver 新增 `_catalog_available()`；4 处 `decide` 传参新增 `catalog_available`。
- `FailureCode` 新枚举；`Run.diagnostics` 新增稳定码与 `cancel_reason` 组合。
- `/metrics` 新增 `_bucket` 与 histogram TYPE；既有 counter `_total`、
  `_count` / `_sum` 契约不变；有界维度校验不变。
- 未改 `CONTRACT_VERSION`、`AgentEventType`、claims/存在性门禁、路由语义。

## 6. 验证

```text
ruff check feature_assistant ai_service tests datasets
All checks passed!

pytest -q
884 passed, 2 warnings in 46.30s
```

定向：`tests/test_agent_catalog_orchestration.py`、`test_agent_driver.py`、
`test_understanding_routing.py`、`test_run_attempts.py`、
`test_run_error_code_settlement.py`、`test_policy_engine.py`、
`test_policy_handoff_catalog.py` 共 116 条通过。

不可改文件 sha256 前 12 位复核（与卡内一致）：

```text
ai_service/contracts/claims.py c1095b78fe93
ai_service/runtime/workflows.py 2f01d49aad60
ai_service/runtime/intent.py acae7034ad30
datasets/intent/intent_cases.jsonl 887196a79466
```

## 7. 限制与未验证

- 运行时目录硬失败未接入 handoff（裁定 A 明确另评估）；本卡只做配置/装配级。
- P95 与成本口径已可查，但**未在部署环境抓取验证**；histogram 为进程内、重启清零，
  精确分位数仍需时序库；`histogram_p95` 是桶上界。
- T2 两处新码只对**新产生** run 生效；已用 DB UTC 最近 2 小时窗口复算：
  6 冒烟 + 33 全量 = 39 run，ANSWER/UNKNOWN 19 + DEGRADED 20
  （MODEL_INVALID_OUTPUT 4 / RAG_TIMEOUT 1 / VERSION_TEXT_MISMATCH 15），
  失败层 UNKNOWN `0/20=0%`；旧 10 条 EXPIRED 与 17 条 `SUCCEEDED/NULL` 不追溯。
- 时区：Windows 评测脚本的 `eval_start_utc` 实为本地时间（UTC+8），
  不能直接当 DB UTC 边界；DB `now()` 为 UTC，本次以相对窗口为准。
- 真实飞书/Web 端到端与 HANDOFF 投递/outbox 恢复不在本卡范围。
- 重试中过期 run 的公开 `last_error` 由 `lease expired` 变为
  `LEASE_EXPIRED_RETRYING`，属于归因所需的可见变化。

## 8. 给下一卡的交接

1. **新基线**：`884 passed`、ruff 全绿；不可改文件哈希与卡内一致；
   本卡修改/新增文件哈希见提交记录与回报。
2. **接口变化**：`HANDOFF_UNAVAILABLE` 文案与 ② 触发条件；`_catalog_available`
   为配置/装配级；`FailureCode` 三值；`/metrics` 三个耗时族新增 `_bucket`；
   `CONTRACT_VERSION`、`AgentEventType` 未变。
3. **剩余阻塞**：T4② 配置级已可达，运行时目录硬失败仍按裁定 A 另评估；
   T2 新码已落地，DB UTC 最近 2 小时复算失败层 UNKNOWN `0/20=0%`（39 run）；
   P95/成本需部署抓取；T3 端到端、HANDOFF 投递与预算实测仍属卡 H 的部署验证项。
