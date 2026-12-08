"""特征名抽取不能把普通英文词/协议字段当成确定特征。"""

from ai_service.feature_identity import normalize_feature_ref
from ai_service.contracts.agent import Aspect
from ai_service.runtime.intent import RuleBasedIntentClassifier


def test_plain_english_words_are_not_feature_refs() -> None:
    classifier = RuleBasedIntentClassifier()
    for question in ("feature 是什么", "Hello，这个怎么接入", "SQL 怎么写", "source_type 是什么"):
        intent = classifier.classify(question)
        assert intent.feature_ref is None, question


def test_field_style_feature_ref_is_extracted() -> None:
    intent = RuleBasedIntentClassifier().classify("user_click_cnt_1d 的单位是什么？")
    assert intent.feature_ref == "user_click_cnt_1d"

    dotted = RuleBasedIntentClassifier().classify("feat.click_1d 的口径")
    assert dotted.feature_ref == "feat.click_1d"


def test_existence_questions_are_marked_and_name_is_extracted() -> None:
    classifier = RuleBasedIntentClassifier()
    for question in (
        "user_gender 是否存在？",
        "有没有 user_click_cnt_1d 这个特征",
        "是否有user_gender这个字段？",
    ):
        intent = classifier.classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert intent.normalized_feature_ref, question
        assert not intent.needs_clarification, question


def test_short_have_question_and_all_existence_forms_are_recognized() -> None:
    classifier = RuleBasedIntentClassifier()
    for question in (
        "平台有 user_gender 吗？",
        "请问有 user_click_cnt_1d 吗",
        "user_gender 是否都存在？",
        "这几个字段是否都有？",
    ):
        intent = classifier.classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question


def test_multiple_explicit_names_require_clarification_before_catalog() -> None:
    intent = RuleBasedIntentClassifier().classify(
        "user_gender 和 user_age 是否都存在？"
    )
    assert Aspect.EXISTENCE in intent.aspects
    assert intent.needs_clarification
    assert "一次请只查询一个特征" in (intent.clarification_question or "")
    assert intent.feature_ref is None


def test_short_have_and_pronoun_cannot_become_catalog_names() -> None:
    classifier = RuleBasedIntentClassifier()
    short = classifier.classify("user_gender 有吗？")
    assert Aspect.EXISTENCE in short.aspects
    assert short.normalized_feature_ref == "user_gender"

    for question in ("它是否存在？", "这个有吗？", "刚才那个特征存在吗？"):
        intent = classifier.classify(question)
        assert intent.needs_clarification, question
        assert not intent.feature_ref, question


def test_mixed_chinese_english_multiple_names_are_not_partially_queried() -> None:
    intent = RuleBasedIntentClassifier().classify(
        "平台有 user_gender 和用户年龄吗？"
    )
    assert intent.needs_clarification
    assert intent.feature_ref is None


