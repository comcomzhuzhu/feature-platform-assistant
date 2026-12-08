# 移除兜底、存在性问答与审查整改 - Independent Review

- [ ] CP-R1: JWT 是唯一 Web 身份入口，空 secret 拒绝启动，旧 dev/disabled 配置与分支不存在。
  - **Type**: `rule`
  - **Covers**: AC-1, TR-1.1, TR-1.2
  - **Evidence**: Pending

- [ ] CP-R2: 唯一模型/Agent 链路，placeholder provider、NullDraftBuilder 与旧 AnswerService 无生产引用；worker 状态机测试未被削弱。
  - **Type**: `rule`
  - **Covers**: AC-2, TR-2.1, TR-2.2
  - **Evidence**: Pending

- [ ] CP-R3: CLOSED 提示只引导新建工单群或联系值班；日志允许范围与禁止项在现行文档一致。
  - **Type**: `rule`
  - **Covers**: AC-3, TR-3.1, TR-3.2
  - **Evidence**: Pending

- [ ] CP-R4: **Review R1 fail**：存在性问法覆盖与证据权威性/否定语义存在绕过，见 Issue I-1/I-2。 存在性回答必须先经权威目录；唯一记录/完整空结果/多候选/覆盖不足/错误或未启用/无名称六类行为符合规格，RAG 与模型不能生成 EXISTENCE，固定模板与 coverage 经双端校验。
  - **Type**: `rule`
  - **Covers**: AC-4, TR-4.1, TR-4.2
  - **Evidence**: Pending

- [ ] CP-U1: 存在性回答清晰说明查询对象、权威快照、结论范围与下一步，达到可理解性阈值。
  - **Type**: `rubric`
  - **Covers**: AC-4, TR-4.3
  - **Scale**: 1-5
  - **Anchors**: 1 = 误导或含未核实结论；3 = 结论正确但生硬/缺少范围或下一步；5 = 明确对象、权威来源、快照、覆盖范围与下一步且无自由生成。
  - **Pass Threshold**: >= 4
  - **Evidence**: Pending

- [ ] CP-R5: **Review R1 fail**：E1/E2–E5 实现本身通过，但最终 zip 与工作区不同步且 README 仍指向旧包，见 Issue I-3。 E1–E5 逐项闭环：发布资产完整且无真实 env；verify 使用 JWT；指标标签与文档一致；restart/recreate 说明正确；CI 覆盖 3.12/3.13。
  - **Type**: `rule`
  - **Covers**: AC-5, TR-5.1, TR-5.2, TR-6.1, TR-6.2, TR-7.1, TR-8.1
  - **Evidence**: Pending

- [ ] CP-R6: 无数据库迁移，契约双端同源且版本/来源字符串落库一致；文档链接与配置模板有效，历史 discuss 未改写。
  - **Type**: `rule`
  - **Covers**: AC-6, TR-9.2
  - **Evidence**: Pending

- [ ] CP-U2: **Review R1 fail，3/5**：验证限制诚实，但现行文档仍有旧 provider/AnswerService/EXISTENCE 描述，见 Issue I-4。 删除清单、配置变化、回滚/混部风险、实测结果与环境限制准确，没有把未运行的迁移、真实目录、Docker、GitHub Actions 或全量 pytest 写成通过。
  - **Type**: `rubric`
  - **Covers**: AC-6, TR-9.3
  - **Scale**: 1-5
  - **Anchors**: 1 = 双链路/配置混乱或虚报验证；3 = 主链路清楚但删除/限制有少量遗漏；5 = 唯一链路、契约与回滚风险清楚、证据可复核且限制准确。
  - **Pass Threshold**: >= 4
  - **Evidence**: Pending

## Review History

### Review R19

