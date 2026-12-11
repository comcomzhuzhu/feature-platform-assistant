"""模型输出 JSON 提取：容忍围栏与前后说明，拒绝截断。"""

import pytest

from ai_service.utils import load_first_json_object


def test_plain_object_is_parsed() -> None:
    assert load_first_json_object('{"claims": []}') == {"claims": []}


def test_code_fence_and_surrounding_prose_are_tolerated() -> None:
    text = '好的，结果如下：\n```json\n{"claims": [{"text": "a"}]}\n```\n以上。'
    assert load_first_json_object(text) == {"claims": [{"text": "a"}]}


def test_prose_brace_before_object_is_skipped() -> None:
    text = '输出格式为 {"claims": [...]}，本次结果：{"claims": [{"text": "b"}]}'
    assert load_first_json_object(text) == {"claims": [{"text": "b"}]}


def test_braces_inside_strings_and_escapes_do_not_break_matching() -> None:
    text = '说明 {"text": "含 } 与 \\" 引号", "n": 1} 结束'
    assert load_first_json_object(text) == {"text": '含 } 与 " 引号', "n": 1}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        '{"claims": [{"text": "a"}]',
        '{"claims": [{"text": "a", "evidence_ids": ["ev_',
    ],
)
def test_truncated_or_missing_object_returns_none(text: str) -> None:
    assert load_first_json_object(text) is None


def test_nested_objects_are_matched_as_one() -> None:
    text = '{"a": {"b": {"c": 1}}, "d": 2}'
    assert load_first_json_object(text) == {"a": {"b": {"c": 1}}, "d": 2}
