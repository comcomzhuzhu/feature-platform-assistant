"""飞书交互卡片构造。

卡片 JSON 采用飞书开放平台的 interactive 消息结构；按钮回传统一放在
``value`` 中，回调由 events.process_feishu_event 解析：

    {"action": "resolve_confirm|need_help|handoff|csat_submit|close_confirm|snooze",
     "conversation_id": "conv_...", "score": 1..5}

字段命名以飞书开放平台为准；上线前需在测试企业联调核验。
"""

from typing import Any

CSAT_LABELS = {
    1: "很不满意",
    2: "不满意",
    3: "一般",
    4: "满意",
    5: "非常满意",
}


def _button(
    label: str,
    action: str,
    conversation_id: str,
    *,
    kind: str = "default",
    extra: dict[str, Any] | None = None,
) -> dict:
    value = {"action": action, "conversation_id": conversation_id}
    if extra:
        value.update(extra)
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": label},
        "type": kind,
        "value": value,
    }


def _card(title: str, body: str, actions: list[dict], *, template: str = "blue") -> dict[str, Any]:
    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": body}}
    ]
    if actions:
        elements.append({"tag": "action", "actions": actions})
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": template,
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": elements,
    }


def status_card(title: str, body: str, *, template: str = "blue") -> dict[str, Any]:
    """已处理状态卡：原地替换带按钮的卡片，避免用户重复点击。"""
    return _card(title, body, [], template=template)


def csat_submitted_card(*, score: int | None) -> dict[str, Any]:
    """满意度已提交：原地替换评价卡片并去掉按钮。

    ``score`` 为空表示本次提交未生效（过期/未开启），只展示状态。
    """
    if score is None:
        return status_card(
            "评价未生效",
            "本次评价可能已过期或未开启，请忽略。",
            template="grey",
        )
    label = CSAT_LABELS.get(score)
    body = f"**已收到评价：{score} 分**"
    if label:
        body += f"（{label}）"
    return status_card("感谢评价", body, template="green")


def card_action_response(card: dict[str, Any] | None) -> dict[str, Any]:
    """卡片回调响应体：``card`` 非空时原地替换卡片并提示已记录。"""
    if card is None:
        return {}
    return {
        "toast": {"type": "success", "content": "已记录"},
        "card": {"type": "raw", "data": card},
    }


def resolution_check_card(conversation_id: str) -> dict[str, Any]:
    """T1 提醒：只询问是否解决，不改变会话状态。"""
    return _card(
        "问题解决了吗？",
        "如果这个回答解决了你的问题，请点击「已解决」；还需要帮助可以继续在群里追问。",
        [
            _button("已解决", "resolve_confirm", conversation_id, kind="primary"),
            _button("还没解决", "need_help", conversation_id),
        ],
    )


def close_confirm_card(conversation_id: str, *, grace_minutes: int) -> dict[str, Any]:
    """T2 关闭确认：给发起人最后一次确认机会。"""
    return _card(
        "会话即将关闭",
        f"如果没有新的问题，会话将在约 {grace_minutes} 分钟后自动关闭。",
        [
            _button("关闭并评价", "close_confirm", conversation_id, kind="primary"),
            _button("继续等待", "snooze", conversation_id),
        ],
        template="orange",
    )


def csat_card(conversation_id: str) -> dict[str, Any]:
    """满意度调查：1-5 分，按钮直接回传分数。"""
    actions = []
    for score, label in CSAT_LABELS.items():
        actions.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": f"{score} {label}"},
                "type": "primary" if score >= 4 else "default",
                "value": {
                    "action": "csat_submit",
                    "conversation_id": conversation_id,
                    "score": score,
                },
            }
        )
    return _card(
        "请评价这次服务",
        "1-5 分，点击即可提交；也可以直接在群里补充意见。",
        actions,
        template="green",
    )


