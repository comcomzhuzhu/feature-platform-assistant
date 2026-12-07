# 飞书联调进展与“分享视频”问答待定位

> 日期：2026-12-07
> 状态：飞书联调评测已跑通、初步体验无问题（用户反馈）；单个降级案例待取运行证据，未改代码
> 范围：验收状态、群聊上下文语义、RAG/模型/证据校验分层排查、现有部署与诊断入口
> 关联：[20261207-flat-fullstack-deploy-zip.md](20261207-flat-fullstack-deploy-zip.md)、
> [20261207-evidence-observed-at-utc.md](20261207-evidence-observed-at-utc.md)、
> [20261205-run-observability.md](20261205-run-observability.md)

## 1. 已确认进展与证据边界

用户反馈：当前部署的飞书联调评测已经调通，初步体验没有问题。

本会话没有直接登录真实飞书租户复现，因此将其记录为**用户侧联调验收进展**，不等同于：

- 全部飞书事件、卡片按钮、权限和异常场景均已覆盖；
- 真实知识覆盖率、召回率、回答正确率已达标；
- 群聊跨线程/历史上下文语义已经符合预期；
- Web、SSO、完整工单闭环已验收。

同日已有真实模型 + 外部 RAG 回答后 PostgreSQL `observed_at` 结算异常的修复记录，
见 `20261207-evidence-observed-at-utc.md`。该修复说明真实链路曾走到回答结算阶段，
但不能据此推断本次“分享视频”案例的具体失败原因。

## 2. 待定位案例

用户看到机器人回复：

```text
已综合你的 2 条消息
1. 有没有用户分享特征
2. 分享视频的

当前资料未能核实这个问题。请补充特征名、所属业务域或相关文档链接，我再帮你查证；也可以转人工进一步确认。
```

当前只能确认：这两条消息进入了同一个 COLLECTING 轮次，封口后的
`turn.merged_question` 包含两条内容，最终结果为降级文案。**不能仅凭该文案判断
“消息粘性”、RAG 无召回、模型异常或生产知识库无数据中的任何一个。**

### 2.1 三种“粘性”要分开

| 现象 | 当前代码事实 | 如何核对 |
| --- | --- | --- |
| 同一轮合并了连续碎片 | 工单群内 owner 消息或其他人 @ 消息会不断追加到同一 COLLECTING turn；每条刷新 30 秒静默窗口，`GROUP_COLLECT_SECONDS` 可调 | 查该 turn 的 `turn_messages` 是否同时包含两条 `message_id`，以及 `collect_until`/事件时间 |
| 新轮次仍受上一轮问答影响 | 最近最多 10 个已完成/被取代轮次会作为 `request.history` 传给模型；但 RAG 查询只使用本轮 `request.question` 和识别出的 `feature_ref`，不会自动把历史改写成检索 query | 对比本轮 `merged_question`、模型输入 history、RAG 输入 query |
| 不同飞书线程之间共享上下文 | 当前工单群会话为 `external_ref=chat_id`，不是 `chat_id:thread_root`；同一工单群的不同线程共享会话、FIFO 队列和最近历史，reply 只决定回复位置 | 对照两条消息的 `root_id/parent_id` 与 `conversation_id/turn_id` |

因此，如果用户期待“不同飞书话题各自独立”，当前 `chat_id` 级设计本身就可能表现为
跨线程粘性。是否改为线程级会话会改变唯一索引、队列、历史、工单归属和回复语义，
属于状态机/产品口径变更，不能通过简单调小收集窗口解决。

### 2.2 “没有数据”也有不同含义

- RAG 原始召回为 0：可能是 query 表述、向量/关键词召回、集合或模型问题；
- 原始有命中，但过滤后无证据：可能是 `source_types`、domain/resource、visibility、
  status、版本或可信度过滤；
