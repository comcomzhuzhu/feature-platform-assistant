# 任务卡 S9：测试补齐（2026-12-10）

> 用途：交给另一个开发会话直接执行。补齐验收审计发现的测试缺口：
> `HttpEventSink`（NDJSON/ack/重试/部分 ack）、`HttpLeaseChecker`、`SharedHttpClients` 零测试；
> runtime「理解降级 → DEGRADED」无用例；设计 §13.3「`resolved_query` 不覆盖 question/输入快照」无直接断言。
> 依据：2026-12-10 全量验收审计；[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §13（验收标准）。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S8 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s9-test-coverage.md（任务卡 S9）
目标设计：docs/agent-runtime-selection.md §13（验收标准）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 529 passed

本卡只补测试，不改生产代码行为。若测试暴露真实缺陷，**停手回报**，
不得在本卡内顺手修生产代码（另开卡）。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：新增测试文件与用例数、命令输出末行、发现的缺陷（若有）、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 529）。

停手条件：

- 基线门禁不绿；
- 新增测试暴露**生产代码缺陷**（停手回报，另开卡；不得在本卡内改生产代码）；
- 需要修改白名单以外的文件。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 缺口清单（审计已核实）

| 缺口 | 位置 | 说明 |
| --- | --- | --- |
| `HttpEventSink` 零测试 | `ai_service/observability/events.py`（NDJSON / durable ack / 重试 / 部分 ack） | 事件是跨服务协议，ack 语义错会导致丢事件或重复 |
| `HttpLeaseChecker` 零测试 | `ai_service/cancellation.py` | 租约不可确认必须停止执行 |
| `SharedHttpClients` 零测试 | `ai_service/http_clients.py` | R7 删除过 `test_ai_http_clients.py`，需重建 |
| runtime 理解降级无用例 | `ai_service/runtime/agent_runtime.py` | §13.2「理解失败不落半可信答案」目前只有服务层测试 |
| §13.3 无直接断言 | `resolved_query` 不覆盖原始 question 与输入快照 | 需端到端断言 |
| 回滚路径无自动化测试 | §13.6 | 至少验证「关掉新链路开关/回退」的可执行性（若当前无开关则记录为不可自动化） |
| 模型自造 `[S#]` 无测试 | S7 修复后需回归锁定 | 若 S7 未收口则只记录 |

## 3. 任务

### T1 跨服务协议测试

- `HttpEventSink`：NDJSON 逐行上报、**durable ack 后才继续**、ack 失败即终止、
  重试策略（哪些状态码重试、哪些不重试）、**部分 ack** 语义、事件序号与幂等。
- `HttpLeaseChecker`：租约有效 / 失效 / **不可确认**（超时、5xx、坏响应）三种路径，
  不可确认必须按「停止执行」处理。
- `SharedHttpClients`：四类 client 的 `trust_env` 边界、注入后不由适配器关闭、
  lifespan 统一 `close()`、单个关闭异常不阻止其余释放。

### T2 链路与验收标准测试

- runtime：理解层失败（超时 / 非法 / 禁止项）→ 最终 `DEGRADED(UNDERSTANDING_UNAVAILABLE)`，
  **不落半可信答案**、无未捕获异常；工具 `FAILED` / `DENIED` / `TIMEOUT` 的降级路径。
- §13.3：`resolved_query` 只影响检索 query，**不覆盖**原始 `question` 与输入快照（端到端断言）。
- 预算：工具调用上限、repair 上限、deadline 耗尽降级。

### T3 回归锁定

- 为 S7 的修复加回归（模型自造 `[S#]` 被拒 + renderer 兜底剥离）——**若 S7 已收口**；
  若未收口，本卡只记录不写断言。
- 全量测试绿，且不得通过放宽既有断言换绿。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `tests/`（新增测试文件）；被测对象只读 |
| 失败码 | 不新增错误码 |
| 验收断言 | 见 T1–T3；每条断言可判定 |
| 预期哈希 | **不变**：`ai_service/**` 全部生产代码（本卡不改生产代码）。**允许变**：`tests/` 新增文件 |
| 不做清单 | **不改生产代码**；不放宽既有断言；不删除既有测试；不补文档（属 S10）；不清理死代码（属 S8）；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §9（Runtime）、§13（验收标准）；`ai_service/observability/events.py`；`ai_service/cancellation.py`；`ai_service/http_clients.py`；`ai_service/runtime/agent_runtime.py` |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录） |

## 5. 白名单 / 黑名单 / 预算

白名单：`tests/` 新增测试文件、`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/**`、`feature_assistant/**`、`datasets/**`、`migrations/**`、`docker*`、`deploy/**`、
`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、`docs/**`（除 CODE_GUIDE 登记行）。

预算：约 400 行测试。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **跨服务协议测试是否用真实 HTTP**（推荐 A）：
   - A（推荐）用 `httpx.MockTransport` 覆盖状态码/超时/坏响应；理由：可重复、不依赖环境。
   - B 起本地 uvicorn 做进程级联调；更真实但慢且易 flaky。
2. **测试暴露缺陷时**（推荐 A）：
   - A（推荐）停手回报并另开卡；本卡保持「只补测试」；
   - B 允许在本卡内最小修复（需明确记录）。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行（用例数增量）、`ruff` 结果、新增测试文件清单。
2. **接口/契约变化**：应为零（本卡不改生产代码）；若发现缺陷，列出缺陷与复现方式。
3. **下一卡已存在的冲突或待裁定项**：S10（文档同步）需更新的条目、缺陷卡的范围。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 529；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：生产代码哈希应全部不变；新增测试文件实测写入回报。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：**不改生产代码**；不放宽既有断言；不删除既有测试；不打 `dist/`。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
