# 意图识别现状 review 与演进方案

> 日期：2026-12-08  
> 性质：代码 review + 外部机制调研 + 设计建议；**本轮未修改分类器或主链路代码**  
> 核验范围：当前 `ai_service/runtime/intent.py`、Driver、Workflow、请求上下文、相关设计文档与测试；外部资料以官方文档和本仓库既有调研为主  
> 关联：[系统架构与模块手册](../docs/ARCHITECTURE.md)、[AI-Service 当前态](../docs/AI_SERVICE.md)、[EVAL_SYSTEM.md](../docs/EVAL_SYSTEM.md)、[20261203-agent-routing-research.md](20261203-agent-routing-research.md)

## 1. 直接结论

当前意图识别**确实是纯确定性规则**：NFKC/不可见字符归一化、关键词、大量正则、名称提取和兼容矩阵；没有 LLM 分类、embedding 分类或模型 function calling 参与。`IntentResult.provenance` 虽允许 `dictionary/embedding/llm`，当前唯一实现固定返回 `rule`。

**不建议推倒重来，也不建议直接改成“让 LLM 自由选工具/Workflow”。** 最合适的目标是：

```text
高精度规则前置
  → 必要时一次有界上下文消解 + 结构化语义分类/槽位抽取
  → 服务端策略校验、缺失槽位澄清
  → 静态 Workflow / 工具执行
```

原因是：

1. 存在性、权限、目录覆盖、否定结论等高危路由必须继续由确定性代码兜底；
2. 当前规则对“有没有/是否在目录/是否登记”等大量中文变体做了高精度封闭匹配，直接放弃会回退已有能力；
3. 规则的主要问题不是“不够复杂”，而是**自然语言泛化、业务词误伤、跨轮上下文和域外拒答**；
4. LLM 适合解决语义歧义、省略指代、多意图和口语名称，不适合决定任意工具、SQL、URL 或最终业务事实；
5. 是否值得增加一次模型调用，应由标注集上的路由错误率、延迟和成本证明，而不是仅凭“规则看起来土”。

## 2. 当前实现事实

### 2.1 调用位置与输入

- `AgentDriver._drive` 调用 `self._classifier.classify(request.question)`，只传本轮问题，没有传 `request.history`。
- `RuleBasedIntentClassifier.classify(question)` 的处理顺序大致为：
  1. 文本归一化与问候；
  2. 业务词命中则 `UNSUPPORTED`；
  3. 混合存在性、多对象选择问的澄清；
  4. 属性/文档问法与存在性问法判定；
  5. 存在性名称提取、严格单名称白名单和中英文 residual 校验；
  6. 需求词 → `FEATURE_REQUIREMENT`；
  7. 特征词 → `FEATURE_CONSULTATION`；
  8. 知识词 → `KNOWLEDGE_QA`；
  9. 其余 fallback 为低置信 `KNOWLEDGE_QA`。
- `validate_compatibility` 校验 TaskIntent/FeatureRoute 组合及 `BUSINESS_QUERY_DISABLED`。
- `WorkflowRegistry` 将有限意图映射到静态 Workflow；模型不能动态注册 workflow。

### 2.2 规则已经承担的不只是“七分类”

当前分类器还负责：

- `aspects`：定义、单位、来源、版本、用法、血缘、质量、存在性等；
- `feature_ref` / `normalized_feature_ref`：字段样式、中文名/口语名称和前缀规范化；
- 存在性严格单名称判断，防止把第二个名称或复合句只取一个 ref 后误答；
- 多名称、多方面、代词和模糊名称的固定澄清；
- 部分英文存在性问法与 residual token 白名单。

因此，**不能只拿一个七分类 LLM 替换整个文件**。名称边界和存在性安全策略必须保留为独立的后处理/策略层。

### 2.3 已观察到的具体误判

以下为 2026-12-08 使用项目 `.venv` 直接调用当前分类器的实测输出；只代表这组探针，不是全量准确率。

| 输入 | 实际输出 | 问题 |
| --- | --- | --- |
| `order_pay_amount_1d 的统计口径是什么？` | `UNSUPPORTED` / `BUSINESS_QUERY_DISABLED` | `_BUSINESS_WORDS` 中的“统计”先于特征/口径规则，误伤“统计口径、统计窗口、统计粒度” |
| `今天北京天气怎么样？` | `KNOWLEDGE_QA`，confidence 0.4，`fallback` | 没有真正的域外意图，随后可能走 RAG，而不是直接 DECLINE |
| `帮我写一首关于春天的诗。` | `KNOWLEDGE_QA`，confidence 0.4，`fallback` | 同上；最终可能表现为无证据降级，而非明确范围拒答 |
| `它来自哪张表？` | `KNOWLEDGE_QA`，无 ref、无澄清 | 分类器不读 history；既没有继承上文特征，也没有可靠识别“缺少主体” |
| `怎么注册一个新特征？` | `FEATURE_CONSULTATION`，aspects 为空 | 缺少 SOP/流程意图；当前 SOP 模板未接入 Driver |
| `平台有 user_gender 吗？` | `FEATURE_CONSULTATION` / `EXISTENCE` / ref=`user_gender` | 符合预期 |
| `这个特征怎么接入？` | `FEATURE_CONSULTATION` / `USAGE`，ref=None | 识别为用法，但“这个”缺少上文时未强制澄清 |

