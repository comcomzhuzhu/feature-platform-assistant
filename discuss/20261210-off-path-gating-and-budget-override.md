# 复核整改：OFF 路径门禁与预算覆盖（2026-12-10）

> 依据：[20261210-deployment-verification-acceptance-review.md](20261210-deployment-verification-acceptance-review.md)
> §3.1（生产代码越界 + 记录失实）与 §3.2（预算重设未在部署侧生效）。
> 本次只改 AI-Service 草稿构建与部署脚本；不改 claims 校验器、`CONTRACT_VERSION`、
> `AgentEventType`、开关默认值，不触发任何部署或放量。

## 1. OFF 路径门禁（模型后处理与 prompt）

### 问题

`_normalize_version_claims`、`_ensure_data_type_claim` 与 `_decode_first_json`
（`Extra data` 容错）在 draft 构建中无条件生效，两处 prompt 收紧也无条件下发，
会改变 `AGENT_UNDERSTAND_ROUTING_ENABLED=false` 时的 answer/claims，
违反卡 E「开关关闭时行为与改动前一致」的不变量。

### 变更

- `OpenAICompatibleStructuredDraftBuilder` 新增构造参数
  `routing_fixes_enabled`（默认 `False`）；`from_settings` 取自
  `settings.agent_understand_routing_enabled`。
- 关闭时（OFF）：
  - 使用严格 `json.loads`，`Extra data` 仍按 `MODEL_INVALID_OUTPUT` 拒绝；
  - 不做 VERSION claim 归一；
  - 不补数据类型 claim；
  - prompt 恢复改动前文本：版本规则为“不得推断当前线上版本”，不包含数据类型规则。
- 开启时（ON）：保留既有修复——VERSION 归一、按 intent 特征补数据类型、
  `Extra data` 只取首个完整 JSON 对象、prompt 收紧。
- `understanding.py` 的纠偏只作用于 `understanding` 对象，本身仅 ON 路径产生，
  不额外加开关。

### 契约与限制

- 无新增环境变量；`routing_fixes_enabled` 为内部构造参数，
  生产取值完全由 `AGENT_UNDERSTAND_ROUTING_ENABLED` 决定。
- 不改 `ai_service/contracts/claims.py`、`CONTRACT_VERSION`、`AgentEventType`。
- OFF 路径的真实模型输出无法用单测逐字节锁定；回归基线锁定在
  确定性解析、后处理与 prompt 文本层面。

### 实测

```text
ruff check feature_assistant ai_service tests datasets
All checks passed!

pytest -q
898 passed, 2 warnings
```

新增 4 条：OFF 严格 JSON、OFF 不改写 VERSION、OFF 不补数据类型、
prompt 随开关切换；`from_settings` 开关映射并入既有用例。

## 2. 预算覆盖机制（部署侧）

### 问题

`deploy.sh` 的 `sync_env_defaults` 只补缺失 key、不覆盖现网值，
卡 F 的 `24/5/12/3` 未生效；现网仍为 `90/8/60/3`。

### 变更

- 新增显式覆盖入口：

```bash
APPLY_BUDGET_DEFAULTS=true bash deploy.sh
```

- 仅在变量为 `true` 时覆盖以下四项，并打印旧值→新值：
  `AGENT_RUN_BUDGET_SECONDS=24`、`RAG_RETRIEVAL_TIMEOUT_SECONDS=5`、
  `AI_MODEL_TIMEOUT_SECONDS=12`、`AGENT_UNDERSTAND_TIMEOUT_SECONDS=3`。
- 默认仍只提示差异，不覆盖现网值；`.env.production` 的现值不会被隐式修改。

### 决策与状态

- 默认不自动覆盖：属生产配置变更，需逐项授权并记录现值。
- 本次**未在部署环境执行覆盖**，现网仍为 `90/8/60/3`；
  是否执行由甲方授权后运行上述命令。
- `bash -n deploy.sh` 通过。

## 3. 记录修正

- [20261209-deployment-verification.md](20261209-deployment-verification.md) 原写
  “未改生产代码”，已改为如实说明执行期修改了 `understanding.py`、
  `model_builder.py` 与验证脚本，并指向本整改记录。

## 4. 未验证 / 下一步

1. 代码合入后需重新部署并在部署环境复跑 OFF/ON，确认：
   - OFF 严格解析与改动前一致（`Extra data` 仍降级）；
   - ON 仍保留 VERSION 归一、数据类型补齐与 `Extra data` 容错；
2. 预算覆盖未在生产执行；执行前记录现值、执行后复核 `/metrics` 与 T4；
3. OFF 真实模型输出的等价性只能由部署后 OFF 复跑观察，单测不等于线上逐字节一致。
