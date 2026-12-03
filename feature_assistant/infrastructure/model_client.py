"""生成模型客户端。

- PlaceholderChatModel：未接入模型时的显式占位回答；
- OpenAICompatibleChatModel：OpenAI Chat Completions 兼容接口（可指向内部网关/自建服务）。

真实模型返回必须通过 schemas.AssistantReply；引用只允许来自本次检索结果。
"""

import logging
import re
from collections.abc import Sequence
from typing import Protocol

import httpx

from feature_assistant.schemas import AssistantReply, Citation

logger = logging.getLogger(__name__)

# 引用编号与输入消息编号使用不同前缀：来源 [S1]，合并消息 [M1]。
_SOURCE_MARKER = re.compile(r"\[S(\d+)\]", re.IGNORECASE)


class ChatModel(Protocol):
    async def answer(
        self,
        *,
        question: str,
        history: Sequence[str],
        citations: Sequence[Citation],
        inputs: Sequence[str] | None = None,
    ) -> AssistantReply: ...


class PlaceholderChatModel:
    """未接入真实模型：返回显式占位回答，不编造任何特征口径。"""

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[str],
        citations: Sequence[Citation],
        inputs: Sequence[str] | None = None,
    ) -> AssistantReply:
        return AssistantReply(
            answer=(
                "【占位回答】dewu 特征平台助手尚未接入生成模型与知识检索。"
                "当前返回仅用于验证会话、轮次、运行记录与工单链路。"
                "接入后将基于飞书文档、历史工单、人工答疑记录、代码实现与接口文档，"
                "回答特征口径（定义/单位/来源/版本）、特征查询（能否查/在哪个表/怎么查）"
                "以及接入用法（接入方式/依赖/样例）问题。"
            ),
            citations=[],
            generated_by="placeholder",
        )


class OpenAICompatibleChatModel:
    """OpenAI Chat Completions 兼容客户端（base_url 可指向内部网关）。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[str],
        citations: Sequence[Citation],
        inputs: Sequence[str] | None = None,
    ) -> AssistantReply:
        system = (
            "你是得物特征平台助手，服务算法、运营与产品同学。"
            "只依据用户问题与提供的参考来源回答；无法确认时明确说明无法确认，"
            "不要编造来源、版本或结论。"
        )
        if inputs:
            system += (
                "\n用户本轮问题由多条消息合并，编号如下：\n"
                + "\n".join(inputs)
                + "\n如果回答依据其中某条消息，请在相应结论后用 [M序号] 标注；"
                "不要编造未提供的消息编号。"
            )
        system += (
            "\n参考来源以 [S1]、[S2] 编号；引用来源时请在相应结论后用 [S序号] 标注，"
            "未使用的来源不要标注。"
        )
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for item in history:
            messages.append({"role": "user", "content": item})
        messages.append(
            {
                "role": "user",
                "content": f"{question}\n\n参考来源：\n{self._render_citations(citations)}",
            }
        )

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": messages,
                    "temperature": 0.2,
                },
            )
        if response.status_code != 200:
            raise RuntimeError(
                f"模型调用失败：HTTP {response.status_code} {response.text[:500]}"
            )
        payload = response.json()
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"模型响应格式异常：{payload}") from exc
        if not content or not str(content).strip():
            raise RuntimeError("模型返回空内容")
        text = str(content).strip()
        cited = self._select_cited(text, citations)
        if citations and not cited:
            logger.warning("模型回答未标注任何 [S序号]，不落引用：question=%s", question[:80])
        return AssistantReply(
            answer=text,
            citations=cited,
            generated_by="model",
        )

    @staticmethod
    def _select_cited(content: str, citations: Sequence[Citation]) -> list[Citation]:
        """只保留回答中实际标注 [S序号] 的来源，避免把全部检索结果当成依据。"""
        indexes = sorted({int(match) for match in _SOURCE_MARKER.findall(content)})
        return [
            citations[index - 1]
            for index in indexes
            if 1 <= index <= len(citations)
        ]

    @staticmethod
    def _render_citations(citations: Sequence[Citation]) -> str:
        if not citations:
            return "（无检索结果，请明确说明无法确认）"
        lines = []
        for index, item in enumerate(citations, start=1):
            snippet = item.snippet or ""
            lines.append(
                f"[S{index}] {item.title}（{item.doc_version}）{snippet}"
            )
        return "\n".join(lines)
