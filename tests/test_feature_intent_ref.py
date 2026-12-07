"""特征名抽取不能把普通英文词/协议字段当成确定特征。"""

from ai_service.feature_identity import normalize_feature_ref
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


def test_missing_literals_normalize_to_empty() -> None:
    # 与 knowledge_base ``clean_text`` 对齐：这些字面量表示「没有值」，不能当特征名。
    for value in ("unknown", "NULL", "None", "nan", "无", "未知", "空", "  "):
        assert normalize_feature_ref(value) == "", value
    assert normalize_feature_ref("User.Click_Cnt") == "user_click_cnt"