测试方面，`tests/test_feature_intent_ref.py` 对特征名、存在性句式、复合句和英文 residual 已有大量回归；但上述“统计口径”、明显域外问题、跨轮 history 与 SOP 分流没有形成对应测试。规则越复杂，越需要把这些 case 固化成数据驱动的混淆矩阵，而不是继续向单个文件追加词表。

## 3. 架构 review 发现的相关缺口

这些问题不应全部归因于“意图识别不够智能”：

| 缺口 | 事实 | 影响 |
| --- | --- | --- |
| 跨轮继承未实现 | `EVAL_SYSTEM.md §5.2` 已明确标为待实现；Driver 不传 history | “它的单位/来源/状态”可能丢失主体；仅把 history 给回答模型不能修复检索 query |
| 检索 query 未改写 | `_gather_knowledge` 使用本轮 question + 可选 `intent.feature_ref` | 即使模型在回答阶段理解指代，RAG 召回仍可能缺少关键词 |
| SOP 未接入 | `runtime/sop.py` 只有记录与固定模板；Driver/Workflow 没有调用；KB 也无 SOP 检索集合 | “怎么注册/申请权限/新增后找谁”不能按设计输出流程 |
| 需求 workflow 名不副实 | `FEATURE_REQUIREMENT` 复用通用事实回答，没有独立需求草稿生成器；`FEATURE_GAP/CHANGE` 被禁止 | 不能把“已注册 workflow”理解为完整需求分析/草案能力 |
| 置信度基本是装饰字段 | 规则给 0.4/0.65/0.75/0.9，但 Driver 没有依据低置信触发二次分类或澄清 | 低置信 fallback 仍直接进入 RAG |
| 业务词表过宽 | “统计”等词不区分“统计口径”和“线上有多少/报表数据” | 高精度规则产生明显误杀 |
| 目录/知识覆盖依赖外部事实 | 目录仍是伪接口，真实覆盖与权限未验收 | 即使意图正确，存在性、状态、来源等回答仍可能不可评测 |

## 4. 外部机制与“最佳实现”辨析

### 4.1 Anthropic：路由可以由 LLM 或传统分类器完成，分支必须确定

Anthropic 将 routing 定义为“分类输入并导向专门的后续任务”，并明确分类可以由 LLM 或更传统的分类模型/算法完成；其建议是保持简单、可组合，只有在复杂任务确实需要时才增加复杂度。[cite:1]

对本项目的启示：**LLM 不是 routing 的必要条件，确定性 Dispatcher 才是关键。** 模型可以参与分类，但分类结果不能直接等于可执行函数或任意工具。

### 4.2 Dify：语义分类与条件分支分开

Dify 的 Question Classifier 文档说明，该节点由 LLM 根据类别名称和描述判断输入应走哪条路径；快速模型可用于简单类别，强模型可用于细微区分，并可用 instructions 描述边界。[cite:2]

这与本项目早期调研一致：语义分类负责模糊自然语言，`if/else`、权限、参数校验和业务策略负责确定性分支。[cite:3] 不建议把所有规则都塞进 LLM prompt，也不建议让分类器生成流程图。

### 4.3 结构化输出框架：保证 schema，不保证业务正确

Pydantic AI 的公开文档强调类型化依赖、结构化输出、校验失败后的 reflection/retry，以及工具参数校验。[cite:4] OpenAI 等模型厂商的 Structured Outputs 同样解决 JSON Schema 约束问题。它们能降低非法枚举、缺字段和类型错误，但不能保证：

- 意图标签符合业务定义；
- 抽取的 feature_ref 是正确对象；
- 多轮指代选择了正确历史；
- 分类置信度 calibrated；
- 后续目录/RAG 有完整覆盖。

因此，**最佳实现不是“换一个更强的模型输出 IntentResult”，而是建立评测、策略校验和兜底路径。**

### 4.4 仓库内参考项目的实际可核验范围

本仓库 `discuss/reference/` 当前为空，未发现 LangBot、Dify、FastGPT、Chatwoot 等项目的实际源码副本。可阅读的是：

- [20261203-agent-routing-research.md](20261203-agent-routing-research.md)：记录了对远程源码/官方文档的机制对照；
- [20261126-vendor-ai-research.md](20261126-vendor-ai-research.md)：厂商客服与知识问答实践；
- 当前 `datasets/` 与 `docs/EVAL_SYSTEM.md`：本项目自己的评测场景。

