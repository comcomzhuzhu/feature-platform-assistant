# 移除身份/模型兜底、闭环存在性问答与审查整改 - 需求规格

## Overview

- **Summary**: 按用户 2026-12-07 决策，移除 `dev_header`/`disabled` 与 placeholder 生成/旧 AnswerService；明确归档后提示；允许受控内部日志记录运维 ID；实现必须经权威目录完整覆盖校验的固定存在性回答；逐项修复 E1–E5。
- **Purpose**: 消除身份伪造和“健康但永不生成答案”的兜底，避免维护者接错旧链路，并让“有没有特征”不再由 RAG 或模型猜测。
- **Target Users**: 内部员工、飞书用户、部署/运维人员、后续开发者。

## Goals

1. Web 身份只接受有效 JWT；不再有 `X-User-Id` 或固定 dev-user 生产/运行分支。
2. 主生成链路只使用真实 OpenAI 兼容模型；删除 Null/Placeholder 生成和旧 AnswerService 体系。
3. CLOSED 保持终态，所有用户可见提示明确“新建工单群或联系值班”。
4. 受控内部服务日志允许记录 `chat_id/open_id/union_id` 用于排障；公开文档、review、导出和错误响应仍不得包含真实值，token/问题正文/密钥不记录。
5. 存在性问题只能由权威目录响应支撑；完整覆盖的肯定/否定和唯一结果使用固定模板。
6. 发布包、JWT 验收、指标口径、部署配置说明、CI Python 版本五项审查问题全部闭环。

## Non-Goals

- 不实现真实特征平台本身；只对接/校正现有 `/api/v1/catalog/features/resolve` HTTP 契约。
- 不改变 CLOSED 状态机、不自动重开旧工单、不实现“关单后同群新建会话”。
- 不实现 SSO 登录页、角色、资源 ACL 或用户级 delegation JWT。
- 不把 RAG 无命中解释为特征不存在，不让模型自由生成 EXISTENCE。
- 不新增数据库表/列；若证据契约需要新增来源类型，仅使用现有 JSON/字符串字段并验证双端 schema，不修改历史迁移。
- 不批量改写 `discuss/` 历史记录；不删除历史评审材料。

## Background & Context

- `review/20261207-code-docs-consistency-review.md` D1–D5、E1–E5。
- 用户选择：只保留 JWT；CLOSED 保持现状并明确新建群/联系值班；允许受控内部日志；存在性走权威目录 + 完整 coverage + 固定模板；删除旧 AnswerService；E1–E5 全部修复。
- 当前 `feature_requirement` 仍只是通用事实回答，本规格不扩展为需求草稿生成器。

## Functional Requirements

- **FR-1**: `AUTH_MODE`、`DEV_USER_ID`、`resolve_current_user`、`X-User-Id` 身份分支及对应配置/文档/脚本从运行代码和模板移除。`JWT_SECRET` 为空时应用不得启动；非生产可用 `JWT_ISSUE_ENABLED=true` 签发测试 token，production 仍禁止开启。
- **FR-2**: `MODEL_PROVIDER` 与 `MODEL_API_KEY` 的 provider 选择兜底移除；AI-Service 始终构建 OpenAI 兼容结构化模型，`MODEL_API_KEY`、`MODEL_BASE_URL`、`MODEL_NAME` 为必需配置。删除 `NullDraftBuilder`、旧 `AnswerService`、旧 model_client/retrieval 及仅服务这些实现的测试/配置。测试使用显式 fake model 或 fake agent。
- **FR-3**: CLOSED 的 API 异常、飞书落库提示和文档统一为“会话已归档/关闭，请新建工单群或联系值班”，不得再提示“在新线程重新提问”。
- **FR-4**: 现行 DESIGN 日志规范改为允许受控内部服务日志记录 `chat_id/open_id/union_id`，限定运维排障用途；禁止 token、API key、完整问题正文进入日志的规则保留。
- **FR-5**: 意图识别需标记存在性问题。存在性路径必须先调用 `query_feature`，无明确名称时要求补充名称；目录未启用、调用失败、超时、HTTP 异常或 `coverage.complete=false`/存在 missing partitions 时返回 DEGRADED，不调用 RAG/模型补猜。
- **FR-6**: 目录返回唯一记录时输出固定肯定模板和目录证据；返回空且 coverage 完整时输出固定否定模板及可审计 coverage 证据；返回多个候选时进入 CLARIFY/候选选择，不任意选择。所有存在性回答使用 `EXISTENCE` claim 并由共享 claims 校验。
- **FR-7**: E1：部署 zip 包含 Prometheus compose/配置及所需评测/CI 小文本资产；包内不包含真实 env。E2：`verify.sh` 支持 `VERIFY_BEARER_TOKEN`，JWT 模式不再发送 X-User-Id。E3：指标文档与标签实现一致，明确技术成功结算与回答质量。E4：部署手册区分 restart 与 recreate。E5：CI 覆盖 Python 3.12 与 3.13，或统一为生产版本并说明。
- **FR-8**: 同次变更更新 `docs/AI_SERVICE.md`、`FEATURES.md`、`DESIGN.md`、`HANDOFF.md`、README、部署文档、CODE_GUIDE，新增 `discuss/20261207-*.md`，并更新 review 报告处理状态。

## Non-Functional Requirements

