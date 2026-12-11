# 模型加固设计：fallback、上下文预算与字段级 claim

> 状态：设计已评审待开发（2026-12-08 裁决）。
> **2026-12-11 校正：本文的「现状」表锚定的是 R7 整体重写之前的代码，其中
> `ai_service/runtime/model_builder.py`、`ai_service/contracts/claims.py`（现 `claim.py`，56 行）、
> `driver.py` 均已不存在，`agent_max_repairs` 也不是现行配置项（repair 上限由
> `execution/generation.py` 的 `MAX_REPAIRS=1` 固定）。实施前必须按当前代码重新锚定。**
> 裁决：fallback **不允许跨供应商**，备用模型为同供应商 `qwen4-max`；上下文预算用**字符估算**；
> 字段级检查聚焦**特征相关字段**（特征身份/状态/来源/版本/上下游），**暂不考虑单位**
> （特征大多与单位无关）
> 口径基准：`docs/DESIGN.md` §7.3、§7.4；`docs/AI_SERVICE.md` §7–§9。

## 1. 现状（代码事实）

| 能力 | 现状 | 位置 |
| --- | --- | --- |
| 模型链路 | 单一 `OpenAICompatibleStructuredDraftBuilder`，无备用 | `ai_service/runtime/model_builder.py`、`ai_service/settings.py:59-65` |
| 上下文 | 只按条数与字符上限：`history[-20:]`、单条 `[:8000]`、`inputs[:100]` | `feature_assistant/agent/execution.py:20-32,55` |
| 字段级 claim | 仅 `ClaimKind.VERSION` 有专项校验 | `ai_service/contracts/claims.py:947` |
| 修复预算 | `agent_max_repairs=1`，REPAIR 最多一次 | `ai_service/settings.py:27`、`driver.py:142` |

## 2. 模型 fallback（同供应商）

### 2.1 原则

1. 只允许**同一供应商**的备用模型（相同 `MODEL_BASE_URL` 与凭据体系），不跨 vendor。
2. 只对**可重试传输错误**切换：超时、连接失败、HTTP 429、HTTP 5xx。
3. **校验失败不切换**：claim 不合法是确定性问题，换模型只会掩盖。
4. 单次请求最多一次 fallback，总模型调用仍受 `AGENT_MAX_MODEL_CALLS` 约束。

### 2.2 配置

```text
MODEL_BASE_URL / MODEL_API_KEY / MODEL_NAME          # 主模型，必需（不变）
MODEL_FALLBACK_NAME = qwen4-max                        # 可选；同供应商的备用模型名
MODEL_FALLBACK_ON = timeout,connect,http_429,http_5xx # 默认集合，可收窄不可扩大
```

- **不新增** `MODEL_FALLBACK_BASE_URL/API_KEY`：从设计上排除跨供应商可能。
- 配置校验：`MODEL_FALLBACK_NAME` 非空时必须与主模型同 `MODEL_BASE_URL`（由代码保证，不接受覆盖）。
- 生产 fail-closed 校验沿用现有模型三项规则，备用模型名不做占位检查（可为空）。

### 2.3 行为

```mermaid
sequenceDiagram
    participant D as Driver
    participant M as 主模型
    participant F as 备用模型(同供应商)
    D->>M: build_with_metadata
    alt 成功
        M-->>D: draft
    else 超时/429/5xx/连接失败
        M-->>D: 错误
        D->>D: 记录 model_call result=ERROR fallback=true
        D->>F: build_with_metadata
        alt 成功
            F-->>D: draft（Run.model=备用模型名）
        else 仍失败
            F-->>D: 错误 → MODEL_FALLBACK_EXHAUSTED
        end
    else INVALID_OUTPUT / claim 校验失败
        M-->>D: 不切换，走既有 REPAIR/DEGRADED
    end
```

- 指标与事件：`model_calls` 的 `model` 标签记录**实际成功**的模型；失败事件保留主模型错误码与 `fallback=true`。
- `Run.model` 写实际成功模型；诊断保留两次调用记录。
- 备用也失败 → 现有 DEGRADED 路径，新增稳定错误码 `MODEL_FALLBACK_EXHAUSTED`（不新增列，无迁移）。
- 未配置 `MODEL_FALLBACK_NAME` 时行为与当前完全一致。

## 3. 上下文预算（字符估算）

### 3.1 配置

```text
AGENT_CONTEXT_MAX_CHARS = 12000        # 总预算（question + inputs + history）
AGENT_CONTEXT_MIN_HISTORY_TURNS = 2    # 至少保留最近 N 轮，不被预算裁掉
```

- 不引入 tokenizer 依赖；字符预算按 UTF-8 字符数计，保守假设 1 字符 ≈ 0.5–1 token。
- 预算只作用于 Session 构造 `AgentRequest` 的阶段，AI-Service 不再二次裁剪（避免两处口径）。

### 3.2 裁剪算法

