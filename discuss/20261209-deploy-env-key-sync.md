# 部署脚本补齐新配置项（2026-12-09）

## 范围

- `deploy.sh`（打包进部署 zip 的一键脚本，使用现有 `.env.production`）
- `deploy/start.sh`（`.env.full` 全链路脚本）
- `docs/CODE_GUIDE.md` 登记

## 问题

部署包只包含 `.env.production.example`，不会覆盖现网 `.env.production`；
新代码新增的 key 在旧配置里不存在时，应用会使用代码默认值，但
`verify_deployment.py` / 运维检查会因 key 缺失直接报错。典型：
`AGENT_UNDERSTAND_ROUTING_ENABLED`。

## 行为

两个脚本在读取配置前执行 `sync_env_defaults`：

- **只追加缺失 key，不覆盖已有值**；
- 追加时带注释 `# <KEY>（脚本自动补齐，可手工修改）`；
- 补齐项及默认值：
  - `AGENT_UNDERSTAND_SHADOW_ENABLED=false`
  - `AGENT_UNDERSTAND_ROUTING_ENABLED=false`
  - `AGENT_UNDERSTAND_TIMEOUT_SECONDS=3`
  - `AGENT_UNDERSTAND_MAX_TOKENS=512`
  - `AGENT_RUN_BUDGET_SECONDS=24`
  - `RAG_RETRIEVAL_TIMEOUT_SECONDS=5`
  - `AI_MODEL_TIMEOUT_SECONDS=12`
  - `AGENT_QUERY_FEATURE_ENABLED=false`
  - `CATALOG_BASE_URL=`
- 对已存在的预算三项，如果与卡 F 推荐值不同，只打印提示，不自动改：
  `AGENT_RUN_BUDGET_SECONDS` / `RAG_RETRIEVAL_TIMEOUT_SECONDS` /
  `AI_MODEL_TIMEOUT_SECONDS`。
- `ENV_FILE` 探测规则不变：`.env.production` → `.env.product` →
  `.env.product.txt`；`deploy/start.sh` 使用 `.env.full`。

## 安全与边界

- 不打印 key 的值；只打印 key 名与默认值；
- 不修改、不提交真实的 `.env.production` / `.env.product.txt`；
- 不改变部署流程、端口、镜像和迁移；
- 预算已有值不覆盖，避免未经授权改变生产行为。

## 验证

- `bash -n deploy.sh` 通过；
- `bash -n deploy/start.sh` 通过；
- 未在部署环境执行（需要部署新包/脚本）。

## 部署后动作

1. 用新包覆盖 `deploy.sh`（`unzip -o` 会覆盖脚本，但不会覆盖 `.env.production`）。
2. 跑 `bash deploy.sh`（或仅改配置时 `bash deploy.sh --skip-build`）。
   脚本会在现有 env 文件末尾补齐缺失项，并重启 app/ai-service。
3. 用 `python3 datasets/scripts/verify_deployment.py preflight` 确认
   `switch_env` 已存在且为 `false`。
4. 预算如仍是旧值（90/8/60），脚本只提示；是否改为 24/5/12 由甲方另行授权。
