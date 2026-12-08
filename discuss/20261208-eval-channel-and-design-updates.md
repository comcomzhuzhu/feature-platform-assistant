# 2026-12-08：内部评测通道实施与设计口径修正

> 范围：按用户裁决修正评测通道设计，并实现内部评测端点。
> 未改数据库迁移、未改生产会话语义、未改投递链路。

## 1. 设计修正

用户指出：飞书与 web 只差前端交互与出站，核心召回/生成逻辑完全一致，
没有理由另造一套评测逻辑。复核代码后确认该判断成立，修正如下：

| 原设计 | 修正后 |
| --- | --- |
| 新增 `eval:` 前缀分支，跳过工单绑定闸门与投递 | **不改生产分支**；改为预建会话 + 评测环境不配置飞书凭据 |
| 自建一套消息处理 | **薄适配器**，直接调用 `ConversationService.ask`，走完整生产链路 |
| 评测通道独立语义 | 复用 `feishu_group` 通道，粘性合并/串行/租约/结算与生产一致 |

关键代码依据：

- `channels/feishu/client.py`：未配置 `FEISHU_APP_ID`/`FEISHU_APP_SECRET` 时不创建客户端，
  `build_delivery_service` 返回 None，出站消息保持 PENDING —— 无需新增抑制分支。
- `conversation_service.py:934-941`：按 `channel + external_ref` 命中已有会话时不再走绑定闸门，
  因此预建会话即可免工单。

## 2. 实施内容

| 文件 | 说明 |
| --- | --- |
| `feature_assistant/schemas/eval_channel.py` | 评测请求/响应模型；`eval_session_id` 限安全字符 |
| `feature_assistant/services/eval_session_service.py` | 幂等建会话、提交消息（转调 `ConversationService.ask`）、快照读取 |
| `feature_assistant/routers/internal_eval.py` | `POST /internal/v1/eval/sessions`、`POST /internal/v1/eval/messages`、`GET /internal/v1/eval/sessions/{id}`，内部 token 鉴权 |
| `feature_assistant/dependencies.py` | 装配 `EvalSessionService` |
| `feature_assistant/app.py` | 注册路由 |
| `tests/test_internal_eval_channel.py` | 鉴权、幂等、免工单、粘性合并、404、非法 id |

## 3. 行为约定

- 会话：`channel=feishu_group`、`external_ref=eval:{id}`、`owner=eval_user`。
- 消息：`external_message_id=client_message_id`，重复提交幂等返回。
- 粘性：`GROUP_COLLECT_SECONDS`（默认 30 秒）窗口内合并；COLLECTING 期间
  `merged_question` 为空，封口后生成。
- 出站：评测环境不配置飞书凭据 → 投递服务不构建 → 消息停在 PENDING。
- 评测会话不创建工单行。

## 4. 实测

- `ruff check feature_assistant tests datasets`：通过。
- 服务层内存 SQLite 验证：会话幂等、两条消息合并为 1 个 turn（`message_count=2`）、
  封口后 `merged_question` 含两条内容、run 为 QUEUED、未知会话抛 `EvalSessionNotFound`。
- `pytest tests/test_internal_eval_channel.py`：本机沙箱仍在 Alembic 建
  `ix_conversations_channel` 时报 `no such table: main.conversations`（既有环境限制），
  未取得本地通过结论；CI 具备正常迁移环境，需在 CI 复核。

## 5. 影响面

- 公开 API：无变化；新增内部端点仅 `INTERNAL_SERVICE_TOKEN` 可访问。
- 数据契约：无迁移；复用 conversations/turns/runs/messages。
- 风险：内部端点误用会创建 `eval:` 会话；已限制 id 字符集并保持内部鉴权。

## 6. 金标生成与标注资产（2026-12-08 追加）