- **Result**: `pass`
- **Evidence**: 全新上下文只读复审（按收敛约定）；六文件 `320 passed`，内存 create_all 广泛集合 `700 passed`，Ruff/diff check 通过；zip 217/217、SHA `94834eae…319599` 与 README/sidecar 一致。独立探针覆盖 claims 71 项、意图 24 项添加/包含矩阵、44 项常见问法回归（0 regression）、Driver 7 项、Session 7 项、scope 边界 20 项、225 链接检查。
- **Checkpoint impact**: CP-R1–R6 全部 pass；CP-U1 4/5、CP-U2 4/5。R18 的 I-69/I-70/I-71 独立复验全部闭环。
- **Advisory（不阻塞）**:
  - I-72 `advisory/medium`：coverage `queried_scope` 整体缺 `resource_id` 键时跳过比较；仅内部伪造可达，已由 complete coverage + snapshot + refs + 唯一 resolved + source_id + version + 逐字模板完整约束。
  - I-73 `advisory/low`：`resolved.version=""` 走 `EXISTENCE_CATALOG_SUMMARY_INVALID` 而非快照绑定，fail-closed。
  - I-74 `advisory/low`：`已添加进/已添加至特征目录吗` 被过度澄清（ref=None），Driver 零外部调用。
- **环境边界**: 未运行正常 Alembic 全量、真实 PostgreSQL/Milvus/目录/飞书、Docker、Actions、SSO、bash -n、真实语料误报评测；不宣称全量/迁移/线上验收通过。

### 收敛约定（2026-12-08，用户决策）

- D4 的规则分类器不得无限枚举冷僻措辞。后续 Review 的 **actionable** 只限以下三类：
  1. 确定性伪造：未核实具体存在结论能通过共享校验、公开或落库；
  2. 目录证据链破坏：coverage/scope/source_id/version/resolved 绑定被绕过或产生稳定 500；
  3. 明确常见问法回归：常见存在性问法退回 RAG/模型，或合法单名称被清空 ref。
- 冷僻同义措辞、真实语料误报率/召回率、线上问法分布一律标 **advisory**，归入独立任务
  「真实语料误报评估」，不在本规格内继续打回。
- R19 起按本约定执行：若仅有 advisory，判定 `pass`。

### Review R18

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；六文件 `283 passed`，配置/契约等 `81 passed`，JWT/CLOSED `3 passed`；Ruff/diff check、zip 217/217 与 SHA 一致。独立 verify_outcome、意图分类和内存 Session 探针复现 I-69–I-71。
- **Findings**:
  - I-69 `high`：`X 被添加进/添加到/添加至特征目录`、`目录中已经添加了 X`、`特征目录包含 X` 可通过普通 DEFINITION 并成功落库；“被添加进…吗”未进入 EXISTENCE。
  - I-70 `medium`：`resolved.version=None` 时不比较 evidence 版本；记录无版本、evidence=`v9`、coverage 快照为另一值仍可落库。空版本应强制 evidence 等于 coverage 快照。
  - I-71 `medium`：`catalog_query` 缺 resource_id/as_of 键、as_of 为 dict、两侧 resource 一侧 None 一侧有值仍被接受；三键必须存在，resource 按含 None 的精确值比较，as_of 必须为有界可解析时间。
- **Checkpoint impact**: CP-R4 fail，CP-U1 3/5；CP-R1/R2/R3/R5/R6 pass，CP-U2 4/5。I-66/I-68 原样本通过；I-67 的非空版本和整段缺失校验有效。
- **环境边界**: 一次内存 ORM 引导未生效出现 65 个 Alembic setup errors，未计为业务失败；未运行正常迁移全量、真实外部服务、Docker、Actions、SSO、bash -n。

### Review R17

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；九文件 `321 passed`，内存 ORM/HTTP/选择/投递等 `57 passed`，JWT/CLOSED/配置等另有通过；Ruff/diff check、zip SHA/217 文件一致。独立 verify_outcome、Session、Driver 与伪造 diagnostics 探针复现 I-66/I-67。
- **Findings**:
  - I-66 `high`：`X 被收录进/收录进/被加入特征目录`、`was added to/appears in the feature catalog` 可通过普通 claim/USER_REQUIREMENT/引用元数据并成功落库；对应“收录进/加入/added to”问法漏路由，“被收录到目录了吗”被过度澄清。
  - I-67 `medium`：直接伪造 outcome 时 `resolved[].version` 可为 dict，evidence `v1` 与 resolved `v9` 可不一致，coverage `resource_id` 与实际查询 scope 不同也未拒绝；正常 Pydantic 目录记录会约束 version，故属内部伪造/损坏数据面，不是已证实外部目录利用。
  - I-68 `advisory/low`：`已登记特征通常具有唯一 feature_id`、`不能仅凭 RAG 未命中推断 X 不存在` 被误拒，留真实语料评测与例外优化，不阻塞。
