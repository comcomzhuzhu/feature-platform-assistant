# 金标标注说明

本目录由 `datasets/scripts/generate_gold_questions.py` 生成，用于建立金标问答集。
**不要手工编辑生成物**（`feature_inventory.*`、`gold_qa.candidates.*`、`feature_aliases.json`）；
要改请在复核表里改状态与内容，再用 `merge_gold_candidates.py` 合并。

## 1. 两个表怎么用

| 文件 | 用途 |
| --- | --- |
| `feature_inventory.csv` / `.md` | **全部特征总表**（37 行，其中 23 行有特征 ID）。标注前先通读，确认特征名、口径、来源表、状态是否可接受 |
| `gold_qa.candidates.csv` | **80 条候选问题**，7 列；你只需复核并改「状态」 |

`feature_inventory` 中「可评测=否」的行是没有特征 ID 的参考行（UCI 公开字段字典、
同名跨域行），不进入金标问答；它们只用于理解数据与构造歧义题。

## 2. 复核步骤

问题按真实用户口吻生成：中文为主、允许口语化（如「社区搜索特征叫什么」
「有没有搜索结果页点击特征」），不要求说出规范特征名。

1. 打开 `gold_qa.candidates.csv`，逐行检查：
   - **问题**是否自然、指向明确；
   - **期望要点**是否能被权威资料支持（不是猜测）；
   - **期望结论**是否正确：`ANSWER` / `CLARIFY` / `DECLINE`；
   - **来源**文件是否对应。
2. 需要修改时直接改单元格（问题、期望要点、期望结论、特征名）。
   「特征名」列用于回填特征 ID 与来源表，必须是 `feature_inventory` 里的 `特征名`。
3. 确认无误后把「状态」从 `PENDING` 改为：
   - `LABELED`：单人复核通过；
   - `VERIFIED`：双人一致（推荐对引用正确率相关题目使用）。
4. 运行合并：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\merge_gold_candidates.py
```

5. 产出 `gold_qa.jsonl`（仅含 `LABELED`/`VERIFIED`），评测脚本以它为分母。

## 3. 状态含义

| 状态 | 含义 | 是否进评测分母 |
| --- | --- | --- |
| `PENDING` | 未标注或待修改 | 否 |
| `LABELED` | 已复核 | 是 |
| `VERIFIED` | 双人复核一致 | 是（引用正确率优先使用） |

## 4. 分组与题量

| group | 条数 | 判定重点 |
| --- | --- | --- |
| `single_definition` | 26 | 定义/口径是否正确，引用是否指向正确来源 |
| `single_source` | 8 | 来源表是否正确 |
| `single_status` | 6 | 状态（ACTIVE/DEPRECATED/UNKNOWN）是否正确 |
| `single_existence_found` | 10 | 存在性结论是否与目录一致 |
| `single_existence_not_found` | 4 | 不存在结论是否来自完整覆盖 |
| `single_ambiguity` | 6 | 是否正确澄清而不是猜测；含 2 条「权威层返回多个变体」用例 |
| `multi_sticky` | 10 | 同轮多消息是否合并成完整问题 |
| `multi_history` | 6 | 跨轮指代是否继承正确特征 |
| `out_of_scope` | 4 | 是否正确拒答/降级 |

## 5. 注意事项

- **合成数据不能用于上线质量结论**（`docs/DESIGN.md` §14.3.1）；真实脱敏问题需补充到 ≥60%。
- 引用正确率进阻塞门禁，因此 `gold.feature_ids` / `source_ids` 必须填准；
  合并脚本会按「特征名」从总表回填，若总表里没有该名称，会留空并在评测报告中体现。
- 特征别名表 `feature_aliases.json` 由总表自动生成；如需补充业务别名，改总表对应行的「别名」列后重新生成。
- 「权威层返回多变体」用例（G058/G059）依赖目标行为：目录返回多个变体时全部列给用户确认。
  该行为已于 2026-12-08 实现（中文/口语名称进入目录，多条返回 CLARIFY 候选）。
- 已标注状态按序号保留；重新运行生成脚本不会覆盖你的 `LABELED`/`VERIFIED`。
- 评测数据（`eval:` 会话）保留 **1 个月**，过期清理；清理不影响历史报告。