- **NFR-1**: 不降低现有租户/来源 scope、证据版本、可见性、trust 和内部 token 校验。
- **NFR-2**: 删除前核对引用；测试辅助代码可重构，但不得通过跳过测试或删除有效断言来“变绿”。
- **NFR-3**: 类型注解、中文 docstring、Ruff 与现有异步/事务边界保持一致。
- **NFR-4**: 新增错误码和日志字段必须有界，不把完整问题、token 或密钥写入日志/诊断。
- **NFR-5**: 无法连接真实目录后端时，只声明 HTTP 契约和测试夹具通过，不宣称真实“有没有”线上验收。

## Constraints

- 项目根目录 `.venv`；PostgreSQL 为运行时数据库，pytest 使用临时 SQLite。
- 本机沙箱可能出现 Alembic SQLite DDL 限制；需如实记录全量/定向测试结果。
- 不修改已发布历史 revision；若发现必须迁移，停止并重新评审。
- 真实目录接口字段尚未由本会话验证；`CATALOG_RESOLVE_PATH` 与现有响应模型是实现契约，不是已确认的平台生产 API。
- 不提交 Git、不连接真实生产数据、不执行真实部署。

## Assumptions

- `MODEL_PROVIDER=openai_compatible` 成为唯一生成方式，因此不再需要 provider 枚举。
- 保留 `JWT_ALGORITHM`、`JWT_EXPIRE_SECONDS`、`JWT_SECRET`、`JWT_ISSUE_ENABLED`。
- 目录 coverage 证据需要可审计的 `snapshot_version`；若响应未提供，则不能生成确定存在性结论，按覆盖/版本不足降级。
- “多个候选”复用现有澄清卡机制；若候选缺少现有 feature_key/resource_id，则只展示固定名称列表或要求补充名称，不伪造选择 token。

## Acceptance Criteria

### AC-1: JWT 是唯一 Web 身份入口
- **Type**: `rule`
- **Given**: 未带 token、无效 token、有效 JWT 的请求，以及仅带 X-User-Id 的请求。
- **When**: 访问受保护 Web API。
- **Then**: 前两者与 X-User-Id-only 均为 401，有效 JWT 成功；空 JWT_SECRET 启动被拒绝；代码/模板无 dev_header/disabled/dev_user_id。
- **Pass Condition**: 定向认证/所有权/聊天测试通过，全仓运行代码与配置搜索无残留。
- **Evidence**: pytest 输出、Grep 结果、启动校验测试。

### AC-2: 无 placeholder 生成与旧 AnswerService
- **Type**: `rule`
- **Given**: 应用装配、AI-Service 构建与测试 fake。
- **When**: 检查模型构建和 worker 调用链。
- **Then**: AI-Service 始终需要并构建真实 HTTP 模型；旧 AnswerService/model_client/retrieval/NullDraftBuilder 不存在生产引用；worker 仍只通过 AgentServiceClient。
- **Pass Condition**: Ruff、相关 Agent/worker/claims 测试通过，配置模板无 `MODEL_PROVIDER`。
- **Evidence**: Grep、删除清单、测试结果。

### AC-3: 归档提示与日志口径符合决策
- **Type**: `rule`
- **Given**: CLOSED 会话新消息和现行文档。
- **When**: 生成 API/飞书提示并检查日志规范。
- **Then**: 提示只引导新建工单群或联系值班；DESIGN 明确内部日志允许的运维 ID 范围及禁止项。
- **Pass Condition**: 生命周期测试与文档检查通过，无“新线程重新提问”的现行操作指引。
- **Evidence**: 测试断言、文档 diff/Grep。

### AC-4: 存在性结论必须来自完整权威目录
- **Type**: `rule`
- **Given**: 目录唯一命中、空结果且 complete、多候选、coverage 不完整、超时/5xx/未启用，以及 RAG 有相关证据的对照场景。
- **When**: 询问“有没有某特征”。
- **Then**: 唯一命中/完整空结果分别输出固定存在/不存在模板；多候选澄清；其余全部 DEGRADED/要求补充，不调用模型或 RAG 生成存在性结论；无 EXISTENCE 证据时共享校验拒绝。
- **Pass Condition**: 新增 Driver/catalog/claims 回归测试覆盖全部分支并通过。
- **Evidence**: 测试用例与输出 outcome/error_code/claims。

### AC-5: E1–E5 逐项闭环
- **Type**: `rule`
- **Given**: 打包脚本、verify.sh、指标文档、部署手册和 CI workflow。
- **When**: 构建 zip、静态检查脚本、核对文档和 workflow。
- **Then**: zip 含 Prometheus/评测/CI 清单且无真实 env；verify 支持 Bearer；指标标签文档与代码一致；restart/recreate 说明正确；CI Python 覆盖 3.12/3.13。
- **Pass Condition**: 包内容断言、shell/YAML 静态检查、文档链接检查通过。
- **Evidence**: 新 zip SHA256/条目检查、脚本测试或 `bash -n`、workflow diff。

### AC-6: 文档与交付质量
- **Type**: `rubric`
- **Dimension**: 代码—文档一致性与删除/迁移可逆性说明。
- **Scale**: 1–5
- **Anchors**: 1 = 大量过时描述或误删有效测试；3 = 主要功能已更新但有少量歧义；5 = 功能/配置/限制/测试状态准确，删除清单与真实目录依赖清晰，历史记录未改写。
- **Pass Threshold**: >= 4
- **Evidence**: docs/review/discuss 更新、链接检查、独立审查报告。

## Open Questions

- 无阻塞性产品问题。真实权威目录服务的实际 URL、字段和 coverage 语义仍需部署后联调；若与现有契约不一致，需另开适配变更。