因此，“阅读项目内参考项目”目前只能落实为阅读既有调研摘录，不能声称重新阅读了本地参考项目源码。若后续需要逐行核对 Dify/FastGPT 的最新实现，应固定版本/commit 后再取官方源码，而不是依赖旧摘要推断当前行为。

## 5. 推荐的目标设计

### 5.1 输出拆成三层，而不是一个 intent 字符串

建议新增内部 `ConversationUnderstanding`（名称可调整），至少包含：

```json
{
  "task_intent": "feature_consultation",
  "aspects": ["source"],
  "feature_mentions": [
    {"text": "它", "resolved_name": "order_pay_amount_1d", "source": "history"}
  ],
  "resolved_query": "order_pay_amount_1d 来自哪张来源表？",
  "sop_scenario": null,
  "multi_intent": false,
  "out_of_scope": false,
  "confidence": 0.0,
  "needs_clarification": false,
  "clarification_reason": null,
  "provenance": "llm"
}
```

关键约束：

- `task_intent` / `aspects` / `sop_scenario` 只能取服务端枚举；
- `resolved_query` 只用于检索，不覆盖原始 `question` 和输入快照；
- 模型可以提出名称与历史指代候选，最终必须经过名称规范化和历史唯一性检查；
- 不允许输出 URL、SQL、tool name、workflow name、permission 或“是否存在”的事实结论；
- 现有 `IntentResult` 可作为兼容产物，避免一次性改动全部 Driver/事件/测试。

### 5.2 推荐执行顺序

```text
原始 question + 最近必要 history
  │
  ▼
A. 确定性前置
  ├─ 空文本、问候、显式命令、选择 token、NFKC
  ├─ 高精度存在性/目录问法与名称安全检查
  └─ 明确的多名称/复合方面 → 固定澄清
  │
  ├─ 高置信且结构完整 → 直接进入 Policy
  ▼
B. 有界语义理解（仅在需要时）
  ├─ 输入：当前问题 + 最近 1–3 轮已确认实体/问答摘要
  ├─ 任务：指代消解、意图、方面、SOP 场景、域外判断、查询改写
  ├─ 严格 JSON Schema、低温度、一次修复、短超时和 token 上限
  └─ 失败/超时/非法输出 → 保留规则结果或澄清，不阻塞高危路径
  │
  ▼
C. 确定性 Policy
  ├─ 枚举/兼容性/名称/历史唯一性校验
  ├─ 存在性与属性问句消歧
  ├─ 缺失必要主体或多对象 → 固定澄清
  ├─ 权限、scope、目录覆盖策略
  └─ 映射到静态 Workflow
  │
  ▼
D. 既有 Driver / Catalog / RAG / Model / Claims / Renderer
```

### 5.3 哪些走快路径，哪些走语义路径

| 场景 | 建议 |
| --- | --- |
| 问候、`/收集`、候选选择回调 | 纯规则，不调用理解模型 |
| 明确字段名 + 单一存在性问法 | 保留当前高精度规则和严格单名称校验 |
| 明确字段名 + 定义/单位/来源 | 规则可直接处理；“统计口径”等业务误伤先修词表优先级 |
| 无主体的“它的单位/来源/状态” | 先做有界历史继承；多候选或多历史名称则澄清 |
| 中文名、口语描述、错别字、宽泛问法 | 语义抽取/查询改写 + 目录候选，不直接把整句当特征名 |
| 天气、写诗、预算、组织架构 | 增加明确的 `OUT_OF_SCOPE`；语义模型可辅助，但需保留安全 fallback |
| 注册、权限、新增、流程、找谁 | 新增 `SOP_GUIDANCE` 意图和 scenario，接 SOP 模板/检索，不走通用 RAG 自由生成 |
| 多问题、多特征、存在性+口径混合 | 默认拆分或一次只处理一个对象；不要只取第一个名称后回答整句 |
| 需求/缺口 | 先查目录与已有特征；独立需求草案 workflow 未实现前，不宣称已支持 |

### 5.4 不建议的方案

1. **全部交给一次 LLM 自由分类并直接选工具**：高危存在性和权限边界不可控，且增加不必要延迟。
2. **为每个意图训练一个文本分类模型**：当前样本和真实语料不足，训练、版本和阈值维护成本高于收益；可在积累足够标注后再评估 embedding/小模型。
3. **上多 Agent 或让 Router agent 自主规划**：当前流程固定、QPS 低，多 Agent 会增加状态、成本和评测复杂度。
4. **把 history 全部塞进分类 prompt**：只带最近 1–3 轮的实体、用户问题和已验证回答摘要，避免旧话题和噪声。
5. **只优化分类准确率，不改检索**：分类正确但 query 仍缺主体、知识无覆盖或目录不可用时，最终答案仍会失败。

