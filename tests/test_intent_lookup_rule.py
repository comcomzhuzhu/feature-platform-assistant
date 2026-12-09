"""「X 是哪个特征」判 lookup，不再判 existence（任务卡 C T1 门禁）。"""

from ai_service.contracts.agent import Aspect, TaskIntent
from ai_service.runtime.intent import RuleBasedIntentClassifier


def test_chinese_which_feature_is_lookup_not_existence() -> None:
    classifier = RuleBasedIntentClassifier()
    for question, expected_ref in (
        ("用户近1天点击次数是哪个特征？", "用户近1天点击次数"),
        ("实付金额是哪个特征？", "实付金额"),
    ):
        intent = classifier.classify(question)
        assert intent.task_intent is TaskIntent.FEATURE_CONSULTATION, question
        assert Aspect.LOOKUP in intent.aspects, question
        assert Aspect.EXISTENCE not in intent.aspects, question
        assert not intent.needs_clarification, question
        assert intent.feature_ref == expected_ref, question


def test_english_equivalent_which_feature_is_lookup_not_existence() -> None:
    intent = RuleBasedIntentClassifier().classify(
        "Which feature is the payment amount?"
    )
    assert intent.task_intent is TaskIntent.FEATURE_CONSULTATION
    assert Aspect.LOOKUP in intent.aspects
    assert Aspect.EXISTENCE not in intent.aspects
    assert not intent.needs_clarification


def test_polite_prefix_which_feature_is_lookup_not_existence() -> None:
    intent = RuleBasedIntentClassifier().classify(
        "请问用户近1天点击次数是哪个特征？"
    )
    assert Aspect.LOOKUP in intent.aspects
    assert Aspect.EXISTENCE not in intent.aspects
    assert not intent.needs_clarification


def test_spoken_call_what_keeps_existing_existence_contract() -> None:
    # 既有构造集（test_feature_intent_ref）把“叫什么”锁定为存在性名称查询；
    # 本次修复只改“是哪个特征”，不得顺带改变该类问法。
    intent = RuleBasedIntentClassifier().classify("社区搜索特征叫什么")
    assert Aspect.EXISTENCE in intent.aspects
    assert Aspect.LOOKUP not in intent.aspects


def test_plain_existence_question_is_not_affected() -> None:
    intent = RuleBasedIntentClassifier().classify("user_gender 是否存在？")
    assert Aspect.EXISTENCE in intent.aspects
    assert Aspect.LOOKUP not in intent.aspects
