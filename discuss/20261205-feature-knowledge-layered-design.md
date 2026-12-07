# 2026-12-05：特征知识分层设计（权威层 / 证据层 / SOP 层）

> 性质：设计讨论与用户裁决记录，**未改代码、未改迁移**；本文不是当前态说明。
> 范围：特征咨询/查询/对口径/新增特征四类需求的意图分流、权威元数据伪接口、向量库数据模型简化、否定结论口径、SOP 独立集合。
> 关联：[20261204-feature-knowledge-rag.md](20261204-feature-knowledge-rag.md)（已实现 RAG 契约）、[20261205-ai-agent-architecture-research.md](20261205-ai-agent-architecture-research.md)（文档 RAG 与权威目录分层结论）、[20261205-feature-disambiguation.md](20261205-feature-disambiguation.md)（特征身份/消歧）。
> 前置事实：`datasets/` 是**检索评测集**（14 个 CSV + 20 条期望用例），不是向量库数据集；除 `00_uci_online_retail_fields.csv` 为 UCI 公开字段字典（CC BY 4.0）外，其余均标注 `SYNTHETIC-仅用于检索联调-非真实业务口径`。

## 1. 背景与问题

本项目服务算法、产品、运营对特征平台的日常需求，主要四类：

1. **咨询特征**：这个特征是什么、口径怎么定义；
2. **查询特征**：有没有这个特征、存在哪、谁负责、能否复用；
3. **对口径**：口径与实现是否一致、历史怎么讨论过；
4. **新增特征 / 流程问题**：没有特征时找谁、怎么提需求；已有特征如何注册、要填哪些文档。

现有实现只有文档 RAG（`knowledge_base` 的 `FEATURE_CHUNKS_COLLECTION` + `POST /retrieve`），存在三个结构性问题：

1. **权威事实缺失**：`query_feature` 仍是禁用占位（`NOT_IMPLEMENTED / FEATURE_CATALOG_NOT_AVAILABLE`），RAG 只能证明「文档里出现过某种说法」，不能回答「是否存在、当前线上版本、存储在哪、谁负责」。
2. **权威字段与证据字段混存**：表格导入把 `特征ID/状态/负责人/来源表` 与 `特征含义/加工逻辑` 写进同一行、同一 `source_type=MANUAL`，`trust` 默认 `trusted`。CSV 快照与平台真实元数据不一致时无法判断谁准，且平台变更后向量库静默过期。
3. **否定结论无依据**：向量检索没有相关性阈值（`datasets/manifest.json` 已注明「无关 query 也可能返回最近邻」），「RAG 没命中」不能作为「特征不存在」的依据。

## 2. 用户裁决（2026-12-05）

| 编号 | 议题 | 裁决 |
| --- | --- | --- |
| D1 | 切分粒度 | **不做字段级切分**。保持现有「一特征一档案」，问「单位是什么」直接带出整个特征描述（含 `单位：元`）即可 |
| D2 | 权威层 | 权威字段（id、存储索引名、离线表名、上下游、状态、版本）**只从权威接口取，不进向量库**；权威接口是 Agent 召唤与校验的一部分，Agent 最终依据「向量召回 + 权威校验」输出结果 |
| D3 | 向量库中的权威列 | 保留仅作**佐证与召回线索**；导入时标注 `trust=unverified` 或新增 `origin=EXPORT_SNAPSHOT`，与 `authoritative` 区分；新增来源维度 `origin`，不复用 `trust` 表达来源权威性 |
| D4 | 回答分工 | 存在性/状态/存储位置/负责人 → 权威接口；口径解释/加工逻辑/历史讨论 → 向量证据；两者冲突时**以权威接口为准，并显式提示「文档口径与平台元数据不一致」**，不静默采信一方 |
| D5 | 存储类型与血缘 | 归权威层，向量库不补；CSV 现有 `来源表/来源字段` 保留原样作线索 |
| D6 | 历史版本 | **不做多版本**。只服务当前口径；历史版本靠新增特征表达（`A_v1`、`A_v2` 是两个独立特征）。同 `feature_id` 不应同时存在 ACTIVE 与 DEPRECATED 两行 |
| D7 | SOP | 流程知识是**独立集合**，来源为飞书文档；可由模型结合过往同学类似问答，给出文档链接并引导执行步骤 |
| D8 | 否定结论 | 只允许来自权威接口（查不到 = 平台无此特征）；权威接口不可用时输出 `INSUFFICIENT_COVERAGE` + 转人工，**禁止推断「不存在」**；**否定时不引导开发，只给出「特征平台未查询到相似特征」的提醒** |

