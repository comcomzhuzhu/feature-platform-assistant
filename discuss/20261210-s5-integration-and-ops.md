# S5：跨服务联调、飞书入口与运维就绪

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §9/§10；
> 任务卡：[20261210-task-card-s5-integration-and-ops.md](20261210-task-card-s5-integration-and-ops.md)。
> 结论：**T4 已完成；T1/T2 因缺少 Session/准生产与飞书测试群访问权限停手；
> T3 仅完成静态配置核对与本地 metrics 端点冒烟，未接真实 Prometheus，告警阈值待甲方给定。**
> 未修改 ai-service 代码、协议、生产配置；未放量。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `d1c16d415f15bf012f8d295c3dddff77a85ceb25` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `529 passed, 2 warnings in 30.36s` |

## 2. 环境与访问结论

只读核对（未输出任何密钥/真实 ID）：

| 项 | 结论 |
| --- | --- |
| `.env.production` | 存在；`APP_ENV=production`；`DATABASE_URL` / `INTERNAL_SERVICE_TOKEN` / `AI_SERVICE_URL` / `SESSION_SERVICE_URL` / `MODEL_*` / `RAG_*` 键均存在（102 个键） |
| `AGENT_ALLOWED_SOURCE_TYPES` | **存在但不含 `SOP`** → 生产若按此 env 启动，SOP 计划会 `DECLINE(PERMISSION_DENIED)`；**需甲方授权修改生产 env，本卡未改** |
| Session / 准生产服务 | 本机无 Session 服务与可访问的准生产入口；未连接任何生产地址 |
| 飞书 | 无真实测试群/应用凭据；未发起任何飞书调用 |
| Docker / Prometheus / promtool | 本机 `docker`、`promtool` 均不可用；无法启动真实 Prometheus 或执行 `promtool check` |
| `deploy/.env.full.example` | 不含 `AGENT_ALLOWED_SOURCE_TYPES`；部署以 `.env.example` / `.env.production.example` 为准（已含 `SOP`） |

**T1/T2 停手**：缺少 Session/准生产与飞书测试群访问权限；按卡内守则，不用本机或测试结果冒充真实结论。

## 3. T1 Session↔AI-Service 联调：BLOCKED

未执行真实 attempt。原因：无 Session/准生产服务与数据库访问权限；未连接生产。

静态核对（仅代码阅读，不构成联调结论）：

- ai-service 端点与鉴权：`/v1/agent/execute`、`/healthz`、`/metrics`；
- Session 侧 `agent_client` 调用 `/v1/agent/execute`，事件端点 `/internal/v1/agent/events`；
- 事件为 NDJSON + durable ack；租约端点为 `/internal/v1/agent/runs/{run_id}/lease`；
- 结算响应字段与 Session 契约的一致性**未实测**。

待授权后必须核对：六段事件、ack 失败终止、租约失效 `CANCELLED` 不调模型/工具、dispatch marker、失败重试、结算字段一致性。发现不一致只记录，不改协议。

## 4. T2 飞书入口验证：BLOCKED

未执行。原因：无真实飞书测试群、应用凭据与可操作入口；未向任何真实群发消息。

待授权后必须核对：建群绑定 → @机器人提问 → 回答卡片 → 反馈按钮 → 空闲「是否解决」卡 → 点击关单；未绑定群只登记 PENDING、不建会话不回复；群解散/机器人被移出后关单。报告不得包含真实群/用户 ID。

## 5. T3 Prometheus 与告警线：PARTIAL

已完成（只读/本地）：

1. `deploy/prometheus/prometheus.yml` 静态解析通过（PyYAML）：
   - jobs：`feature-assistant`、`ai-service`；
   - 两者均使用 `authorization.credentials_file: /etc/prometheus/credentials/internal_service_token`，token 不写入 YAML；
   - 目标：`app:8000`、`ai-service:8100`。
2. 本地 ai-service `/metrics` 冒烟（fake 模型配置、无生产凭据）：
   - 无 token → 401；
   - Bearer token → `200 OK`，`content-type: text/plain; version=0.0.4; charset=utf-8`；
   - 因未执行 attempt，进程内无样本，导出为空（符合“重启清零/无样本”语义）。

未完成：

- 未启动真实 Prometheus（本机无 docker/promtool），**抓取成功与指标可查询未验证**；
- 未新增告警规则文件：卡内 §6-3 选择“阈值由甲方给定”，当前未提供阈值，**不编造数字**；
- `agent_stage_seconds` 是 histogram bucket，桶上界 ≠ 精确 P95；后续规则必须写明所用桶
  （如 `le="3"`）与误差方向（真实 P95 ≤ 桶上界，桶上界会高估）；
- 事件失败率、DEGRADED 率、追问率、澄清率、成本、存在性违规的 PromQL 口径待与甲方确认。

## 6. T4 打包 zip：DONE

实际执行：

```powershell
.\.venv\Scripts\python.exe deploy\build_deploy_zip.py
```

结果：

| 项 | 值 |
| --- | --- |
| 产物 | `dist/feature-assistant-deploy-20261209.zip` |
| 大小 | 612,343 bytes |
| 文件数（打包输出） | 266 |
| SHA256 | `e147e1ae9c66efaf77d8e42b60014ea0d381a79f8693a57d9f565d4c1525f4f1` |
| sidecar | `dist/feature-assistant-deploy-20261209.zip.sha256`，与实测 SHA256 匹配 |

核对结果：

- 包含新模块：`ai_service/{contracts,understanding,policy,execution,tools,verification,render,runtime,observability}/` 关键文件均存在；
- 不含真实 env：`.env` / `.env.production` 均不在包内；`.env.production.example` 在包内；
- 未发现 credential/secret/token 类文件名（排除 `.example`）；
- 包内 `datasets/` 未包含 `mock_catalog/` 与 `scripts/import_sop.py`；与当前
  `docs/PACKAGING.md` / `build_deploy_zip.py` 清单一致，但属于联调/导入资产未打包的已知差异；
- `deploy/.env.full.example` 未进入包内；其不含 `AGENT_ALLOWED_SOURCE_TYPES` 的差异已记录。

## 7. S6 遗留项（记录，不修复）

1. `ai_service/tools/rag.py` 的 `sop_mode` 分支已是死代码（SOP 走 `LocalSopSource`），
   `tools/**` 在本卡黑名单，未清理。
2. `Evidence` 契约无 `title` 字段，SOP 标题仍从 `snippet` 解析；完全结构化需另开卡评估契约扩展。
3. 结构化字段与 `snippet` 不一致只有诊断 `sop_inconsistent`，无指标/告警/拦截；
   未纳入 T3 告警线。

## 8. 未验证项 / 需要甲方授权

1. **生产 env 修改**：`AGENT_ALLOWED_SOURCE_TYPES` 补 `SOP`（需记录现值、逐项授权）；
   否则生产 SOP 计划会 `DECLINE(PERMISSION_DENIED)`。
2. Session/准生产联调访问权限与测试数据窗口（T1）。
3. 飞书测试群、应用凭据与操作授权（T2）。
4. Prometheus 运行环境、`promtool`、告警阈值与 PromQL 口径（T3）。
5. 是否将 `datasets/mock_catalog` / `datasets/scripts/import_sop.py` 纳入部署包（当前一致地未纳入）。
6. 真实模型/目录/SOP KB 仍为 mock/占位；JSON mode 未启用，供应商/模型版本未实测。
7. 门控默认全放行，未接线；联调时不得把“未拦截”误判为故障。