## 6. 分阶段落地建议

### P0：先建立可回归基线（不改架构）

1. 从现有金标、真实脱敏 bad case 和本轮探针建立 `intent_cases.jsonl`：
   - 输入当前问题、必要 history；
   - 期望 task/aspects/feature_ref/ref_source/clarification/out_of_scope；
   - 记录来源（合成/真实）和版本。
2. 增加数据驱动测试，至少覆盖：
   - `统计口径/统计窗口/统计粒度` 不得因“统计”进入业务查询；
   - 天气/写诗/预算/组织架构 → 域外；
   - `它来自哪张表/它的单位呢` 的历史继承或澄清；
   - 注册/权限/新增流程 → SOP（实现后）；
   - 多名称、存在性+属性、中文口语名保持现有安全行为。
3. 输出混淆矩阵：按 task、aspect、ref、clarify、out-of-scope 分别统计，不把它们混成一个“意图准确率”。

### P1：低风险规则修复 + 有界历史继承

- 收窄 `_BUSINESS_WORDS` 中“统计/报表”等歧义词，或要求与“线上/当前/多少/任务状态”等共现；
- 增加明确的域外高置信规则；低置信 fallback 改为澄清或受限知识回答，而不是默认业务知识；
- 按 `EVAL_SYSTEM.md §5.2` 实现最近轮次实体继承、唯一性检查、`ref_source=history` 和 RAG query 改写；
- 所有继承只影响检索参数，不放宽存在性和 claim 门禁。

### P2：按需引入结构化语义理解

触发条件建议：真实样本中规则无法覆盖的语义错误已占显著比例，且单靠词表修补导致回归持续增加。具体阈值由 P0 基线确定，不预先编造数字。

实施要求：

- 复用现有模型网关，但为理解调用单独配置超时、max tokens、调用开关和预算；
- 输出严格 schema，一次修复；失败回退规则；
- 记录 `provenance=llm/rule`、延迟、token、修复率和 fallback 原因；
- 先 shadow 运行，只记录“规则 vs 模型”的差异，不直接改变线上答案；
- 在金标和真实样本上证明收益后再开启强制路由。

### P3：SOP 与需求意图独立建设

- 将 `SOP_GUIDANCE` 纳入契约和 Workflow Registry；
- 先使用明确场景规则 + 固定模板，接入真实 SOP 记录后再做检索；
- 将“新增特征/变更口径/权限申请”与普通咨询分开；
- 需求草案只有在具备必填槽位、已有特征候选和明确输出 schema 后再开放。

## 7. 验收指标

意图层至少单独评测：

| 指标 | 说明 |
| --- | --- |
| Task macro-F1 / 混淆矩阵 | 覆盖不均衡类别，避免只看总体 accuracy |
| Aspect 准确率 | 多标签分别计算，尤其 EXISTENCE/SOURCE/USAGE |
| feature_ref 精确率/召回率 | 区分显式名称、口语名称和 history 继承 |
| 错误歧义率 | 应澄清却直接回答、不应澄清却反复追问 |
| 域外拒绝召回/误拒率 | 天气/写诗等应拒绝；正常平台问题不应被误拒 |
| 高危存在性漏判率 | 存在性被当成普通定义/属性的比例，必须单独看 |
| 路由后最终成功率 | 正确意图前提下，目录/RAG/模型/claim 仍失败的比例 |
| P50/P95 与额外 token 成本 | 语义理解层带来的开销，按 provenance 分开统计 |

最终仍以端到端结果为分母：**意图正确但检索无证据、目录不可用或 claim 不支持，不应被包装成“意图优化已解决”。**

## 8. 外部来源

<a id="cite-1"></a>[cite:1] Anthropic, *Building effective agents*（routing、简单可组合 workflow、LLM/传统分类器均可）. https://www.anthropic.com/engineering/building-effective-agents

<a id="cite-2"></a>[cite:2] Dify Docs, *Question Classifier*（LLM 语义分类、类别描述、模型选择与边界 instructions）. https://docs.dify.ai/en/use-dify/nodes/question-classifier

<a id="cite-3"></a>[cite:3] 本项目，《Agent 意图识别、路由与执行机制调研》，2026-12-03（Dify/FastGPT/LangBot 等远程源码与官方文档的历史机制对照；本轮未重新 clone 或逐行核验）. [20261203-agent-routing-research.md](20261203-agent-routing-research.md)

<a id="cite-4"></a>[cite:4] Pydantic AI Docs, *Overview / Output / Tools*（类型化输出、校验失败反思重试、工具参数校验）. https://ai.pydantic.dev/ ；https://ai.pydantic.dev/output/ ；https://ai.pydantic.dev/tools/