D6 与现有评测集的关系：`datasets/expected/retrieval_cases.jsonl` 的 R07（同身份 ACTIVE+DEPRECATED）与 R10（`as_of` 过滤）是**评测构造**，用于验证冲突暴露与过滤逻辑，不代表真实数据形态。按 D6，真实数据不应出现同一 `feature_id` 的两行状态。

## 3. 三层分工

| 层 | 内容 | 存储 | 回答什么 | 禁止 |
| --- | --- | --- | --- | --- |
| **权威事实层** | feature_id、名称/别名、状态、版本、负责人、存储类型、离线表名、在线索引名、上下游 | 权威接口（只读、类型化），**不进向量库** | 有没有、现在是否在线、存在哪、谁负责、能否复用 | 用向量相似度推断存在性 |
| **口径证据层** | CSV/Excel、飞书正式文档、生产 SQL、已解决工单 | 向量库 `FEATURE_CHUNKS_COLLECTION`（保持「一特征一档案」） | 口径怎么定义、怎么加工、历史上怎么讨论过 | 冒充权威目录；用 `trust` 表达来源权威性 |
| **流程知识层（SOP）** | 无特征时找谁/怎么提需求；已有特征如何注册、要填哪些文档 | 独立集合 + `source_type=SOP` | 流程怎么走、入口在哪、必填项是什么 | 与口径证据混检；自由生成流程步骤 |

意图分流（第一节点）：

```text
用户问题
├─ 咨询 / 查询 / 对口径 → 权威层 resolve + 向量召回 → 交叉校验 → 生成 + claim 校验 → 输出
├─ 流程 / 新增特征 / 注册 → SOP 路由（按 scenario）→ 模板渲染（角色 + 入口链接 + 必填项）
└─ 混合（既问口径又问怎么注册）→ 先权威+证据回答事实，再附 SOP 链接，不合并成一段自由文本
```

## 4. 权威元数据伪接口（最简，待真实接口替换）

设计目标：只读、类型化、权威、固定 host/path、超时与响应上限、禁止任意 SQL/URL；能取出特征元数据并支撑 D8 的否定结论。

> 状态：**伪接口，无真实后端**。字段名与语义待真实特征平台接口确认后替换；本节只定义本项目侧的调用契约与校验规则。

### 4.1 端点

```http
POST /api/v1/catalog/features/resolve
Content-Type: application/json
Authorization: Bearer <CATALOG_READ_TOKEN>
```

一个端点覆盖三类需要：精确解析、相似召回（用于 D8 的「未查询到相似特征」提醒）、coverage 声明。

### 4.2 请求

