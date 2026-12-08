"""SOP 固定模板渲染与「未查询到相似特征」提醒。"""

from ai_service.contracts.claims import render_not_found_reminder
from ai_service.runtime.sop import SopRecord, render_sop


def _record(**overrides) -> SopRecord:
    record = {
        "scenario": "REGISTER_EXISTING",
        "title": "已有特征如何注册",
        "content": "注册不改变特征口径，口径变更走 SPEC_CHANGE。",
        "owner_role": "特征负责人 + 特征平台值班同学",
        "entry_url": "https://example.invalid/register",
        "required_fields": ["特征名/特征ID", "特征含义（口径定义）", "单位"],
        "steps": ["在注册入口创建注册单", "附口径文档链接与生产 SQL"],
        "prerequisites": ["权威接口已确认特征存在"],
        "status": "CONFIRMED",
        "source_id": "sop:register_existing",
        "source_version": "sop-20261205",
    }
    record.update(overrides)
    return SopRecord.model_validate(record)


def test_confirmed_record_renders_fixed_sections() -> None:
    rendered = render_sop(_record())

    assert rendered.is_draft is False
    assert rendered.missing_fields == []
    assert rendered.text.startswith("【REGISTER_EXISTING】已有特征如何注册")
    assert "责任角色：特征负责人 + 特征平台值班同学" in rendered.text
    assert "入口链接：https://example.invalid/register" in rendered.text
    assert "前置条件：" in rendered.text
    assert "- 权威接口已确认特征存在" in rendered.text
    assert "必填项：" in rendered.text
    assert "- 单位" in rendered.text
    assert "步骤：" in rendered.text
    assert "1. 在注册入口创建注册单" in rendered.text
    assert "2. 附口径文档链接与生产 SQL" in rendered.text


def test_draft_record_is_marked_and_not_presented_as_final() -> None:
    rendered = render_sop(_record(status="DRAFT"))

    assert rendered.is_draft is True
    assert "草稿" in rendered.text
    assert "请以正式文档为准" in rendered.text


def test_missing_fields_are_reported_instead_of_invented() -> None:
    rendered = render_sop(
        _record(owner_role="", entry_url=None, required_fields=[], steps=[])
    )

    assert set(rendered.missing_fields) == {
        "owner_role",
        "entry_url",
        "required_fields",
        "steps",
    }
    assert "责任角色：待确认" in rendered.text
    assert "入口链接：待确认" in rendered.text
    assert "必填项：待确认" in rendered.text
    assert "步骤：待确认" in rendered.text


def test_not_found_reminder_does_not_guide_development() -> None:
    text = render_not_found_reminder([])

    assert text == "特征平台未查询到相似特征。"
    for forbidden in ("提需求", "开发", "注册", "步骤", "找谁"):
        assert forbidden not in text


def test_not_found_reminder_lists_similar_candidates() -> None:
    text = render_not_found_reminder(
        [
            {
                "feature_id": "F_USER_CONTENT_CLICK_CNT_1D",
                "feature_name": "user_content_click_cnt_1d",
                "display_name": "用户内容点击次数（近1天）",
                "status": "ACTIVE",
            }
        ]
    )

    assert "特征平台未查询到相似特征。" in text
    assert "名称相近的已有特征" in text
    assert "user_content_click_cnt_1d（用户内容点击次数（近1天））" in text
    assert "状态：ACTIVE" in text