- 有证据，但模型未生成合法 claim：可能是问题理解、模型输出或 prompt 约束；
- 有 draft，但 claim 校验失败：可能是证据类型、版本、可信度或存在性证据不满足；
- 权威目录未启用时，不能用不完整的 RAG 覆盖推断“特征不存在”。

`coverage.complete=false` 时，无命中只能表示“当前资料未能核实”，不能推出平台没有该特征。

## 3. 推荐取证顺序

### 3.1 先定位 turn/run

在 Linux 部署目录读取环境变量后，用只读 SQL 查最近相关轮次（不输出完整连接串或密钥）：

```bash
cd /root/feature-assistant-deploy-20261207
export ENV_FILE=.env.production
export APP_ENV_FILE="$ENV_FILE"

docker compose --env-file "$ENV_FILE" -f docker-compose.yml exec -T db \
  psql -U feature_assistant -d feature_assistant -c "
SELECT t.id AS turn_id, t.conversation_id, t.status,
       t.message_count, t.merged_question,
       r.id AS run_id, r.attempt_no, r.status AS run_status,
       r.outcome_type, r.last_error,
       r.diagnostics->>'error_code' AS error_code
FROM turns t
LEFT JOIN runs r ON r.turn_id = t.id
WHERE t.merged_question LIKE '%分享视频%'
ORDER BY t.created_at DESC, r.attempt_no DESC
LIMIT 10;"
```

若 PostgreSQL 用户/库名被改过，以 `.env.production` 的 `POSTGRES_USER` /
`POSTGRES_DB` 为准。再查本轮消息与线程信息：

```sql
SELECT tm.position, m.id AS message_id, m.external_message_id,
       m.sender_ref, m.sender_union_id, m.event_time, m.content
FROM turn_messages tm
JOIN messages m ON m.id = tm.message_id
WHERE tm.turn_id = '<turn_id>'
ORDER BY tm.position;
```

飞书 `root_id/parent_id` 当前未单独落库；如需确认是否跨线程，应同时对照飞书事件
原始日志/回调记录，不能从 `turn_messages` 推断线程根。

### 3.2 查内部诊断，而不是只看用户可见 TurnDetail

非 CLARIFY 轮次的用户侧 TurnDetail 会清空 diagnostics。使用内部接口：

```bash
TOKEN=$(sed -n 's/^INTERNAL_SERVICE_TOKEN=//p' "$ENV_FILE" | tail -n1)
RUN_ID=<上一步的 run_id>

curl -fsS \
  "http://127.0.0.1:8000/internal/v1/agent/diagnostics?run_id=$RUN_ID" \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -m json.tool
```

重点读取：

- `runs[].diagnostics.error_code` / `last_error`；
- `RAG_RETRIEVAL_FINISHED`：`upstream_count`、`returned_count`、`filtered_count`、
  `source_type_filtered`、`domain_filtered`、`resource_filtered`、
  `visibility_filtered`、`rejected_count`、`coverage`、`top_scores`；
- `MODEL_CALL_FINISHED`：`status`、`error_code`、耗时、模型与 usage；
- `VALIDATION_FINISHED`：`check_name`、`result`、`error_code`、`claim_id`；
- `claims[].evidence`：最终保留的证据来源、版本、trust 与 visibility。

Linux 容器日志按同一 `run_id` 过滤：

```bash
docker compose --env-file "$ENV_FILE" -f docker-compose.yml logs --tail=5000 app ai-service \
  | grep "$RUN_ID"
```

Windows RAG 控制台用 `retrieve_start/retrieve_done` 中的 `run=` 对齐；
Linux AI-Service 对应 `rag_http_ok`、`rag_call`。

### 3.3 分别回放三种 query

对同一个外部 RAG，保持 token、集合与 scope 不变，分别请求：

1. `有没有用户分享特征`
2. `分享视频的`
3. 两条换行合并后的完整 `merged_question`

建议 `top_k=20`，记录 hits、feature resolution、前三个 key/title、score、
source_type、status、trust。这样可以区分：

