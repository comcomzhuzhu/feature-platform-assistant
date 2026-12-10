# R5：校验与渲染

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8（verification / render）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R5。
> 前置：R5a 生成层（`execution/generation.py`）。
> 性质：整体重写第六张刀卡。只判定与渲染，不接线 runtime、不触发第二次生成。

## 1. 范围

- 新增 `ai_service/verification/existence_gate.py`：存在断言文本门禁（从旧
  `contracts/claims.py` 重写迁入，不 import 旧模块）；
- 新增 `ai_service/verification/verifier.py`：`ClaimVerifier`、`VerificationCode`，
  输出 `contracts/outcome.py` 的 `Outcome`；
- 新增 `ai_service/render/templates.py`：所有固定文案、错误码模板与引用上限；
- 新增 `ai_service/render/renderer.py`：`AnswerRenderer`、`RenderedAnswer`、
  `RenderedCitation`；
- 不 import 旧 `contracts/agent.py` / `claims.py` / `runtime/model_builder.py`。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `ClaimVerifier.verify(execution, generation, request)` | 返回 `Outcome`；不调模型、不重试生成 |
| `VerificationCode` | `EVIDENCE_SUBSET` / `RESTRICTED_EVIDENCE` / `UNTRUSTED_EVIDENCE` / `MISSING_SOURCE_VERSION` / `SOURCE_NOT_APPROVED` / `SCOPE_EMPTY` / `EXISTENCE_BINDING` / `EXISTENCE_TEXT_ASSERTION` |
| `has_unverified_existence_assertion(text)` | 非 EXISTENCE claim 的存在断言门禁 |
| `AnswerRenderer(max_citations=5).render(outcome, execution)` | 返回 `RenderedAnswer`（文本、引用、截断数、丢弃 claim 数） |
| `RenderedCitation` | `marker` / `evidence_id` / `source_type` / `source_id` / `source_version` |

## 3. Verification 语义

- **模板路径**：CLARIFY / DECLINE / HANDOFF 直接产出非事实 Outcome（无 draft/evidence）；
  SMALLTALK 产出确定性 ANSWER（USER_INPUT 证据 + 固定问候模板）；EXISTENCE / SOP 由
  固定模板构造确定性 claim，再走同一证据校验；
- **EXISTENCE claim**：只能绑定 `CATALOG_RECORD` / `CATALOG_COVERAGE`；正向结论绑定
  目录记录，否定结论绑定覆盖快照；
- **非 EXISTENCE claim**：执行存在断言文本门禁（NFKC、去零宽/引用标记/URL、展开英文
  否定缩约、按主句检查谓词；条件句/通用方法句/“不能据此推断”放行）；
- **证据校验**：claim 引用的 evidence 必须存在（子集）、`source_version` 非空、
  `visibility != RESTRICTED`、`trust != unverified`、来源在 principal 白名单内、
  范围非空；
- **R4 状态语义**：`FAILED` / `COVERAGE_NOT_REPORTED` / `DENIED` / `TIMEOUT`
  一律按错误码降级，不当空结果、不当无权限即无数据；
- **生成层结果**：`skipped` 不是失败；`draft=None` + `MODEL_INVALID_OUTPUT` /
  `MODEL_UNAVAILABLE` 才降级；
- **repair 预算**：校验层不调用生成模型；校验失败直接 `DEGRADED`（
  `CLAIM_VERIFICATION_FAILED`，`diagnostics.detail` 记录具体门禁），不保存半可信答案。

### Outcome 映射