- **Checkpoint impact**: CP-R4 fail，CP-U1 3/5；CP-R1/R2/R3/R5/R6 pass，CP-U2 4/5。I-62–I-65 原样本均通过。
- **环境边界**: 未运行正常 Alembic 全量、实施方 676 广泛集、真实外部服务、Docker、Actions、SSO、bash -n；不宣称全量/迁移/线上验收通过。

### Review R16

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；核心 `264 passed`，内存 ORM/HTTP 等 13 文件 `95 passed`；Ruff/diff check、zip 217/217 与 SHA 一致。独立 verify_outcome、Session、Driver、诊断模型与导出探针复现下列问题。
- **Findings**:
  - I-62 `high`：`X 在特征目录中/在目录里/已在目录中/位于权威特征目录/收录于特征目录` 等肯定位置或收录结论通过普通 claim，DEFINITION 可成功落库并公开。
  - I-63 `high`：`X 收录于/已收录到特征目录吗` 未走存在性短路而调用 RAG/模型；`X 已在目录中吗` 被过度澄清、ref=None。
  - I-64 `medium`：内部诊断 `event.payload or {}` 接受非空 list/str/int，Pydantic 响应可稳定 500；需历史坏数据与内部 token。
  - I-65 `low`：评测导出对 dict/int/None 的 `coverage.missing_partitions` 分别抛 KeyError/TypeError，可中断历史样本导出。
- **Checkpoint impact**: CP-R4 fail，CP-U1 3/5；CP-R1/R2/R3/R5/R6 pass，CP-U2 4/5。
- **环境边界**: 未运行正常 Alembic 全量、实施方广泛 663 集、真实外部服务、Docker、Actions、SSO、bash -n；不宣称全量/迁移/线上验收通过。

### Review R15

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；六文件 `245 passed`，JWT/CLOSED/worker 等 `50 passed`，配置/模型/契约/目录 `76 passed`，Ruff/diff check 与 zip 217、SHA、README/sidecar 一致性通过。独立 verify_outcome 与内存 Session/Driver 探针复现下列问题。
- **Findings**:
  - I-59 `high`：`I can't find X in the catalog`、`X has not/hasn't been listed in catalog`、肯定 `X is in the catalog` 被普通 DEFINITION 接受；USER_REQUIREMENT、引用元数据同类文本亦可通过，前者 Session 可成功落库。
  - I-60 `high`：`Isn't X in the catalog`、`X is missing from catalog`、`X 未列入特征目录吗`、`X 还在吗`、`X 和 Y 哪个存在` 未进入目录短路，Driver 调用目录/RAG/模型；双名称“哪个存在”只保留首 ref。
  - I-61 `medium`：`我想确认 X 是否存在` 因礼貌前缀未进白名单被过度澄清且 feature_ref=None。
- **Checkpoint impact**: CP-R4 fail，CP-U1 3/5；CP-R1/R2/R3/R5/R6 pass，CP-U2 4/5。
- **环境边界**: 未运行完整 644 广泛集、Alembic 迁移、真实外部服务、Docker、Actions、SSO、bash -n；不宣称全量/迁移/线上验收通过。reviewer 同时明确：冷僻措辞和真实语料误报/漏报可留 advisory，不应无限枚举为 blocker。

### Review R14

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；无夹具依赖与内存 Session/选择/诊断等合计 `313 passed`，JWT 探针 `2 passed`；Ruff/diff check、zip SHA/217 文件与工作区一致性通过。独立 Driver/Session 探针复现 I-54/I-55，意图探针复现 I-56/I-57。
- **Findings**:
  - I-54 `high`：`X 找到没有/查到没有/找着了吗/找到没/在不在目录里`、`Did you locate X` 漏标并调用 RAG/模型。
  - I-55 `high`：`isn't in/listed in catalog`、`is missing from catalog`、`未列入/尚未列入特征目录` 绕过 claims，英文与中文 DEFINITION 可成功落库。
  - I-56 `medium`：“文档和/及 Y 是否存在”未进入复合澄清，仍按首 ref 的 USAGE 调用外部工具。
  - I-57 `medium`：`Can you find X`、`是否在目录中找到 X`、`X 可否找到`、`X 这个字段现在还有吗` 被过度澄清，严格残留白名单不接受常见合法结构。
  - I-58 `advisory/low`：README 第 47 行仍写 placeholder 仅用于无生成验收，与唯一真实模型链路冲突。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5；CP-R1/R2/R3/R5/R6 pass，CP-U2 4/5。I-53 的主要下游未发现新的用户可达 `.get` 崩溃点。
