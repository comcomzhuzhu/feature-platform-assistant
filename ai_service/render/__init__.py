"""渲染层（R5）：确定性文案与固定模板。

不得承担：引入新事实、使用模型自由文案。
"""

from ai_service.render.renderer import (
    AnswerRenderer,
    RenderedAnswer,
    RenderedCitation,
)
from ai_service.render.templates import MAX_CITATIONS

__all__ = [
    "MAX_CITATIONS",
    "AnswerRenderer",
    "RenderedAnswer",
    "RenderedCitation",
]
