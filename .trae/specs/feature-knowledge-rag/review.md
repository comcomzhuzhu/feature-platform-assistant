# 特征口径 RAG 闭环 - Independent Review

- [x] CP-R1: 多来源资料转换、版本和可信度符合契约
  - **Type**: `rule`
  - **Covers**: AC-1、TR-1.1–1.3、TR-2.1–2.4
  - **Evidence**: 离线测试与样例 dry-run 已通过；R1 未发现阻断问题。

- [x] CP-R2: `/retrieve` 的过滤表达式、字段和错误语义可用于真实 Milvus
  - **Type**: `rule`
  - **Covers**: AC-2、AC-4、TR-3.1–3.4、TR-4.1–4.4
  - **Evidence**: I-1 已修复；精确表达式测试与真实 Milvus 五类来源过滤查询通过；R2 独立复核 pass。

- [x] CP-R3: 模型生成、claim 校验和版本/引用一致性可靠
  - **Type**: `rule`
  - **Covers**: AC-3、AC-4、TR-5.1–5.4、TR-6.1–6.2
  - **Evidence**: I-2 已修复；版本一致/伪造版本测试通过；R2 独立复核 pass。

- [x] CP-R4: 外部调用受 deadline 约束且失败安全降级
  - **Type**: `rule`
  - **Covers**: NFR-1、NFR-2、AC-4、TR-6.2–6.3
  - **Evidence**: I-3 已修复；timeout 收缩、低预算跳过 repair 测试通过；R2 独立复核 pass。

- [ ] CP-R5: 配置、文档、依赖与测试证据可重复
  - **Type**: `rule`
  - **Covers**: AC-6、TR-7.1–7.3
  - **Evidence**: 双仓库文档、env 模板、Ruff 和离线测试已执行；完整 Alembic pytest 受沙箱限制，真实外部验收归 Task 8。

- [ ] CP-U1: 真实资料检索和回答质量达到首批可用标准
  - **Type**: `rubric`
  - **Covers**: AC-5、TR-8.2
  - **Scale**: 1-5
  - **Anchors**: 1 = 多数无命中或无依据；3 = 显式特征名基本命中但边界/别名有明显漏召回；5 = 10 条以上样本目标证据稳定 top5，事实、版本、引用和来源优先级均可靠
  - **Pass Threshold**: >= 4
  - **Evidence**: 尚未提供真实内部资料和 10 条评测集；该项未评分。

## Review History

### Review R1
- **Result**: `fail`
- **Evidence**: 独立只读评审跨项目核对 schema、Milvus 表达式、claim verifier 和 deadline；确认 1 个 P0、2 个 P1。
- **Findings**:
  - I-1（P0，actionable）：`_in_expr` 将已经 JSON 序列化的数组再次包裹，生成 `in [["MANUAL"]]`；默认非空来源范围会使检索 503。
  - I-2（P1，actionable）：VERSION claim 只校验证据存在和有版本，不校验正文版本值，可生成带真实引用的错误版本号。
  - I-3（P1，actionable）：第二次模型 repair 仍使用完整 15 秒超时，可能超过 Agent/Session deadline。
- **Resume When**: 三项修复及回归完成后，由新的独立评审复核。

### Review R2
- **Result**: `pass`（仅针对 R1 的 I-1/I-2/I-3 修复复核）
- **Evidence**: 新的独立只读评审逐项确认三项均 pass；修复后相关合并测试 127 passed、全量 Ruff passed，真实 Milvus 过滤查询与真实 qwen-flash + AgentDriver 冒烟通过。
- **整体验收状态**: `blocked`（不是代码评审 fail）：AC-5 的至少 10 条真实内部样本质量评分未做；AC-3 的 Session/PostgreSQL/飞书或网页端到端未做；AC-6 的完整 Alembic pytest 因当前沙箱文件 SQLite DDL 限制未通过。上述事项需外部资料、正常测试环境或渠道条件，不能用局部测试替代。