- **环境边界**: 未运行 Alembic 全量、真实外部服务、Docker、Actions、SSO、bash -n；不宣称全量/迁移/线上验收通过。

### Review R13

- **Result**: `fail`
- **Evidence**: 全新上下文只读复审；意图/claims/Driver/Session 相关 `191 passed`，共享内存 JWT/CLOSED/worker/重试 `27 passed`，生产配置等 `63 passed`；Ruff/diff check、zip 217/217 与 SHA 一致，227 个内部链接无缺失。独立探针复现下列问题及真实落库/服务异常。
- **Findings**:
  - I-50 `high`：`Is X in the catalog`、`X 存在么`、`Did you find X`、`X 找到了没有` 漏标并实际调用 RAG/模型。
  - I-51 `high`：`不在特征目录中`、`没在/并未在目录里`、`not in the feature catalog`、`not listed in the catalog` 及 U+00AD/U+2062 拆开的“不存在”绕过 claims，DEFINITION 可成功落库。
  - I-52 `medium`：逗号或“或”连接的文档+第二存在主句绕过固定拆分，仍按首 ref 的 USAGE 调用目录/RAG/模型。
  - I-53 `medium`：选择核对与飞书投递直接对 candidates 元素调用 `.get`，list/str/畸形元素可致 AttributeError、选择请求或投递 500；RunDetail 已修复但下游未覆盖。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5；CP-U2 4/5；CP-R1/R2/R3/R5/R6 pass。
- **环境边界**: 未运行 Alembic 迁移、正常全量 pytest、真实外部服务、Docker、Actions、SSO、bash -n；文件 SQLite 仍出现已知 DDL 限制，共享内存引导仅用于离线业务测试。

### Review R12

- **Result**: `fail`
- **Evidence**: 全新上下文只读审查与独立探针；Ruff 通过，十四文件 `294 passed`、意图/claims/SOP `136 passed`、catalog/driver 等 `81 passed`（集合有重叠）；zip 217/217、0 mismatch、0 真实 env、sidecar 匹配；222 个内部链接无缺失。
- **Findings**:
  - I-43 `high`：`能找到/查得到 X 吗`、`X 找到了吗/是否已登记/有无`、`Is there X?`、`Is X present?` 等仍漏标，可退回 RAG/模型。
  - I-44 `high`：条件与能力/过程例外过宽，`如果 X 不存在，则回答没有`、`可以查询口径并确认 X 不存在`、`检索文档后确认 X 不存在` 可被接受为 DEFINITION。
  - I-45 `high`：`X 不在目录中`、`目录中未录入 X` 等否定谓词未覆盖。
  - I-46 `medium`：文档/属性早退绕过显式复合方面，`有没有 X 的接入文档以及 Y 是否存在` 未固定澄清。
  - I-47 `medium`：RunDetail 在 mapping 检查前调用 `diagnostics.get`，list/int/str 仍可导致响应 500。
  - I-48 `low`：README 当前包 SHA256 仍为旧值，与实际 zip/sidecar 不一致。
  - I-49 `advisory/low`：`ai_service/runtime/sop.py` 末尾多余空行，`git diff --check` 报警。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5；CP-R1/R2/R3/R5/R6 pass。
- **环境边界**: 正常 pytest 仍受 Alembic SQLite DDL 限制；未运行真实 PostgreSQL/Milvus/目录/飞书、Docker、GitHub Actions、SSO、bash -n，不宣称这些验收通过。

### Review R11