```json
{
  "refs": ["user_content_click_list"],
  "resource_id": null,
  "as_of": null,
  "include_similar": true,
  "top_k": 5
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `refs` | 是 | 待解析标识，1–20 项，每项 1–255 字符；可以是 feature_id、特征名或别名 |
| `resource_id` | 否 | 资源范围（离线表名/特征集/索引名）；非空时作为硬过滤 |
| `as_of` | 否 | 元数据时间点（ISO-8601）；为空取当前 |
| `include_similar` | 否 | 为 true 时，未精确命中则返回相似特征候选 |
| `top_k` | 否 | 相似候选上限，1–20，默认 5 |

约束：请求体上限 16 KiB；单次调用超时默认 3 秒、连接超时 1 秒；响应体上限 1 MiB。

### 4.3 响应

```json
{
  "resolved": [
    {
      "feature_id": "F_USER_CONTENT_CLICK_LIST",
      "feature_name": "user_content_click_list",
      "display_name": "用户内容点击列表",
      "aliases": ["内容点击列表"],
      "status": "ACTIVE",
      "version": "v3",
      "owner": "owner_user_behavior",
      "domain": "user_behavior",
      "storage": {
        "type": "REDIS",
        "offline_table": "dwd_user_content_click_di",
        "online_index": "fs_user_content_click_list"
      },
      "lineage": {
        "upstream": ["dwd_app_event_di", "dim_content_info"],
        "downstream": ["dws_user_click_1d", "model_rec_v2"]
      },
      "updated_at": "2026-12-01T00:00:00Z"
    }
  ],
  "similar": [
    {
      "feature_id": "F_USER_CONTENT_CLICK_CNT_1D",
      "feature_name": "user_content_click_cnt_1d",
      "display_name": "用户内容点击次数（近1天）",
      "status": "ACTIVE",
      "similarity": 0.82,
      "reason": "name_prefix"
    }
  ],
  "coverage": {
    "complete": true,
    "queried_scopes": ["feature_catalog"],
    "missing_partitions": [],
    "as_of": "2026-12-05T00:00:00Z",
    "snapshot_version": "catalog-20261205-01"
  }
}
```

字段约定：

| 字段 | 说明 |
| --- | --- |
| `resolved[]` | 精确命中的权威元数据；**空数组是「平台无此特征」的唯一合法表达** |
| `resolved[].status` | `ACTIVE` / `DEPRECATED` / `OFFLINE` / `UNKNOWN`；`UNKNOWN` 不得当作 `ACTIVE` 使用 |
| `resolved[].storage.type` | `HIVE_TABLE` / `REDIS` / `ES` / `HBASE` / `OTHER` |
| `resolved[].storage.offline_table` | 离线表名，可为空（纯在线特征） |
| `resolved[].storage.online_index` | 在线索引名，可为空（纯离线特征） |
| `resolved[].lineage.upstream/downstream` | 上下游标识数组，可为空数组；不得省略字段 |
| `similar[]` | 仅在 `include_similar=true` 且存在候选时返回；`similarity` 0–1，`reason` 为可解释原因 |
| `coverage.complete` | `true` 表示本次查询范围内权威目录完整，**只有此时允许否定结论** |
| `coverage.missing_partitions` | 未覆盖的域/资源/分片；非空时不得下否定结论 |

### 4.4 错误与不可用

| HTTP | error_code | 语义 | Agent 行为 |
| --- | --- | --- | --- |
| 200 | — | 成功；`resolved` 空 + `coverage.complete=true` = 平台无此特征 | 允许否定结论（D8） |
| 200 | — | `resolved` 空 + `coverage.complete=false` | `INSUFFICIENT_COVERAGE` + 转人工，禁止否定 |
| 400 / 422 | `INVALID_REQUEST` | 参数非法 | 不可重试，按输入错误处理 |
| 401 / 403 | `UNAUTHORIZED` / `DENIED` | 鉴权失败 | `DENIED`，不重试，转人工 |
| 404 | `NOT_FOUND` | 端点或资源不存在（**不是**「特征不存在」） | 按不可用处理，禁止当作否定结论 |
| 429 | `RATE_LIMITED` | 限流 | 可重试一次，超出则 `INSUFFICIENT_COVERAGE` |
| 500 / 502 / 503 | `UPSTREAM_UNAVAILABLE` | 上游不可用 | `INSUFFICIENT_COVERAGE` + 转人工 |
| 504 / 超时 | `CATALOG_TIMEOUT` | 超时 | `INSUFFICIENT_COVERAGE` + 转人工 |

关键约束：**`resolved` 空数组是唯一合法否定来源**；任何非 200 响应都不得解释为「特征不存在」。

### 4.5 与现有工具的关系

现有 `query_feature` 工具固定返回 `NOT_IMPLEMENTED / FEATURE_CATALOG_NOT_AVAILABLE`。接入真实接口后：

- 保留工具名与「只读、类型化、权威」定位；
- 失败映射到既有 `ToolResult` 状态（`DENIED` / `TIMEOUT` / `FAILED` / `INVALID_INPUT`），不新增状态；
- `INSUFFICIENT_COVERAGE` 需在工具结果或 outcome 层有对应表达（当前需确认落在 `DEGRADED` 还是 `HANDOFF`）；
- 禁止把它实现成「再包一层 RAG」或允许任意 SQL/URL。

## 5. 向量库数据模型（按 D1/D3/D5 简化）

保持「一特征一档案」，`content` 仍是多行文本（`特征名/特征含义/单位/数据类型/统计粒度/统计窗口/来源表/来源字段/加工逻辑/负责人/更新时间/资料版本/状态`），`chunk_id` 保持 `profile`。**不新增 `field_name/raw_value/anchor`**。

新增来源维度 `origin`，与 `trust` 解耦：

| 字段 | 取值 | 语义 |
| --- | --- | --- |
| `origin` | `PLATFORM_API` | 来自权威接口（权威层，**当前不写入向量库**） |
| `origin` | `EXPORT_SNAPSHOT` | 人工导出的表格快照（CSV/Excel），仅作佐证与召回线索 |
| `origin` | `FEISHU_DOC` | 正式飞书文档 |
| `origin` | `CODE_SQL` | 生产代码/SQL 文本 |
| `origin` | `TICKET` | 历史工单/群答疑 |
| `origin` | `SOP` | 流程知识（独立集合） |
| `trust` | `authoritative` / `trusted` / `unverified` | **内容本身**的可信程度，不再承担来源权威性 |

裁决后果：

1. 表格导入默认 `origin=EXPORT_SNAPSHOT`；其中 `状态/负责人/特征ID/来源表` 等权威列**只作线索**，不得作为事实依据。
2. `trust` 语义收窄为内容可信度：表格默认仍可 `trusted`（内容来自可信资料），但因 `origin=EXPORT_SNAPSHOT`，其权威列不具权威性。
3. 判定规则：**权威类字段（存在性/状态/存储位置/负责人/版本）只认 `origin=PLATFORM_API` 的来源**；向量库中这些列一律只作线索。
4. 冲突处理：向量证据与权威接口不一致时，以权威接口为准，并**显式输出「文档口径与平台元数据不一致」**及两侧来源定位，不静默采信一方。
5. 存储类型与血缘不在向量库补齐（D5）；CSV 的 `来源表/来源字段` 保留原样。
6. 不做多版本（D6）；`as_of` 仅作为资料更新时间过滤，不作为历史口径回放。真实数据同 `feature_id` 单行。

SOP 集合（`source_type=SOP`，独立集合）记录字段：

| 字段 | 说明 |
| --- | --- |
| `scenario` | `NO_FEATURE`（无特征）/ `REGISTER_EXISTING`（已有特征注册）/ `SPEC_CHANGE`（口径变更）/ `ACCESS_APPLY`（权限申请） |
| `title` / `content` | SOP 标题与正文（步骤说明） |
| `owner_role` | 责任角色（如特征平台值班、算法负责人） |
| `entry_url` | 入口链接（飞书文档/平台页面） |
| `required_fields[]` | 必填项清单 |
| `steps[]` | 步骤（有序） |
| `prerequisites[]` | 前置条件 |
| `trust` / `visibility` / `source_version` | 与现有契约一致 |

SOP 回答用**模板渲染**（角色 + 入口链接 + 必填项清单 + 步骤），不自由生成流程；过往同学问答作为补充证据（`source_type=TICKET`、`origin=TICKET`、`trust=unverified`），只提供文档链接与参考，不作为流程依据。

## 6. 回答与校验规则

| 层 | 校验内容 | 手段 |
| --- | --- | --- |
| L1 引用合法性 | 证据 ID 属于本次检索、`source_type` 合法、`source_version` 稳定、`visibility` 允许、`trust` 达标 | 已有，确定性 |
| L2 权威一致性 | 存在性、状态、存储位置、负责人、版本与权威接口一致 | 确定性比对；冲突显式提示（D4） |
| L3 语义忠实 | 自由文本 claim（口径解释、用法）是否被原文支持 | 离线回归 + 线上 shadow，不作同步硬门禁 |

D8 落地规则：

1. 「平台无此特征」只在 `resolved` 为空且 `coverage.complete=true` 时成立。
2. 权威接口不可用、超时、`coverage.complete=false` 或 `missing_partitions` 非空 → 输出 `INSUFFICIENT_COVERAGE` + 转人工，**禁止**推断「不存在」。
3. 否定时的输出是「特征平台未查询到相似特征」的提醒；`similar[]` 非空时一并列出相似候选供用户确认。
4. **否定结论里不自动拼接开发引导**。用户继续问「那怎么办 / 怎么提需求」时，才走 SOP 路由给出文档链接与步骤。
5. 向量 RAG 无命中不构成任何否定依据（无相关性阈值）。

## 7. `datasets/` 现状核对与待补用例

已满足：22 列覆盖名称/别名/中文名、身份与范围（特征ID、业务域、资源ID）、口径正文（特征含义、加工逻辑）、结构化字段（单位、数据类型、统计粒度、统计窗口）、存储线索（来源表、来源字段）、治理（负责人、状态、可信等级、可见范围）、版本与时效（更新时间、资料版本、文档链接）；列名可被导入器 `COLUMN_ALIASES` 自动识别。

不满足：

| 维度 | 结论 |
| --- | --- |
| 权威/证据分层 | 不满足：权威列与口径证据同源同 `trust` 语义，需引入 `origin` |
| 存储类型与血缘 | 不满足：缺存储类型、在线索引、上下游；按 D5 归权威层，向量库不补 |
| SOP | 缺失：无流程类数据、无 `source_type=SOP`、无独立集合 |
| 否定结论 | 无评测用例；R14 只能用不可能的 `resource_ids` 才稳定得到空集 |
| 历史版本 | 按 D6 不需要；R07/R10 为评测构造，真实数据不应出现同 `feature_id` 两行 |

待补评测用例（本次未写入 `datasets/`，待真实接口与真实资料到位后补）：

| 编号 | 场景 | 期望 |
| --- | --- | --- |
| C01 | 权威接口命中 + 向量证据一致 | 正常回答，权威字段来自接口 |
| C02 | 向量证据状态与权威接口状态冲突 | 以接口为准，显式提示不一致 |
| C03 | 权威接口 `resolved` 空 + `complete=true` | 「未查询到相似特征」提醒，无开发引导 |
| C04 | 权威接口 `resolved` 空 + `complete=false` | `INSUFFICIENT_COVERAGE` + 转人工，无否定结论 |
| C05 | 权威接口 503 / 超时 | `INSUFFICIENT_COVERAGE` + 转人工，无否定结论 |
| C06 | 权威接口 404 | 按不可用处理，不得当作「特征不存在」 |
| C07 | 权威命中但向量无命中 | 仍可回答存在性/存储/负责人；口径部分标记无证据 |
| C08 | 向量命中但权威 `resolved` 空 | 以权威为准输出未查询到，附文档线索并提示可能过期 |
| C09 | SOP 路由：`NO_FEATURE` | 模板化角色/入口/必填项，无自由生成步骤 |
| C10 | 否定结论后追问「怎么提需求」 | 转入 SOP，不与否定结论混排 |

## 8. SOP 草稿

- 草稿位置：`datasets/sop/feature_platform_sop.md`（人读）与 `datasets/sop/feature_platform_sop.jsonl`（可导入结构）。
- **来源限制**：公开网络只能找到通用特征平台文档（阿里云 PAI FeatureStore、Azure ML managed feature store、腾讯云 WeData 特征管理、Google Cloud Feature Store、Feast），**不含本项目内部 SOP**；内部飞书文档无访问权限，未下载。
- 草稿中的角色、入口链接、必填项、审批人**全部为占位符，标注「待确认」**，不得作为正式流程对外输出。
- 公开资料仅用于「注册特征通常需要哪些字段」的结构参考（见草稿「字段参考来源」），不代表本平台要求。

## 9. 限制与待确认

1. 权威接口为伪接口，字段名、语义、`storage.type` 枚举、上下游标识格式均待真实接口确认。
2. `INSUFFICIENT_COVERAGE` 在现有 outcome 层的落点（`DEGRADED` 还是 `HANDOFF`）待确认。
3. `origin` 字段需在 `knowledge_base` 的 schema、导入器与 `/retrieve` hit 中贯通；属新增 scalar 字段，按既有约束需**换新集合名重建**，不能原地兼容。
4. SOP 集合名、`scenario` 枚举与模板渲染位置（AI-Service 还是 Session）待定。
5. 权威接口的鉴权方式（Bearer token / 内部网络）、限流与 SLA 待确认。
6. 未做真实资料、真实接口、真实租户联调；未做 Recall@k、引用正确率等质量评测。
7. 本文未改代码、未改迁移、未改 `docs/`；实现前需另立实施文档并按 AGENTS.md 完成 DoD。

## 10. 参考

- [Configure a FeatureStore project（阿里云 PAI）](https://help.aliyun.com/en/pai/configure-featurestore-items)：特征实体/特征视图/标签表/模型特征的创建步骤与关键参数，用于 SOP「注册要填哪些字段」的结构参考。
- [教程 1：开发和注册功能集（Azure ML managed feature store）](https://learn.microsoft.com/zh-cn/azure/machine-learning/tutorial-get-started-with-feature-store?view=azureml-api-2)：特征存储实体、特征集规范、注册与物化流程。
- [数据开发治理平台 WeData 特征管理（腾讯云）](https://cloud.tencent.com.cn/document/product/1267/127277)：特征表基础信息、批量导入、离线到在线同步。
- [Feature Store 简介（Google Cloud）](https://docs.cloud.google.cn/gemini-enterprise-agent-platform/machine-learning/featurestore/latest/overview?hl=zh-cn)：特征注册表的作用与注册条件。
- [Feast Quickstart](https://docs.feast.dev/v/untitled/getting-started/quickstart)：`feast apply` 注册特征定义的最小流程。
- 上述均为**外部公开文档**，非本项目口径；核验状态：2026-12-05 通过网络检索读取正文，未做本地复现。

## 11. 追加：数据集按本设计整改（2026-12-05）

原 `datasets/feature_csv` 的 14 个 CSV 列名可被现有导入器解析，但按本设计只有「口径证据」定位部分成立，已整改：

1. **权威/证据分层**：整批 CSV 的来源语义声明为 `EXPORT_SNAPSHOT`，但**不把 `origin` 写成 CSV 列**——它是导入器/记录字段，不是业务表格列；KB 尚未贯通该 scalar 字段，AI-Service 对旧集合/未返回 `origin` 的 hit 默认按 `EXPORT_SNAPSHOT` 处理，待 KB 实现后由导入器统一写入。CSV 中的状态/负责人/特征ID/来源表仍只作召回线索。
2. **D6 不做多版本**：`08_refund_rate_active.csv` 与 `09_refund_rate_deprecated.csv`（同 `F_REFUND_RATE_30D` 两状态）移至 `datasets/adversarial_csv/`，只用于独立对抗集合验证冲突/`as_of`，不得导入正常证据集合。生成脚本增加 D6 校验：正常集合内同一 `feature_id` 只能出现一行。
3. **存储与血缘**：未向 CSV 增加存储类型、在线索引、上下游列；这些只出现在权威目录响应样例 `datasets/expected/catalog_resolve_responses.json`（C01–C08）。CSV 的来源表/来源字段继续保留作线索。
4. **序列特征**：新增 `14_user_sequence_features.csv`，含 `user_content_click_list`、`user_like_list`、`user_item_exposure_list`、`user_search_query_list`、`user_pay_item_list` 及对照用 `user_content_click_cnt_1d`；正文写清元素类型、顺序、长度、去重、取消行为与窗口，保持「一特征一档案」，不做字段级切分。
5. **用例**：`retrieval_cases.jsonl` 增至 26 条；R07/R10/R20 标记 `dataset=adversarial`，新增 R21–R26 序列召回与精确身份过滤。新增 8 个权威目录离线响应样例，但**未**新增 C01–C10 的自动化断言（伪接口后端与冲突提示尚未实现）。
6. **SOP**：`datasets/sop/feature_platform_sop.jsonl` 的 4 个场景保留；当前 KB `SourceType` 不含 `SOP`、无 SOP 集合/导入器，**不能**用 `import_data table` 或现有 `/retrieve` 导入。需等 SOP 集合与 `source_type=SOP` 实现后另写导入路径。

实测：正常证据 **13 个 CSV / 35 行**、对抗构造 **2 个 CSV / 2 行**，在 knowledge_base `.venv` 下逐文件 `--dry-run` 均 `failed=0`；生成脚本 Ruff 通过。未执行正式 Milvus 写入。