| 文件 | 内容 |
| --- | --- |
| `datasets/gold/feature_inventory.csv` / `.md` | 全部特征总表 37 行（23 行有特征 ID）；含「可评测」列 |
| `datasets/gold/gold_qa.candidates.csv` | 80 条复核表：序号/特征名/问题/期望要点/期望结论/来源/状态 |
| `datasets/gold/gold_qa.candidates.jsonl` | 同批用例机器可读版（含 group/history/gold） |
| `datasets/gold/feature_aliases.json` | 总表「别名 + 中文名」生成的别名组初版 |
| `datasets/gold/LABELING.md` | 标注步骤、状态流转、分组题量与注意事项 |
| `datasets/scripts/generate_gold_questions.py` | 生成器（确定性） |
| `datasets/scripts/merge_gold_candidates.py` | 把复核后的 CSV 合并为 `gold_qa.jsonl` |

构成：定义 26、来源 8、状态 6、存在命中 10、存在否定 4、歧义 6、粘性 10、历史 6、越界 4。

约束：
- 仅带 `特征ID` 的行进入金标；UCI 字段字典与无 ID 的同名行只进总表作参考。
- 歧义题由同名跨文件自动识别（pay_amount / user_click_cnt_1d / refund_rate_30d），
  另加 2 条多名称与 1 条省略指代。
- 未标注（`PENDING`）不进入 `gold_qa.jsonl`，不进入评测分母。
- 评测数据保留 1 个月；备用模型 `qwen4-max`；单位不作为字段级检查重点。

### 6.1 问题口吻与权威层多变体（2026-12-08 追加）

用户反馈：真实提问不会报规范特征名，多为中文口语（「社区搜索特征叫什么」
「有没有搜索结果页点击特征」）；权威层当前是占位接口，同一特征可能返回多个变体。

已调整：

- 生成器改为中文口语为主、少量英文名混用；定义题 4 种问法轮换，歧义题去掉括号里的域限定。
- 新增 2 条变体用例（G058/G059），期望 `CLARIFY`，候选为同一特征的多个变体：
  `search_kw_list` / `search_kw_list_1d` / `search_kw_list_itemid`，
  `search_result_click` / `_1d` / `_itemid`。
- 占位目录响应新增 `C09_search_kw_variants`、`C10_search_result_click_variants`；
  合并脚本会从该文件回填变体的 `feature_ids`。
- 生成器按 id 保留人工标注，重复生成不覆盖 `LABELED`/`VERIFIED`。
- 目标行为写入 `docs/EVAL_SYSTEM.md` §5.4：提取中文名称 → 调目录 → 0/1/多条分别
  负答/正答/列出全部候选；目录异常仍 `DEGRADED`。
- **已实现**（同轮）：`intent.py` 新增 `_extract_name_phrase`，允许长度 ≤32、不含标点/连接词
  的中文或口语名称作为目录查询；代词、泛称、多名称仍澄清。
  单条命中 → 固定「存在」；空结果 + 完整覆盖 → 固定否定；多条 → `CLARIFY` 返回全部候选。
  中文否定的 `catalog-coverage` 证据 `source_id` 改为 ASCII 摘要，避免中文 ID 被校验拒绝。
  定向回归：意图/claims/Driver/目录编排/L2 共 289 passed。

### 6.2 一键评测脚本（2026-12-08）

`datasets/scripts/run_eval_suite.py`：

- 读 `gold_qa.jsonl`（仅 LABELED/VERIFIED），每题独立 eval session；
- 先跑历史轮次并等终态，再提交本轮；粘性多消息连续提交，由服务端合并；
- 轮询 turn 终态 → `GET /internal/v1/agent/diagnostics?trace_id=<turn_id>` 拉诊断；
- 计算 Recall@5（RAG 事件 candidates 前 5）、引用合法率、引用正确率、
  结构性无依据率、P50/P95（`turn.created_at → answer.created_at`）；
- `--dry-run` 可离线校验提交计划；阈值参数 `--min-recall` / `--min-citation-correct` /
  `--max-p95`。
- 本机无 Session/AI-Service，仅完成 dry-run：33 条（定义 22、歧义 3、粘性 4、越界 4）；
  实跑需在自托管 runner 或部署环境执行，且 worker 必须运行。