- **Result**: `fail`
- **Evidence**: 全新上下文复跑 282 passed、Ruff 与 zip 一致性通过；独立条件/能力/意图探针及 Session 落库复现。
- **Findings**:
  - I-38 `high`：如果/对于条件后的独立结论被整句豁免，“不存在时间”误中“时”豁免。
  - I-39 `high`：具体字段后的句末“没有/有/无”漏检。
  - I-40 `high`：能力、检索过程与“已登记特征”类属描述被误判为具体存在断言。
  - I-41 `medium`：存在+上游复合方面被静默降为 SOURCE；“有没有接入文档”误走字段存在性。
  - I-42 `low`：candidates 为 dict/int 时 RunDetail 切片/类型异常。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5。
- **整改实施（待 R12）**: 条件主句拆分、句末对象检查、能力/过程/类属窄例外、显式复合方面澄清、文档意图与 candidates 类型防护。合并定向 `294 passed`，共享内存 ORM/API `46 passed`，Ruff 通过。

### Review R10

- **Result**: `fail`
- **Evidence**: 全新上下文探针；R9 原样本、source_id 绑定、失败 error_code 和 OFFLINE 多候选修复有效；CP-R1/R2/R3/R5/R6 pass，zip 一致；十四文件 293 passed、诊断/JWT 等 303 passed。
- **Findings**:
  - I-34 `high`：查询不到/没有收录/查到了/未检索到/cannot be found/is not present 等变体绕过。
  - I-35 `high`：有没有/存在不存在漏标，多名称“X 和 Y 有没有”只保留首引用。
  - I-36 `medium`：`X 的上游表是否存在`、`have an upstream table` 误判 EXISTENCE。
  - I-37 `medium`：RunDetail 对 list/dict reason/question 做集合判断抛 TypeError。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5。
- **整改实施（待 R11）**: 谓词框架化；补短问法与多名称；属性排除扩展；公开字段先验字符串。合并定向 `282 passed`，共享内存 ORM/API `46 passed`，Ruff 通过。

### Review R9

- **Result**: `fail`
- **Evidence**: 全新上下文探针；CP-R1/R2/R3/R5/R6 pass，zip 217/217 一致；合并定向 286 passed。
- **Findings**:
  - I-29 `high`：未查到/已查到/没有查到/已被找到/已被收录等谓词遗漏。
  - I-30 `high`：属性问题在 `_aspects` 回填 EXISTENCE，多名称上游问法被当成单引用存在性。
  - I-31 `high`：EXISTENCE 对所有目录 source_id 豁免，恶意 feature_id 可公开落库。
  - I-32 `medium`：Web RunDetail 可公开原始 last_error、任意 reason_code/clarification。
  - I-33 `medium`：多目录命中含 OFFLINE 时进入选择候选状态校验并异常。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5。
- **整改实施（待 R10）**: 补谓词；属性从 aspects 剔除；source_id 绑定并限安全字符；公开 RunDetail 白名单/稳定码；多匹配诊断省略 status。合并定向 `274 passed`，共享内存 ORM/API `46 passed`，Ruff 通过。

### Review R8

- **Result**: `fail`
- **Evidence**: 全新上下文探针；R7 原样本、EXISTENCE 净化 citation 落库与 Web/飞书投影通过；CP-R1/R2/R3/R5/R6 pass，zip 一致。
- **Findings**:
  - I-26 `high`：肯定“可以在目录中找到/可以查到/can be found”及 source_id 未纳入存在语义门禁。
  - I-27 `medium`：“有没有 X 的单位/上游/示例”误判；可以查到/是否可查/平台还有等漏标，部分前置/英文结构被误澄清。
  - I-28 `medium`：OFFLINE 只在 claims 接受，选择 token/AgentRequest/Web/飞书下游未打通。
  - 另有 Windows 打包 staging 清理两项连续失败，需正常 Windows/CI 复核。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5。
- **整改实施（待 R9）**: 补肯定谓词/source_id、属性排除与问法白名单；OFFLINE 不进入候选选择链路。合并定向 `265 passed`，共享内存 ORM `41 passed`，Ruff 通过。

### Review R7

