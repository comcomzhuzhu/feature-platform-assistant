# 刀卡 G3：文档同步与专项总验收（2026-12-11）

> 前置：G1、G2 已完成；若某卡未执行，必须在报告中明确“未执行”，不得把计划写成结果。
> 上游：[总体方案](20261211-governance-complexity-consistency-plan.md)
> 目标：让当前态文档、配置模板、事件契约和实际代码一致，并归档专项证据与后续项。
> 原则：**本卡以文档和只读核查为主；发现代码问题退回 G1/G2，不在文档卡里顺手改行为。**

## 0. 启动提示词

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261211-task-card-g3-doc-closure.md（G3，收口卡）

依据 G0 矩阵、G1 删除记录、G2 观测记录逐项核对当前态文档。
只改事实错误、失效链接、过期配置/事件名和本次专项直接相关段落；不改写 discuss 历史。
运行 ruff/pytest 与已有文档链接检查（无现成工具则只读扫描相对链接），如实记录。
产出 discuss/20261211-governance-closure-report.md 并登记 CODE_GUIDE。
最终回复：已完成/未完成项、链接与引用核查、测试真实结果、FOLLOW-UP、是否可进入评测阶段。
```

## 1. 开卡准备

1. 记录 git status/HEAD，阅读 G0/G1/G2 的实施记录和未验证项；
2. 若 G1 或 G2 未执行：
   - 不替它们补做业务代码；
   - 在总验收报告中保留状态；
   - 可以完成已执行部分的文档同步；
3. 跑一次 ruff 与全量 pytest，作为收口基线。

## 2. 任务

### T1 当前态文档逐项对齐

至少核查：

| 文档 | 核查点 |
| --- | --- |
| `docs/AI_SERVICE.md` | 模块清单、调用阶段、事件类型/字段、token 口径、工具调用上限、计划外候选 purpose、新增调用检查清单 |
| `docs/ARCHITECTURE.md` | 主链路是否仍写旧 Session 检索/生成；外部调用边界；事件与诊断入口 |
| `docs/DESIGN.md` | §3/§5/§7 是否把旧 `AnswerService/ChatModel` 写成现行；状态机和引用策略是否与现状冲突 |
| `docs/FEATURES.md` | 功能 → 代码映射是否指向已删模块；旧模型 provider 描述是否仍现行 |
| `docs/HANDOFF.md` | 替换点表、已知限制、关键文件索引；历史轮次只加“已删除/已变化”标注 |
| `README.md` | 当前状态、目录树、配置与质量数字；不得把未复跑的测试数写成最新通过 |
| `.env.example` / `.env.production.example` | 与 `feature_assistant/settings.py`、`ai_service/settings.py` 的实际字段一致，无已删键 |
| `docs/EVAL_SYSTEM.md` | 仅修正因本次事件字段/删除导致的事实错误；不开展评测指标改造 |

要求：

- 每一处修改先读对应代码或 G1/G2 证据；
- 不凭旧文档互相抄写；
- 不把“预留/未接线/未验证”改成“已完成”；
- 不改写 `discuss/` 历史正文；需要纠正时在当前态文档或新记录说明。

### T2 旧引用与死配置复查

对 G1 删除的符号和配置再做一次全仓搜索：

- `ai_service/`、`feature_assistant/`、`tests/`、`datasets/`、`deploy/`；
- `docs/` 与 README；
- 打包脚本、Docker/Compose 和 env 模板。

区分：

- 现行代码/文档中的零引用要求；
- `discuss/`、迁移、历史报告中的允许存在；
- 历史 `run_events.payload` 中的旧事件名允许存在，不能为了“零引用”删除兼容读取。

### T3 文档链接检查

1. 若仓库已有文档链接检查脚本或测试，运行它并记录结果；
2. 若没有，使用只读脚本扫描本次修改的 Markdown 文件中的相对链接：
   - 忽略 URL、锚点和代码块中的示例；
   - 检查目标文件是否存在；
   - 无法解析的链接单独列出，不误报外部链接；
3. 不新建长期脚本，除非负责人另行要求；临时脚本放在系统临时目录或按项目规范存放，不污染仓库。

### T4 专项总报告

新建 `discuss/20261211-governance-closure-report.md`，包含：

1. G0/G1/G2/G3 实际完成状态；
2. 外部调用矩阵最终版链接（可直接引用 G0 报告，不重复大表）；
3. 删除清单：模块/配置/测试/文档；
4. 保留清单：C/B2/D 类及理由；
5. 观测变化：事件字段、指标、usage 口径、是否写 run 列；
6. 测试：ruff、pytest、相关定向测试的真实输出；
7. 文档链接与旧引用核查结果；
8. 未验证项：生产重启、真实网关 usage、PostgreSQL 查询计划等；
9. `FOLLOW-UP`：按“评测可信度阶段需要知道”“会话级监控阶段可复用”“后续单独治理”分类；
10. 明确结论：是否具备进入“评测可信度恢复”的条件。

## 3. 验收标准

- 当前态文档没有把已删对象写成现行能力；
- 事件名、工具上限、token 字段和配置模板与代码一致；
- 本次修改的文档相对链接无缺失；
- ruff/pytest 结果真实，未执行项明确标注；
- `docs/CODE_GUIDE.md` 已登记 G0 报告、G1/G2 实施记录和本收口报告；
- 没有自动 git commit；
- 没有修改 `datasets/expected/**` 评测基线；
- 没有修改生产 env、密钥或部署服务。

## 4. 白名单 / 黑名单

白名单：

- `docs/AI_SERVICE.md`、`docs/ARCHITECTURE.md`、`docs/DESIGN.md`、
  `docs/FEATURES.md`、`docs/HANDOFF.md`、`README.md`、`docs/EVAL_SYSTEM.md`；
- `.env.example`、`.env.production.example`（仅同步已确认的死键/新增配置说明）；
- 新建 `discuss/20261211-governance-closure-report.md`；
- `docs/CODE_GUIDE.md`。

黑名单：

- `ai_service/**`、`feature_assistant/**`、`tests/**`、`datasets/**`、`migrations/**`；
- 真实 `.env` / `.env.production`、`deploy/.env.production`；
- `docker*`、`deploy/**`、`dist/**`、依赖文件；
- `discuss/` 其他历史文档正文。

若发现必须改代码才能闭环：记录到 FOLLOW-UP，并交回 G1/G2，不在本卡修改。

## 5. 收尾判断

满足以下条件才可建议进入评测阶段：

1. 调用链和事件口径有文档可查；
2. 评测脚本来取数的事件/字段仍然存在，或已明确标注不可用；
3. 没有“报告指标依赖一个已删除事件却仍声称可计算”的情况；
4. 已知 token/coverage/版本字段缺口已交给评测阶段，而不是被隐藏。

否则在总报告中列出阻塞项，不写“专项全部完成”。
