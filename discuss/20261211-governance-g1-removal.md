# G1：死代码与死配置删除实施记录（2026-12-12）

> 刀卡：`discuss/20261211-task-card-g1-dead-code-config.md`
> 输入：`discuss/20261211-governance-call-inventory.md` §4–§5
> 范围：只处理 G0 的 A/B1；C/B2/D 未删；未执行 G2/G3，未改 outcome、重试、预算、状态机、迁移或依赖。

## 1. 开卡与基线

### 1.1 提交与推送先行核对

用户先要求检查并提交/推送本地未提交内容。处理前：

- 分支 `main`，上游 `origin/main`；
- HEAD `13551d0`；
- 未提交内容只有 G0 报告/索引与两份评测重跑结果，无其他生产代码改动。

已形成并推送两个提交：

| commit | 内容 |
| --- | --- |
| `baaeccf` | G0 报告与 CODE_GUIDE 登记 |
| `38a9d60` | G021/G024/G068/G069 的 20:54、21:25 两轮 4 条重跑结果 |

推送后 `main` 与 `origin/main` 均为 `38a9d606b8bd80b513fde6f756aa55c622033fa1`，工作区干净。评测提交说明明确：`last_eval_suite.json` 此时是 4 条重跑快照而非 33 条全量报告，33 条历史保留在父提交中；未修改 `datasets/scripts` 或金标。

### 1.2 G1 基线

```text
HEAD=38a9d606b8bd80b513fde6f756aa55c622033fa1
git status --porcelain：空
```

真实检查：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
# All checks passed!
```

首次在沙箱内运行 `pytest -q` 出现大量 setup error；读取到的首段关键错误为：

```text
File permission denied: configured=(7,-1), required=(4,-1)
rule=Some("D:\pyproject\dewu-feature-platform-assistant")
```

按刀卡没有反复重试或修改环境。改用单次 `tests/test_run_attempts.py -x -q` 在沙箱外验证，**5 passed**；随后在沙箱外重跑全量：

```text
623 passed, 2 warnings in 34.56s
```

因此基线可确认；沙箱内错误归为环境权限问题，不是代码断言失败。

## 2. 逐项删除/保留清单

| 项 | 符号/配置 | 删除前复核 | 结果 | 测试影响 |
| --- | --- | --- | --- | --- |
| A-01 | Session `feature_assistant/common/settings.py::Settings.agent_max_tool_calls` | 全仓查 `agent_max_tool_calls`、`settings.agent_max_tool_calls`、`AGENT_MAX_TOOL_CALLS`：Session 仅字段定义；`feature_assistant/`、tests、datasets、deploy 无读取；AI-Service 同名字段由 `app.build_runtime` 读取 | **已删除字段** | 无 Session 字段独占测试，测试数量不变 |
| A-01 连带 | `.env.example`、`.env.production.example` 的 `AGENT_MAX_TOOL_CALLS` | 两服务共享 env；AI-Service `AIServiceSettings` 与 `app.py` 仍消费 | **保留键和值，仅加注释“仅 AI-Service 读取；Session 无此配置项”** | 无 |
| B1 | 无 | G0 为 0 项 | **零删除** | 无 |

### 未触碰的 C/B2/D 项

- AI-Service `AIServiceSettings.agent_max_tool_calls`、`RuntimeBudget`：保留。`self._budget` 未参与运行时计数是 G0 C-03 的行为问题，是否恢复预算检查另开任务。
- `optional_nonnegative_int` 等 payload 校验分支、指标标签白名单、`ToolStatus.SKIPPED`、`ExecutionResult.diagnostics`：保留。
- 旧 `VALIDATION_FINISHED` / `EXECUTION_FINISHED` 诊断读取、Session 终态事件、`discuss/`、迁移、历史报告：保留。
- 旧 `answer_service.py` / `model_client.py` / `retrieval.py` 与 Session 旧 `model_*` / `retrieval_provider`：G0 已确认不存在，本卡未重复删除，也未碰 AI-Service 现行模型配置。
- 真实 `.env.production`、`deploy/.env.production`：未读取、未修改。

## 3. 实际改动文件

| 文件 | 改动 |
| --- | --- |
| `feature_assistant/common/settings.py` | 删除无消费者的 Session `agent_max_tool_calls` 字段 |
| `.env.example` | 给 `AGENT_MAX_TOOL_CALLS` 加 AI-Service 归属注释，键值不变 |
| `.env.production.example` | 同上 |
| `docs/AI_SERVICE.md` | 仅修 `AGENT_MAX_TOOL_CALLS` 当前态说明：AI-Service 读取、Session 无字段、RuntimeBudget 未实际计数；删除未经本卡核验的“生产现配 2” |
| `discuss/20261211-governance-g1-removal.md` | 本实施记录 |
| `docs/CODE_GUIDE.md` | 登记本记录 |

未改 `ai_service/`、`tests/`、`datasets/`、`migrations/`、部署脚本和依赖。

## 4. 验收

删除后再次搜索：

- `Settings.agent_max_tool_calls` / `settings.agent_max_tool_calls`：生产代码无残留；
- `AGENT_MAX_TOOL_CALLS`：只剩 AI-Service settings/app、两个 example 与历史/审计文档；
- ruff：`All checks passed!`（有 `.ruff_cache` 写权限警告，退出码 0，不影响检查结果）；
- pytest：沙箱外 **623 passed, 2 warnings in 33.03s**。

行为影响：**预期为零**。删除的是 Session Settings 上未被读取的字段；环境变量仍被 Pydantic `extra="ignore"` 接受，且 AI-Service 继续读取同一键。没有数据库迁移、HTTP 契约、outcome、错误码、重试或状态机变化。

## 5. 交接给 G2/G3

1. 新基线以本卡最终 ruff/pytest 为准；测试总数应仍为 623。
2. G2 不受本卡删除影响：`run_event_service.py` 的 `optional_nonnegative_int` 仍在，usage 字段流与 repair_count 回退按 G0 §6 执行。
3. G3 仍需处理 G0 §7 的其余文档项，特别是预算/deadline 实际语义、SOP 镜像/打包、token 口径；本卡只改了 `AGENT_MAX_TOOL_CALLS` 一行直接说明。
4. FOLLOW-UP 不变：RuntimeBudget 未强制、模型/事件调用不受 deadline 缩减、runs token 列不回填、SOP 容器内存在性待部署确认。
5. 本卡**未自动 commit**；是否提交/推送由负责人决定。