def test_chinese_name_becomes_catalog_query_but_pronoun_clarifies() -> None:
    # 中文/口语名称允许进入权威目录；代词与泛称仍然澄清。
    existence = RuleBasedIntentClassifier().classify("用户性别是否存在？")
    assert Aspect.EXISTENCE in existence.aspects
    assert not existence.needs_clarification
    assert existence.feature_ref == "用户性别"

    for question in (
        "其是否存在？",
        "该指标是否存在？",
        "user_gender 跟用户年龄是否存在？",
        "user_gender 同用户年龄是否存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert intent.needs_clarification, question
        assert intent.feature_ref is None, question

    for question in ("user_gender 是否已存在？", "user_gender 存不存在？"):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question


def test_spoken_name_lookup_routes_to_catalog() -> None:
    for question, expected in (
        ("社区搜索特征叫什么", "社区搜索"),
        ("有没有搜索结果页点击特征", "搜索结果页点击"),
        ("用户性别叫什么名字", "用户性别"),
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == expected, question


def test_quoted_chinese_name_and_already_exist_english_forms() -> None:
    intent = RuleBasedIntentClassifier().classify(
        'user_gender 和“用户年龄”是否都存在？'
    )
    assert intent.needs_clarification and intent.feature_ref is None

    for question in (
        "user_gender 是否已经存在？",
        "Does user_gender exist?",
        "Does the platform have user_gender?",
        "Can user_gender be found?",
        "user_gender 是否已收录？",
        "user_gender 在平台中是否存在？",
        "平台里的 user_gender 存在吗？",
        "请问平台中的 user_gender 这个字段是否已经存在？",
    ):
        routed = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in routed.aspects, question
        assert not routed.needs_clarification, question


def test_punctuation_and_english_connected_second_names_require_clarification() -> None:
    for question in (
        "user_gender，“用户年龄”是否存在？",
        "Does user_gender and 用户年龄 exist?",
        "请问 user_gender 另外用户年龄是否存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert intent.needs_clarification, question
        assert intent.feature_ref is None, question


def test_r7_catalog_find_forms_and_non_existence_attributes() -> None:
    for question in (
        "user_content_click_list 可以在目录中找到吗？",
        "目前平台有 user_content_click_list 吗？",
        "Does the platform currently have user_gender?",
        "Can user_gender be found in the catalog?",
        "user_gender 是\u200b否存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref, question

    for question in ("user_gender 是否有单位？", "有没有示例？", "是否有上游表？"):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE not in intent.aspects, question


def test_r8_attribute_questions_and_find_forms_are_not_overbroad() -> None:
    for question in (
        "有没有 user_gender 的单位？",
        "是否有 user_gender 的上游表？",
        "有没有 user_gender 的示例？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE not in intent.aspects, question
        assert intent.feature_ref == "user_gender", question

    for question in (
        "user_gender 可以查到吗？",
        "user_gender 是否可查？",
        "平台还有 user_gender 吗？",
        "可以在目录中找到 user_gender 吗？",
        "Currently, does user_gender exist?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question


def test_r9_attribute_precedes_existence_and_multi_name_stays_closed() -> None:
    for question in (
        "是否存在 user_gender 的上游表？",
        "是否存在 user_gender 和 user_age 的上游表？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE not in intent.aspects, question
        assert Aspect.SOURCE in intent.aspects, question

    unit = RuleBasedIntentClassifier().classify("user_gender 的单位有吗？")
    assert Aspect.EXISTENCE not in unit.aspects
    assert Aspect.UNIT in unit.aspects
    assert unit.feature_ref == "user_gender"

    plain = RuleBasedIntentClassifier().classify("user_gender 是否存在？")
    assert Aspect.EXISTENCE in plain.aspects and not plain.needs_clarification


def test_r10_short_existence_and_trailing_attribute_forms() -> None:
    for question in (
        "user_gender 有没有？",
        "user_gender 存在不存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question

    multiple = RuleBasedIntentClassifier().classify("user_gender 和 user_age 有没有？")
    assert multiple.needs_clarification and multiple.feature_ref is None

    for question in (
        "user_gender 的上游表是否存在？",
        "Does user_gender have an upstream table?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE not in intent.aspects, question


def test_r11_mixed_aspects_clarify_and_document_question_is_not_existence() -> None:
    mixed = RuleBasedIntentClassifier().classify("user_gender 是否存在以及上游表？")
    assert mixed.needs_clarification
    assert "拆分存在性" in (mixed.clarification_question or "")
    assert mixed.feature_ref is None

    document = RuleBasedIntentClassifier().classify("有没有 user_gender 的接入文档？")
    assert not document.needs_clarification
    assert Aspect.EXISTENCE not in document.aspects
    assert Aspect.USAGE in document.aspects


def test_r12_more_find_register_and_english_present_forms_are_recognized() -> None:
    for question in (
        "能找到 user_gender 吗？",
        "查得到 user_gender 吗？",
        "user_gender 找到了吗？",
        "user_gender 是否已登记？",
        "user_gender 有无？",
        "Is there user_gender?",
        "Is user_gender present?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question

    multiple = RuleBasedIntentClassifier().classify(
        "能找到 user_gender 和 user_age 吗？"
    )
    assert multiple.needs_clarification and multiple.feature_ref is None


def test_r12_document_mixed_aspect_is_not_short_circuited() -> None:
    question = "有没有 user_gender 的接入文档以及 user_age 是否存在？"
    intent = RuleBasedIntentClassifier().classify(question)
    assert intent.needs_clarification
    assert "拆分存在性" in (intent.clarification_question or "")

    for single_question in (
        "有没有 user_gender 的接入文档？",
        "能找到 user_gender 的接入文档吗？",
        "查得到 user_gender 的接入说明吗？",
    ):
        single = RuleBasedIntentClassifier().classify(single_question)
        assert not single.needs_clarification, single_question
        assert Aspect.EXISTENCE not in single.aspects, single_question
        assert Aspect.USAGE in single.aspects, single_question


def test_r13_more_existence_forms_are_recognized() -> None:
    for question in (
        "Is user_gender in the catalog?",
        "user_gender 存在么？",
        "Did you find user_gender?",
        "user_gender 找到了没有？",
        "user_gender 是否在目录中？",
        "user_gender 在目录中吗？",
        "能否找到 user_gender？",
        "Have you found user_gender?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question


def test_r13_comma_and_or_mixed_aspects_clarify_without_route_ref() -> None:
    for question in (
        "有没有 user_gender 的接入文档，user_age 是否存在？",
        "有没有 user_gender 的接入文档或 user_age 是否存在？",
        "user_gender 的上游表是什么，user_age 是否存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert intent.needs_clarification, question
        assert "拆分存在性" in (intent.clarification_question or ""), question
        assert intent.feature_ref is None, question

    single = RuleBasedIntentClassifier().classify(
        "user_gender 和 user_age 的上游表？"
    )
    assert not single.needs_clarification
    assert Aspect.SOURCE in single.aspects


def test_r14_find_location_forms_and_legitimate_single_names() -> None:
    for question in (
        "user_gender 找到没有？",
        "user_gender 查到没有？",
        "user_gender 找着了吗？",
        "user_gender 找到没？",
        "user_gender 在不在目录里？",
        "Did you locate user_gender?",
        "Can you find user_gender?",
        "是否在目录中找到 user_gender？",
        "user_gender 可否找到？",
        "请问 user_gender 这个字段现在还有吗？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question

    unknown_second = RuleBasedIntentClassifier().classify(
        "能找到 user_gender 和用户年龄吗？"
    )
    assert unknown_second.needs_clarification
    assert unknown_second.feature_ref is None


def test_r14_he_ji_mixed_document_clarifies_but_attribute_scope_stays_single() -> None:
    for connector in ("和", "及", "与"):
        intent = RuleBasedIntentClassifier().classify(
            f"有没有 user_gender 的接入文档{connector}user_age 是否存在？"
        )
        assert intent.needs_clarification, connector
        assert intent.feature_ref is None, connector

    for question in (
        "是否存在 user_gender 和 user_age 的上游表？",
        "user_gender 和 user_age 的上游表？",
    ):
        single = RuleBasedIntentClassifier().classify(question)
        assert not single.needs_clarification, question
        assert Aspect.SOURCE in single.aspects


def test_r15_catalog_completion_and_still_present_forms() -> None:
    for question in (
        "Isn't user_gender in the catalog?",
        "user_gender is missing from the catalog?",
        "user_gender 未列入特征目录吗？",
        "user_gender 还在吗？",
        "我想确认 user_gender 是否存在？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question


def test_r16_catalog_inclusion_and_already_present_forms() -> None:
    for question in (
        "user_gender 收录于目录吗？",
        "user_gender 已收录到特征目录吗？",
        "user_gender 已在目录中吗？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question


def test_r17_added_to_catalog_forms_are_recognized() -> None:
    for question in (
        "user_gender 收录进目录吗？",
        "user_gender 加入特征目录了吗？",
        "user_gender 被收录到目录了吗？",
        "Has user_gender been added to the catalog?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question


def test_r19_add_and_contains_forms_are_recognized_without_overbroad_contains() -> None:
    for question in (
        "user_gender 被添加进特征目录吗？",
        "目录中已经添加了 user_gender 吗？",
        "特征目录包含 user_gender 吗？",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert Aspect.EXISTENCE in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == "user_gender", question

    definition = RuleBasedIntentClassifier().classify(
        "user_gender 的口径包含哪些内容？"
    )
    assert Aspect.EXISTENCE not in definition.aspects
    assert Aspect.DEFINITION in definition.aspects


def test_r15_which_exists_choice_clarifies_before_catalog() -> None:
    for question in (
        "user_gender 和 user_age 哪个存在？",
        "which of user_gender and user_age exists?",
    ):
        intent = RuleBasedIntentClassifier().classify(question)
        assert intent.needs_clarification, question
        assert intent.feature_ref is None, question


def test_non_existence_definition_with_have_is_not_misrouted() -> None:
    intent = RuleBasedIntentClassifier().classify("user_gender 的定义和口径是什么？")
    assert Aspect.EXISTENCE not in intent.aspects


def test_existence_question_without_name_requires_clarification() -> None:
    intent = RuleBasedIntentClassifier().classify("有没有这个特征？")
    assert Aspect.EXISTENCE in intent.aspects
    assert intent.needs_clarification
    assert "字段名" in (intent.clarification_question or "")


def test_missing_literals_normalize_to_empty() -> None:
    # 与 knowledge_base ``clean_text`` 对齐：这些字面量表示「没有值」，不能当特征名。
    for value in ("unknown", "NULL", "None", "nan", "无", "未知", "空", "  "):
        assert normalize_feature_ref(value) == "", value
    assert normalize_feature_ref("User.Click_Cnt") == "user_click_cnt"