1. 固定保留：本轮 `question`（永不裁剪）与 `inputs`（先按现有 `[:100]` 与单条上限）。
2. 历史按轮次从新到旧累加，累计字符数不超过 `AGENT_CONTEXT_MAX_CHARS`。
3. 至少保留最近 `AGENT_CONTEXT_MIN_HISTORY_TURNS` 轮（即使超预算，也只裁更早的轮次）。
4. **按整轮丢弃**，不截断单条消息中段；单条仍保留现有 8000 字符硬上限。
5. 发生裁剪时：
   - `AgentRequest` 不新增字段（避免契约变更）；
   - worker 追加一条 `PHASE_CHANGED` 事件，payload 含 `context_truncated=true`、
     `dropped_history_turns`、`context_chars`、`budget_chars`；
   - 指标 `context_truncated_total`（维度 `channel`）。

### 3.3 与历史继承的关系

- 继承 `feature_ref` 时只从**保留下来的**历史轮次提取，避免引用已被裁剪的上下文。
- 若最近 `AGENT_CONTEXT_MIN_HISTORY_TURNS` 轮不足以定位（如两轮都被裁），返回澄清而非猜测。

## 4. 字段级 claim 检查

### 4.1 目标

防止模型把证据里没有的**具体值**写成事实：单位、版本、来源、上下游。

### 4.2 规则（聚焦特征字段）

| kind / 字段 | 必须能在绑定证据中找到的值 | 说明 |
| --- | --- | --- |
| 特征身份 | claim 提到的特征名、别名或 `feature_id` | **核心检查**：防止把不存在的特征名写进答案 |
| 特征状态 | `ACTIVE` / `DEPRECATED` / `OFFLINE` / `UNKNOWN` 等状态词 | 状态词必须与目录证据一致 |
| `SOURCE` | 来源表名、文档标题或 `source_id` | 防止编造来源 |
| `VERSION` | 沿用现有专项校验，统一走同一 normalizer | 防止编造版本 |
| `LINEAGE` | 上游/下游名称 | 防止编造血缘 |

**不做单位检查**（裁决：特征大多与单位无关，`UNIT` 只走现有结构校验，不加字段级值匹配）。

判定流程：

1. 归一化：NFKC → 去零宽 → 小写 → 去除所有空白与标点。
2. 抽取关键 token：特征名/别名、状态词、来源标识、版本号、上下游名称。
3. 在绑定证据文本中做**完整 token** 匹配（英文按词边界，中文按连续片段），不做模糊/编辑距离匹配。
4. 命中 → 通过；未命中 → 视为字段级无依据。

### 4.3 特征别名

- 别名表：`datasets/gold/feature_aliases.json`，结构：

```json
{"groups": [["user_gender", "用户性别", "gender"], ["user_content_click_list", "点击内容列表"]]}
```

- 匹配时把 claim 中的特征名展开为整组再比对；未在表中的名称不做等价推断。
- 表由业务维护，变更需同步评测金标；缺省时退化为严格匹配。

### 4.4 失败处理

- 不通过 → 消耗一次既有 REPAIR 预算（`agent_max_repairs=1`），把缺失字段作为修复提示。
- 仍不通过 → `DEGRADED`，稳定错误码 `CLAIM_FIELD_UNSUPPORTED`（含 kind 与缺失 token）。
- 该检查只做「值是否出现」的机械判断，**不替代语义支持**；语义层仍由人工抽检（`docs/EVAL_SYSTEM.md` §7.3）。

### 4.5 测试矩阵

每个 kind 至少覆盖：命中、未命中、大小写差异、全角/半角、零宽插入、单位别名等价、
跨证据命中（同 run 多条证据）、`RESTRICTED` 证据被过滤后的判定。

## 5. 影响面

| 项 | 影响 |
| --- | --- |
| 数据库 | 无迁移（`runs.model` 字符串列、`run_events.payload` JSON） |
| 公开 API | 无变化 |
| 契约 | `AgentRequest` 不加字段；`AgentOutcome` 错误码新增 2 个稳定值 |
| 配置 | 新增 `MODEL_FALLBACK_NAME`、`MODEL_FALLBACK_ON`、`AGENT_CONTEXT_MAX_CHARS`、`AGENT_CONTEXT_MIN_HISTORY_TURNS` |
| 兼容性 | 全部为可选配置；未配置时行为与当前一致 |
| 评测 | 字段级检查上线后接入「字段级无依据率」门禁 |

## 6. 开发顺序

1. 字段级 claim 检查（特征身份/状态/来源/版本/血缘）+ 特征别名表 + 测试矩阵（收益最大、风险最低）
2. 上下文预算 + 裁剪事件 + 指标
3. 模型 fallback（同供应商，备用 `qwen4-max`）+ 错误码 + 指标标签
4. 与评测指标打通（无依据率、fallback 触发率、裁剪率）

## 7. 待确认

1. **特征别名表**由谁提供初版、覆盖哪些特征（`datasets/gold/feature_aliases.json`）。
2. **备用模型确切 id**：裁决为 `qwen4-max`；若实际模型 id 不同请给出准确名称。
3. **上下文预算默认值**：`12000` 字符是否与实际模型上下文窗口匹配，是否需要按模型区分。
4. 字段级检查对 `USER_REQUIREMENT`/`USER_INPUT` 豁免（当前设计：豁免，只对事实型 kind 生效）。
