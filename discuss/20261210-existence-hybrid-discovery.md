# 存在性问题：权威目录 + 相似特征发现（2026-12-10）

## 背景与决策

- 线上飞书测试：`有没有用户点击特征`、`order_cnt_1d 存在吗？` 等存在性问法
  在目录未启用时全部返回 `HANDOFF_UNAVAILABLE`，体验退化。
- 根因：规则把存在性判为 HIGH；策略层「高风险且目录不可用 → 转人工」统一拦截。
- 产品决策（2026-12-10）：采用**混合方案**——
  1. 具体字段名 → 权威目录核验；
  2. 类目/描述型问法 → 相似特征发现（候选定义 + 固定免责声明），不代表存在性结论；
  3. 目录不可用 + 具体字段名 → 固定“无法核验”提示，不再一律转人工。

## 行为

### 具体字段名（ASCII 标识符，如 `order_cnt_1d`）

- 目录可用：沿用原存在性流程——唯一命中固定“存在”模板；完整覆盖未命中固定“不存在”模板；
  多命中固定澄清；目录异常/覆盖不足降级。
- 目录不可用：`DEGRADED`，`error_code=reason_code=CATALOG_UNAVAILABLE`，
  固定文案：“权威特征目录暂不可用，无法核验该特征是否存在；请稍后重试，或联系值班同学确认。”

### 类目/中文泛称（如 `有没有用户点击特征`、`社区搜索点击特征叫什么`）

- 目录不可用：直接走相似特征发现。
- 目录可用：先尝试目录；唯一命中仍返回存在性；多命中澄清；
  完整覆盖未命中转相似特征发现（**不判定不存在**）。
- 相似特征发现：RAG 检索 → 定义类 claims → 固定收尾
  “以上为可能相关的特征，不代表权威目录存在性结论；如需确认请提供完整字段名或转人工。”

### 不变项

- 权限请求、UNSURE 等其他高风险在目录不可用时仍 `HANDOFF_UNAVAILABLE`。
- EXISTENCE claim 的排他校验与固定模板不变；发现路径不携带 EXISTENCE claim。

## 实现

- `policy.py`：`_handoff_reason` 增加 `existence_intent`，存在性不再因目录不可用转人工。
- `driver.py`：
  - `_is_discovery_intent`：EXISTENCE 且 feature_ref 不是 ASCII 标识符；
  - `_as_discovery_intent`：aspects 改为 `DEFINITION`、清空 feature_ref；
  - 目录不可用或完整覆盖未命中时改走 `_gather_knowledge`；
  - `_resolve_existence(result=None)` 返回 `CATALOG_UNAVAILABLE` + `reason_code`。
- `contracts/claims.py`：仅新增 `DISCOVERY_CLOSING`、`CATALOG_UNAVAILABLE_TEXT`
  两个固定展示文案与 DEGRADED 分支；不改校验矩阵、模板校验或 EXISTENCE 规则。
  这是对“不改 claims.py”卡约束的**有意例外**：混合方案需要服务端固定免责声明
  与目录不可用提示，且不涉及任何校验放宽。
  DEGRADED 固定文案只看 `reason_code`，不读 `error_code`，
  避免 HTTP 404 等目录错误被误渲染为“未查询到”（C05 回归保持）。
- 未改 `CONTRACT_VERSION`、`AgentEventType`、claims 校验矩阵。

## 限制

- 中文精确名（如“用户性别存在吗”）在目录可用时仍走目录；
  目录不可用时按泛称走发现，不判定存在性。
- 类目问法依赖 RAG 召回；无证据时返回通用 `DEGRADED`，不输出空候选。
- 发现结果不是存在性结论，固定收尾明示。
- 引用正确性仍为人工判定，脚本未计算 `citation_legal`/`citation_correct`。

## 实测

```text
ruff check feature_assistant ai_service tests datasets
All checks passed!

pytest -q
901 passed, 2 warnings
```

新增/调整测试：存在性不因目录不可用转人工、权限高风险仍转人工、
发现路径带固定声明且无 EXISTENCE claim、目录不可用固定提示；
C05「404 不得当作不存在」保持通过。