| 输入 | Outcome |
| --- | --- |
| CLARIFY 计划 | `CLARIFY`，`diagnostics.clarification_question` 为固定问题 |
| DECLINE 计划 | `DECLINE`，`diagnostics.deny_reason` |
| HANDOFF 计划 | `HANDOFF`，`handoff_reason` |
| SMALLTALK 计划 | `ANSWER` + USER_INPUT 证据 + 固定问候模板（renderer 不引用） |
| EXISTENCE 命中 | `ANSWER` + EXISTENCE claim 绑定目录记录 |
| EXISTENCE 完整未命中 | `ANSWER` + EXISTENCE claim 绑定覆盖快照 |
| EXISTENCE 覆盖不足/超时/拒绝 | `DEGRADED` + 上游错误码 |
| SOP 命中 | `ANSWER` + USAGE claim 绑定 SOP 证据 |
| SOP 空结果 | `DEGRADED(SOP_NOT_FOUND)` → 固定「暂无流程记录」 |
| CONSULTATION 成功 | `ANSWER` + 已验证 draft/evidence |
| CONSULTATION 生成失败/校验失败 | `DEGRADED(MODEL_* / CLAIM_VERIFICATION_FAILED)` |

## 4. Render 语义

- **ANSWER（CONSULTATION）**：只拼接已验证 claims；`[S#]` 按首次引用顺序生成；
  默认最多 5 条引用，超出截断并记录 `truncated_citations`；引用被截断且 claim
  没有任何保留引用的，整条 claim 丢弃并记录 `dropped_claims`；
- **存在性模板**：查询对象、结论、快照版本、结论范围、下一步、依据；
  正向引用 `CATALOG_RECORD`，否定引用 `CATALOG_COVERAGE`；
- **SOP 模板**：只使用 `SOP_RECORD` 证据，按行编号为步骤/要点；无记录明确
  「暂无流程记录」，不拼接其他来源；
- **CLARIFY**：输出服务端固定 `ClarificationQuestion`；
- **DECLINE / HANDOFF / DEGRADED / SMALLTALK**：全部使用固定模板，忽略模型自由文案；
- **错误码模板**：覆盖 `INSUFFICIENT_COVERAGE`、`CATALOG_MISSING_SNAPSHOT`、
  `COVERAGE_NOT_REPORTED`、`SCOPE_EMPTY`、`*_SCOPE_DENIED`、`*_DENIED`、
  `MODEL_INVALID_OUTPUT`、`MODEL_UNAVAILABLE`、上游超时/不可用/限流/非法响应等；
  未知码也有固定兜底文案；
- renderer 不读取证据正文以外的内容，不生成新事实；consultation 回答只包含
  claim 文本与引用标记。

## 5. 测试

- `tests/test_verification_target.py`（19 个）：CONSULTATION 校验、存在性正/负绑定、
  覆盖不足/快照缺失/拒绝/超时降级、仅 RAG 证据的存在性拒绝、生成失败与执行失败、
  RESTRICTED/unverified/未授权来源/未知 evidence/存在断言门禁、非事实模板、
  SMALLTALK、SOP 命中与空结果、伪造 Outcome 契约拒绝；
- `tests/test_render_target.py`（31 个）：引用上限与丢弃 claim、多证据标记、
  未引用证据不进入文本、11 个降级码模板、5 个 DECLINE 模板、4 个 HANDOFF 模板、
  固定澄清问题、存在性正/负模板、SOP 步骤模板与无记录、SMALLTALK、非法引用上限、
  未知码兜底。

## 6. 实测状态

- ruff：通过；
- 新增测试 50 passed；全量 pytest 结果见提交记录。

## 7. 未验证项

- 未接线 runtime/R6；HTTP 端点仍走旧链路；
- SMALLTALK 的 USER_INPUT 证据使用 `MANUAL` 作为通用来源占位，真实来源维度待产品确认；
- SOP 证据目前只有文本 snippet，渲染按行编号；结构化 SOP 字段（责任角色/入口/必填项）
  未进入 Evidence 契约；
- 引用“相关性”实际按 claim 首次引用顺序，Evidence 无 score 字段；
- 存在断言门禁从旧实现迁入，未用新金标重新评估误杀率；
- 未做跨层端到端（理解 → 策略 → 执行 → 生成 → 校验 → 渲染）联调。