- **Result**: `fail`
- **Evidence**: 全新上下文探针；CP-R1/R2/R3/R5/R6 pass，zip 一致；发现意图、普通 claim/VERSION、citation 元数据及候选 status 类型/兼容问题。
- **Findings**:
  - I-21 `high`：目录找到/目前平台有等漏标；是否有单位/示例/上游被误判 EXISTENCE。
  - I-22 `high`：there is no/not registered/没找到及“如果不确定就说不存在”绕过。
  - I-23 `high`：citation title/snippet/url/version 可展示并落库未核实存在结论。
  - I-24 `medium`：候选 status 为 list/dict 时 unhashable TypeError。
  - I-25 `advisory/medium`：候选状态白名单未包含 OFFLINE，可能与上游自由状态冲突。
- **Checkpoint impact**: CP-R4 fail，CP-U1 2/5，CP-U2 3/5。
- **整改实施（待 R8）**: 意图归一化与对象限定、条件指令收紧、引用元数据/URL/版本门禁、EXISTENCE 引用固定净化、status 类型与枚举修正。合并定向 `260 passed`，共享内存 ORM `41 passed`，Ruff 通过。

### Review R6

- **Result**: `fail`
- **Evidence**: 全新上下文探针；CP-R1/R2/R3/R5/R6 pass，existence diagnostics 468 个类型/字段变异未产生非 ClaimVerificationError；zip 217/217 一致。
- **Findings**:
  - I-18 `high`：空白/零宽拆分、`is absent` 等谓词绕过；CATALOG_NOT_FOUND 的 status 可夹带结论。
  - I-19 `high`：`Does the platform have ...`、`Can ... be found`、`是否已收录` 漏标；常见位置句被新白名单误拒。
  - I-20 `high`：snapshot/display_name 等模板槽位可注入额外结论；普通 CLARIFY 自由文本仍是绕过面。
- **Checkpoint impact**: CP-R4 fail，CP-U1 1/5，CP-U2 3/5。
- **整改实施（待 R7）**: 可见文本归一化、状态/候选校验、意图前后缀白名单、模板安全槽位与 display_name 退出用户文案、普通澄清固定白名单。合并定向 `248 passed`，共享内存 ORM `41 passed`，Ruff 通过。

### Review R5

- **Result**: `fail`
- **Evidence**: 全新上下文独立审阅与探针；七文件 `134 passed`、相邻六文件 `91 passed`，JWT/CLOSED/E1–E5/zip 通过；CP-R1/R2/R3/R5/R6 pass。
- **Findings**:
  - I-15 `high`：逗号后的中文名、`Does <ref> and 中文名 exist?` 未识别为多名称，仍只查询第一个引用。
  - I-16 `high`：`已找到/无此特征/has been found` 等谓词及 `未[S1]找到` 标记拆分可绕过；校验未基于清理后的可见文本。
  - I-17 `medium`：`resolved.aliases=123` 使校验抛 `TypeError` 而非稳定 `ClaimVerificationError`。
- **Checkpoint impact**: CP-R4 fail，CP-U1 1/5，CP-U2 3/5；不能把 I-11/I-12/I-14 的首次完成声明视为独立验收通过。
- **整改实施（待 R6）**: I-15 改白名单单名称结构；I-16 对清理后文本校验并扩谓词；I-17 增加目录摘要/coverage 类型边界。合并定向 `233 passed`，共享内存 ORM `41 passed`，Ruff 通过。

### Review R4

- **Result**: `fail`
- **Evidence**: 全新上下文 123 项离线测试与独立 Driver/Session 探针；zip/链接/E1–E5/scope/JWT 通过，CP-R1/R2/R3/R5/R6 pass。
- **Findings**:
  - I-11 `high`：引号中文名/多名称漏检；`是否已经存在`、`Does ... exist` 漏标。
  - I-12 `high`：`was found`、`并无`、`未发现` 等谓词绕过；`不存在重复调用的问题` 被误拒（advisory）。
  - I-13 `high`：CLARIFY/DEGRADED 提前返回，隐藏 EXISTENCE draft/evidence 可被渲染/落库。
- **Checkpoint impact**: CP-R4 fail，CP-U1 1/5，CP-U2 3/5；I-11–I-13 物化后进入 R5。

### R4 整改实施追加（尚未经 R5 判定）