def _split_text(text: str, limit: int = 2000) -> list[str]:
    """按空行分段，超长再硬切，避免单个卡片元素过大。"""
    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(current) + len(paragraph) + 2 <= limit:
            current = f"{current}\n\n{paragraph}" if current else paragraph
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(paragraph) > limit:
            chunks.append(paragraph[:limit])
            paragraph = paragraph[limit:]
        current = paragraph
    if current:
        chunks.append(current)
    return chunks or [text[:limit]]


def answer_card(
    *,
    answer: str,
    summary: str,
    citations: str,
    message_id: str,
    conversation_id: str,
) -> dict[str, Any]:
    """AI 回答卡片：折叠的输入摘要 + 分段正文 + 引用 + 反馈按钮。"""
    elements: list[dict[str, Any]] = []
    if summary:
        lines = summary.splitlines()
        title = lines[0].rstrip("：") if lines else "本轮输入"
        detail = "\n".join(lines[1:])
        if detail:
            elements.append(
                {
                    "tag": "collapsible_panel",
                    "expanded": False,
                    "header": {
                        "title": {
                            "tag": "plain_text",
                            "content": title[:80],
                        }
                    },
                    "elements": [
                        {
                            "tag": "div",
                            "text": {
                                "tag": "lark_md",
                                "content": detail[:1500],
                            },
                        }
                    ],
                }
            )
    for chunk in _split_text(answer):
        elements.append(
            {"tag": "div", "text": {"tag": "lark_md", "content": chunk}}
        )
    if citations:
        elements.append(
            {"tag": "div", "text": {"tag": "lark_md", "content": citations[:1500]}}
        )
    elements.append(
        {
            "tag": "action",
            "actions": [
                _button(
                    "有帮助",
                    "feedback_up",
                    conversation_id,
                    kind="primary",
                    extra={"message_id": message_id},
                ),
                _button(
                    "没帮助",
                    "feedback_down",
                    conversation_id,
                    extra={"message_id": message_id},
                ),
            ],
        }
    )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "特征平台助手"},
        },
        "elements": elements,
    }


def feature_clarification_card(
    *,
    conversation_id: str,
    source_turn_id: str,
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """真实候选选择卡：按钮只携带稳定身份和 Session 签发的 token。"""
    actions: list[dict[str, Any]] = []
    lines = ["请选择一个特征，我会按所选身份继续查证："]
    safe_candidates = [
        candidate
        for candidate in candidates[:5]
        if isinstance(candidate, dict)
        and candidate.get("feature_key")
        and candidate.get("selection_token")
    ]
    for index, candidate in enumerate(safe_candidates, start=1):
        name = (
            candidate.get("display_name")
            or candidate.get("feature_name")
            or candidate.get("feature_key")
        )
        details = [
            candidate.get("feature_name"),
            candidate.get("domain"),
            candidate.get("resource_id"),
            candidate.get("status"),
            candidate.get("owner"),
        ]
        meta = " / ".join(str(item) for item in details if item)
        lines.append(f"{index}. **{name}**" + (f"（{meta}）" if meta else ""))
        label = f"{index}. {name}"[:60]
        actions.append(
            _button(
                label,
                "select_feature",
                conversation_id,
                kind="primary" if index == 1 else "default",
                extra={
                    "source_turn_id": source_turn_id,
                    "feature_key": candidate["feature_key"],
                    "resource_id": candidate.get("resource_id"),
                    "status": candidate.get("status"),
                    "selection_token": candidate["selection_token"],
                },
            )
        )
    return _card(
        "请确认特征",
        "\n".join(lines),
        actions,
        template="blue",
    )


def handoff_card(
    *,
    conversation_id: str,
    ticket_id: str,
    initiator: str,
    summary: str,
    reason: str | None,
    source: str = "网页",
) -> dict[str, Any]:
    """转人工通知：发到工单群，后续群内回复会桥接回网页会话。"""
    title = f"{source}会话转人工"
    lines = [
        f"**{title}**：{summary}",
        f"发起人：{initiator}",
        f"会话：{conversation_id}",
        f"工单：{ticket_id}",
    ]
    if reason:
        lines.append(f"说明：{reason}")
    lines.append("直接在本条消息下回复，内容会同步到网页会话。")
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red",
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}},
        ],
    }
