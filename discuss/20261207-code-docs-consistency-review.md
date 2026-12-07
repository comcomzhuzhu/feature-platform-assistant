# 2026-12-07 代码与现行文档一致性校正

> 类型：文档审查与现行文档更新；**未改服务代码、迁移、配置或部署脚本**。
> 完整审查报告：[review/20261207-code-docs-consistency-review.md](../review/20261207-code-docs-consistency-review.md)

## 范围

针对 AI-Service、Session/worker、飞书/会话、数据模型、可观测、CI 与部署文档，核对当前源码和
2026-12-07 已落地变更。历史 `discuss/` 不改写；只修正 `README.md`、`AGENTS.md` 与 `docs/`
中与当前代码冲突或明显过时的描述。

## 已修正的文档契约

1. DESIGN 顶部状态、RAG/模型/加密/飞书验收现状；
2. 当前结构化 claims 引用方式，取代旧 `[S#]` 模型标记说明；
3. 上下文为最近 10 个 Q/A 轮次、最多 20 条 history；RAG query 不自动使用 history；
4. 生成后校验以 Draft/claim/evidence 为主，旧 AnswerService 仅保留非主链路；
5. `tenant_key` 尚未校验，不再声称已实现；
6. 测试数量改为引用最新变更记录 473 passed，不把用例族当实时总数；
7. Prometheus 为可选叠加层、CI 已添加但未实跑；双侧 `/metrics` 与内部 token；
8. `runs_succeeded` 包含 DEGRADED/CLARIFY/DECLINE，不是回答合格率；
9. L1 依赖 KB/BGE-M3/Milvus，不是完全离线；L2 可离线；
10. CLOSED 为终态，群会话按 `chat_id` 复用，同一群新线程也不能重问；
11. README 的身份、模型、卡片联调、指标鉴权与 RAG 验收状态；
12. AGENTS 将 `ai_service/` 纳入正式代码、DoD 与 ruff 范围。

## 待讨论，未擅自修改

- production 是否禁止 `dev_header` 与 placeholder；
- CLOSED 后是否允许同群重开/新建会话与工单；
- 日志中的 chat_id/open_id/union_id 是否按 §13.4 脱敏；
- 是否开放通用 EXISTENCE，及需求草拟 workflow 的产品口径；
- 旧 AnswerService/model_client/retrieval 是否删除；
- 发布 zip 缺 Prometheus 文件、verify.sh 不支持 JWT；
- 失败/重试指标标签与 CI Python 版本等工程一致性问题。

上述事项的证据、严重度、选项和排除的疑似误报见完整 review 报告。

## 验证与限制

- 本次只改 Markdown/AGENTS，未运行服务测试；对现行文档内部链接和已知密钥片段做了检查。
- 未连接真实 PostgreSQL/Milvus/飞书，未执行 Docker/GitHub Actions。
- 473 passed 来自 `20261207-metrics-prometheus-integration.md` 的沙箱外实测记录，
  不是本次文档审查重新执行的结果。
