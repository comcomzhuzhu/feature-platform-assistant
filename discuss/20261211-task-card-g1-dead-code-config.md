# 刀卡 G1：死代码与死配置删除（2026-12-11）

> 前置：G0 报告已完成，且 pytest 基线可执行；本卡只处理 G0 列为 **A / B1** 的项。
> 上游：[总体方案](20261211-governance-complexity-consistency-plan.md) ·
> [G0](20261211-task-card-g0-call-inventory.md)
> 核心约束：**不设删除 KPI；C/D 类一律不碰；不改现行行为；不放宽测试断言。**

## 0. 启动提示词

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261211-task-card-g1-dead-code-config.md（G1）
输入：discuss/20261211-governance-call-inventory.md 的 §5 G1 施工包

只删除 G0 已定档 A/B1 的代码、配置、独占测试和 env 模板条目。
每项删除前重新 grep 生产、tests、datasets、deploy、打包脚本和当前态文档。
C/B2/D 类不碰；需要行为变化、迁移或改白名单才能完成时停手回报。
每项删除后保持现行测试覆盖，ruff/pytest 必须真实通过。
同步修改直接引用被删符号/配置的当前态文档段落；全面文档审计留给 G3。
新增 discuss 实施记录并登记 CODE_GUIDE；不自动 commit。
最终回复：删除/保留/连带修改清单、测试末行、未验证项、是否有行为变化。
```

## 1. 开卡条件

1. 记录 `git status --porcelain` 与 `git rev-parse HEAD`；
2. 阅读 G0 报告的 G1 施工包，确认本卡实际文件白名单；
3. 跑基线：

   ```powershell
   .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
   .\.venv\Scripts\python.exe -m pytest -q
   ```

4. 若基线存在 failed 或 collection/setup 错误：
   - 属于当前沙箱权限问题 → 在沙箱外重跑；
   - 属于真实代码失败 → 停手，不把既有失败当成删除造成，也不带着未知基线继续删；
5. 工作树非空不是停手理由；若目标文件有他人未提交改动，先 `git diff`，
   无法安全区分时停手，不回滚他人改动。

## 2. 可执行范围

### 2.1 只能处理以下内容

- G0 标记 A 的无生产/测试/脚本/打包消费者模块、函数、类、常量、导出；
- G0 标记 A 的无消费者配置项，以及 `.env.example`、`.env.production.example` 中对应条目；
- G0 标记 B1 的“只测待删符号本身、且不覆盖任何现行通用行为”的测试；
- 因删除产生的孤儿 import、空导出、失效文件名引用；
- 当前态文档中直接描述被删符号/配置的句子或表格行；
- G0 明确列入 G1 的旧 Session 模型/检索链路（若最终定档为 A）。

### 2.2 绝对不做

- 不删 C 类“外部脚本可能使用/动态导入/历史兼容不确定”的项；
- 不删 D 类 `discuss/`、迁移、历史事件、历史报告；
- 不删 B2 类仍覆盖现行行为的测试；
- 不删除历史 payload 读取兼容逻辑，除非 G0 证明无历史读取需求且负责人明确批准；
- 不改 outcome、错误码、状态机、重试、预算、超时、prompt、模型参数；
- 不删除 `ai_service/settings.py` 中仍被理解/生成/RAG/catalog 使用的现行配置；
- 不动真实 `.env`、`.env.production` 或密钥；本卡只允许改 example 模板；
- 不做 G2 的事件/usage 字段增强，不做 G3 的全面文档重写；
- 不改 `migrations/`、依赖、Docker、部署流程，除非 G0 明确证明某打包条目只服务待删文件且属于 A 类。

## 3. 施工步骤

### T1 建立逐项清单

把 G0 的每个 A/B1 项复制到实施记录：

| 项 | 符号/配置 | 删除前引用复核 | 处理 | 测试影响 | 结果 |
| --- | --- | --- | --- | --- | --- |

引用复核至少包含：符号名、配置环境变量名、文件名、可能的字符串导入路径。

### T2 小批删除

建议分批，每批后跑相关测试：

1. 旧 Session 模型/检索链路（仅当 G0 定 A）；
2. 无消费者配置与 env 模板；
3. 无调用方法/常量/指标/事件残留；
4. 独占测试与孤儿导出；
5. 当前态文档直接引用。

每批保持改动聚焦，不把多个无关模块的格式化混在一起。

### T3 测试归属处理

- 删除的测试必须在记录中说明：它只验证哪个待删符号，为什么不再代表现行行为；
- 如果测试同时覆盖“超时分类、引用校验、会话行为”等通用能力，迁到现行入口或保留；
- 不允许通过跳过、xfail、放宽断言、删除整文件来让测试变绿；
- 测试总数下降时，必须逐项解释减少原因。

### T4 文档与模板同步

仅改直接受影响的当前态描述：

- `docs/AI_SERVICE.md`；
- `docs/ARCHITECTURE.md`；
- `docs/DESIGN.md`；
- `docs/HANDOFF.md`（历史轮次只加“已删除”标注，不改写历史）；
- `README.md`；
- `docs/FEATURES.md`。

若某段需要大范围重写，记入 G3，不在本卡展开。

## 4. 验收

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
.\.venv\Scripts\python.exe -m pytest -q
```

同时完成：

1. 已删符号/配置在现行代码、测试、脚本、env 模板中零引用；
2. `docs/` 当前态没有把已删对象写成现行能力；
3. 没有数据库迁移、依赖和部署行为变化；
4. 测试数量变化有明细，无未解释的覆盖率损失；
5. 新建 `discuss/20261211-governance-g1-removal.md` 实施记录并登记 CODE_GUIDE；
6. 记录未做的 C/B2 项及原因，供 G3/后续复查。

## 5. 建议白名单与黑名单

实际可改文件以 G0 报告为准，建议白名单：

- G0 §G1 施工包列出的具体源码/测试/脚本；
- `.env.example`、`.env.production.example`（仅限已删配置）；
- 上述当前态文档的直接引用段落；
- `discuss/20261211-governance-g1-removal.md`、`docs/CODE_GUIDE.md`。

黑名单：

- `migrations/**`、`requirements*.txt`、`pyproject.toml`、`docker*`、`dist/**`；
- 真实 env 文件、密钥和生产配置；
- `ai_service/policy/**`、`ai_service/verification/**`、`ai_service/render/**`
  （除非 G0 明确列出的孤立符号，且不涉及行为）；
- `discuss/` 历史正文、`datasets/expected/**` 评测基线；
- G0 未列出的模块。

需要修改黑名单才能继续 → 停手回报。

## 6. 预算与回滚

- 参考预算：净删除为主，约 100～300 行；若超过 400 行，先暂停并回报是否拆批；
- 不设“必须删够”的目标；G0 若无 A/B1 项，本卡可结论为“零代码删除”，只记录证据；
- 回滚只针对本卡实际修改的文件/批次，不做全仓 revert；
- 不自动 git commit。

## 7. 交接给 G2/G3

必须给出：

1. 新的 pytest/ruff 基线；
2. 已删除的事件名、配置键、模块和测试映射；
3. G2 仍需修改的文件（应不因删除而变化）；
4. G3 需要全面核对的文档段落；
5. 所有 `FOLLOW-UP` 与未验证项。
