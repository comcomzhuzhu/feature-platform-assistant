# 关闭非 EXISTENCE 的存在断言文本门禁（2026-12-11，用户裁定）

> 背景：联调中“社区内容点击特征的口径是什么”返回
> `DEGRADED(CLAIM_VERIFICATION_FAILED)`，诊断 `detail=EXISTENCE_TEXT_ASSERTION`。
> 证据本身正常（RAG 5 条命中均为 `trust=trusted`、`visibility=INTERNAL`、有 `doc_version`，
> `MANUAL` 在来源范围），是模型在口径 claim 里夹带了“存在”类措辞被文本门禁拦截。
> 用户 2026-12-11 裁定：**关闭该限制**。

## 1. 变更

- `ai_service/verification/verifier.py`
  - `ClaimVerifier.__init__(*, existence_text_gate: bool = True)`；
  - `CONSULTATION` 校验改为 `text_gate=self._existence_text_gate`；
  - 默认值保持 `True`，避免影响既有单元测试与显式开启方。
- `ai_service/settings.py`
  - 新增 `agent_existence_text_gate_enabled: bool = False`（按用户裁定默认关闭）；
  - 新增环境变量 `AGENT_EXISTENCE_TEXT_GATE_ENABLED`，已同步 `.env.example` /
    `.env.production.example`。
- `ai_service/app.py`
  - `ClaimVerifier(existence_text_gate=settings.agent_existence_text_gate_enabled)`，
    生产装配默认关闭。
- `datasets/scripts/check_agent_replay.py`
  - 回放显式使用 `existence_text_gate=False`，与生产装配一致。
- 文档：`docs/AI_SERVICE.md` §8/§11、`docs/agent-runtime-selection.md` §8 注明开关与默认值。

## 2. 明确未放宽的部分

关闭的只是**非 EXISTENCE claim 的文本门禁**。以下仍然生效：

- `EXISTENCE` claim 只能绑定 `CATALOG_RECORD` / `CATALOG_COVERAGE`（`EXISTENCE_BINDING`）；
- 证据子集、`source_version`、visibility、trust、来源范围校验；
- 生成层仍拒绝 `kind=existence` 与 `不存在 / 已存在 / 已收录 / 已登记 / 存在于` 等固定禁止词；
  本次未改生成层禁止项（若后续仍被生成层拦截，再单独评估）；
- `EXISTENCE` 问题仍需权威目录（mock/真实）才能回答，RAG 不能推断不存在。

## 3. 风险与回滚

- 风险：咨询类回答可能基于 RAG 证据自行表述“该特征存在”，不再被文本门禁拦截；
  但不能改变 `EXISTENCE` 模板的目录绑定与否定结论约束。
- 回滚：生产 env 设 `AGENT_EXISTENCE_TEXT_GATE_ENABLED=true` 即恢复门禁，无需改代码。

## 4. 测试

- `tests/test_verification_target.py`
  - 保留原用例 `test_non_existence_claim_with_existence_assertion_is_rejected`（默认开启仍拦截）；
  - 新增 `test_existence_text_gate_can_be_disabled`：关闭后同一草稿返回 `ANSWER`；
  - 新增 `test_production_settings_disable_existence_text_gate`：生产默认 `False`。
- 定向：`tests/test_verification_target.py tests/test_agent_runtime_target.py tests/test_understanding_main_chain.py`
  **45 passed**；ruff 全绿。

## 5. 部署与验证

- 需要重新构建/重启 ai-service 后生效；本次未改部署机、未重启。
- 生效后重测“社区内容点击特征的口径是什么”，预期不再因 `EXISTENCE_TEXT_ASSERTION` 降级。