- 单句能召回、合并后被噪声稀释：query 构造/融合问题；
- 三种都无命中，但已知特征对照 query 正常：术语、语料或向量检索问题；
- RAG 有命中而 Driver 最终无证据：scope、状态、版本或可信度过滤问题。

再用已知存在的 `user_content_click_list` 做对照检索，确认集合、BGE-M3 与 Milvus
链路正常。对照命中只能证明服务可用，不能证明“分享视频”资料存在。

## 4. 按错误码归因（均需以本次 run 的实际值为准）

| 观测 | 优先排查 | 不能直接得出的结论 |
| --- | --- | --- |
| `NO_EVIDENCE` 且 `upstream_count=0` | query、集合、BGE、Milvus、真实语料 | “平台没有该特征” |
| `upstream_count>0`、`returned_count=0` | source/domain/resource/visibility/status/version/trust 过滤 | “RAG 没有数据” |
| `RAG_TIMEOUT` / `RAG_CONNECTION_ERROR` / `RAG_HTTP_*` | Linux→Windows 网络、token、防火墙、RAG 进程与上游 | “模型不会回答” |
| `NO_STRUCTURED_DRAFT` | provider 是否为 `openai_compatible`、模型调用是否成功 | “知识库无命中” |
| `MODEL_INVALID_OUTPUT` / `MODEL_*` | 模型 JSON 契约、超时、限流、网关与 key | “消息粘错了” |
| `RAG_CHUNK_UNVERIFIED` | 语料登记的 trust；未确认材料不能作为确定事实 | “检索结果不相关” |
| `EXISTENCE_REQUIRES_CATALOG_RECORD` | 存在性 claim 需要权威目录证据；当前 RAG 不能证明存在/不存在 | “模型应根据文档直接判断有无” |
| `EVIDENCE_VERSION_MISSING` / `EVIDENCE_KIND_INCOMPATIBLE` | 来源版本、证据类型与 claim 类型 | “Milvus 没有记录” |
| `feature_resolution=AMBIGUOUS/CONFLICT` | 多候选或状态冲突；正常应走 CLARIFY，而不是直接生成 | “系统应该自动选一个” |

若 `AGENT_QUERY_FEATURE_ENABLED=false`（此前提供的配置如此，Linux 以实际值为准），
权威目录未启用，“有没有用户分享特征”不能获得完整 coverage 支撑的肯定/否定结论。
应将“存在性查询”和“某已知特征的口径查询”拆成不同评测用例。

## 5. 后续处理建议（尚未实施）

1. 先收集至少 10–20 个真实失败样本的 `merged_question`、RAG 摘要、错误码与最终结果，
   再判断主要问题集中在窗口、query、语料、过滤、模型还是校验。
2. 将群聊窗口策略、线程隔离策略、历史轮数分别建评测用例；不要只凭单个案例调参。
3. 为“分享视频/视频分享/用户分享”等真实业务说法补充同义词或权威目录数据前，
   先确认生产资料是否确实包含对应特征，避免为不存在的问题伪造别名。
4. 若确认需要“不同线程独立”，另开状态机变更设计：会话唯一键、部分唯一索引、
   历史范围、排队顺序、工单绑定与 Web/飞书兼容都需一起评估。
5. 若确认是合并 query 稀释召回，再评估检索 query 构造（例如保留独立消息/关键短语、
   多路召回），但不得把最近历史未经选择地全部拼进检索请求。

## 6. 本次变更边界

- 仅更新文档，未修改服务代码、配置、数据库 schema、迁移或公开接口；
- 不包含真实飞书 `chat_id`、用户 union/open id、token、API key；
- 未直接查询本次生产 PostgreSQL/Milvus，因此案例根因仍为**待确认**；
- 部署包中的 `DEPLOY.md` 同步补充“保留已有 `.env.production`”的更新命令。