- I-11/I-12/I-13 已完成并补回归；随后自查发现普通 CLARIFY 与 `CATALOG_NOT_FOUND`
  自由 message 仍可绕开 claim 门禁，物化为 I-14 并修复。
- 普通目录未命中提醒现在由 `similar` 摘要经共享 claims 固定渲染，message 必须逐字匹配；
  普通澄清执行存在谓词检查，异常诊断类型返回稳定校验错误。
- 最终定向实测：七文件 `134 passed`、相邻六文件 `72 passed`、共享内存 ORM 补充 `41 passed`；
  Ruff 通过。默认 pytest 为 `547 errors`（SQLite DDL setup），不是全量通过。
- 最终候选 zip SHA256：`ad50f00c02e26a6cc5a1f170c175b0dd967b8538b0c75f57f0aebaeee6338943`；
  217 文件逐项比对 0 missing/extra/mismatch、0 真实 env。
- 以上均为实施方证据，CP-R4/CP-U1/CP-U2 是否通过由全新上下文的 R5 独立判定。

### Review R3

- **Result**: `fail`
- **Evidence**: 独立 Driver/claims/Session 探针 + 87 项离线测试；跨 name/feature_id/refs/source_id/snapshot 的直接伪造被拒，zip 一致；CP-R1/R2/R3/R5/R6 pass。
- **Findings**:
  - I-8 `actionable/high`：`其/该指标` 被当名称，`跟` 连接的中英多名称只查第一个，`是否已存在/存不存在` 漏标。
  - I-9 `actionable/high`：`查无/未找到/没有/does not exist` 等否定变体可绕过，`字段不存在时` 条件句被误拒。
  - I-10 `actionable/high`：把存在结论改成 DEFINITION 可绕过排他；模板 status/display_name 未与 resolved 行核对。
  - A-1 `advisory/medium`：目录查询未完整传递 request.scope 的 domain/resource 限制，需明确或 fail-closed。
- **Checkpoint impact**: CP-R4 fail，CP-U1 1/5，CP-U2 3/5；I-8–I-10 物化，A-1 一并按 scope fail-closed 处理。

### Review R2

- **Result**: `fail`
- **Evidence**: 全新上下文运行 69 + 9 + 30 项离线测试并独立伪造输入；zip/包一致性与 E1–E5 通过，CP-R1/R2/R3/R5/R6 pass。
- **Findings**:
  - I-5 `actionable/high`：`user_gender 有吗`、中英混合多名称、`它是否存在` 未正确澄清，可能进入 RAG/模型或用代词作为查询名。
  - I-6 `actionable/high`：插入语/条件后缀/方法词可绕过否定语义；USER_REQUIREMENT 提前返回也可携带否定；“对于不存在的字段”被误拒。
  - I-7 `actionable/high`：模板查询名未绑定 intent 与目录记录/coverage refs；合法 EXISTENCE 外可追加 RAG DEFINITION/多 claim。
- **Checkpoint impact**: CP-R4 fail；CP-U1 1/5；CP-U2 3/5。I-5–I-7 已写入 `tasks.md`，修复后进入 R3。

### Review R1

- **Result**: `fail`
- **Evidence**: 全新上下文审阅实际 diff/调用链并运行 92 个离线定向测试 + 61 passed；CP-R1/R2/R3/R6 pass，CP-U1 4/5，CP-R4/R5 fail，CP-U2 3/5。
- **Findings**:
  - I-1 `actionable/high`：`intent.py` 未覆盖“有…吗”“是否都存在”及多名称，可能落入 RAG/模型。
  - I-2 `actionable/high`：claims 未强制目录证据 `authoritative + PLATFORM_API`，普通 DEFINITION 可写否定存在结论。
  - I-3 `actionable/medium`：20261208 zip 早于最后测试改动，与工作区不同步；README 仍推荐 20261207 包。
  - I-4 `actionable/low`：AI_SERVICE/FEATURES/DESIGN/HANDOFF 仍有 EXISTENCE、旧 provider/model_client/test_model_provider 等过时描述。
- **Recommended Issues**: 已在 `tasks.md` 物化为 I-1–I-4，全部补回归后重新打包、更新文档并启动 Review R2。
