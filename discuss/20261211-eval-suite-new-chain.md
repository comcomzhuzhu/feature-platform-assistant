# L3 接口评测适配新链路（2026-12-11）

> 目标：把之前的接口驱动评测（`run_eval_suite.py`）改到当前 Agent Runtime，
> **评测起点不使用飞书**（走内部评测端点），一条命令可跑出报告。
> 依据：`docs/EVAL_SYSTEM.md` §7/§8。

## 1. 适配内容

| 项 | 旧实现 | 新实现 |
| --- | --- | --- |
| Recall@5 取数 | 读 `RAG_RETRIEVAL_FINISHED.payload.candidates`（新链路已不再上报） | `_retrieved_evidence()` 从落库 `answer_claims` 的引用证据反推前 5 条；匹配 `feature_id/feature_name/source_id/title`；报告注明 `recall_at_5_basis=cited_evidence` |
| 引用正确率 | 只看 `source_id/title` | 保持；同时支持金标 `source_ids` |
| 契约版本 | 硬编码 `2026-12-08` | `ai_service.CONTRACT_VERSION`（当前 `2026-12-10`） |
| prompt 版本 | 硬编码 `structured-claims-v1` | `GENERATION_PROMPT_VERSION`（当前 `generation-claims-v1`） |
| 报告 | 无口径说明 | 新增 `metric_notes`，明确 Recall@5 是「引用召回」而非完整检索候选 |
| 操作 | 全量、需手工加参数 | 支持 `--limit 5` 先冒烟，再全量；默认报告路径不变 |

未改：提交/轮询/诊断拉取逻辑、内部评测端点、无飞书凭据约定、P95 口径（turn 创建到 answer 落库）。

## 2. 最简操作

前提：Session + AI-Service + worker 已运行；RAG 已配置；**不配置飞书凭据**（出站保持 PENDING）。

```powershell
# 先跑 5 条确认链路
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://127.0.0.1:8000 `
  --internal-token $env:INTERNAL_SERVICE_TOKEN `
  --limit 5

# 全量（报告写到 datasets/expected/last_eval_suite.json）
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://127.0.0.1:8000 `
  --internal-token $env:INTERNAL_SERVICE_TOKEN
```

离线无服务时：

```powershell
# 只解析金标，不访问服务
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py --dry-run

# 纯离线 L3 回放（不调用模型/RAG/Session，无飞书）
.\.venv\Scripts\python.exe -m datasets.scripts.check_agent_replay
```

## 3. 本轮实测

- 离线 L3 回放：**65/65 passed**（当前代码 + 65 条夹具，不含飞书）。
- 接口评测：本机无 Session/AI-Service/RAG，**未实跑**；脚本 `--dry-run` 通过。
  部署机/自托管 runner 上按 §2 命令执行即可产出 `last_eval_suite.json`。

## 4. 指标口径与限制

1. **Recall@5 是引用召回**：只统计被 claim 引用的证据前 5 条，不等于完整检索候选；
   完整检索候选需 AI-Service 新增事件/字段（当前不产出）。
2. 引用合法率、引用正确率、结构性无依据率、P50/P95 口径未变。
3. 评测仍要求金标 `LABELED/VERIFIED`；未标注题不进分母。
4. 评测环境不配飞书凭据，出站消息保持 PENDING，不产生真实发送。
5. P95 来自服务端时间戳，样本 < 30 时结果仅供观察。

## 5. 测试

新增 `tests/test_run_eval_suite.py`（3 例）：

- `test_recall_hit_matches_source_id_and_title`；
- `test_recall_hit_respects_top_five_and_returns_none_without_gold`；
- `test_retrieved_evidence_dedupes_and_ignores_missing_claims`。
