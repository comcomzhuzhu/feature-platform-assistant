"""T4② 配置级 handoff：文案与 driver 四处 decide 传参。"""

import inspect
from types import SimpleNamespace

from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.policy import HANDOFF_UNAVAILABLE


def test_handoff_text_matches_catalog_only_trigger() -> None:
    assert "目录不可用" in HANDOFF_UNAVAILABLE
    assert "知识库" not in HANDOFF_UNAVAILABLE


def test_driver_passes_catalog_available_at_all_four_decide_sites() -> None:
    source = inspect.getsource(AgentDriver)
    assert source.count("catalog_available=self._catalog_available()") == 4


def test_catalog_available_is_config_level() -> None:
    driver = AgentDriver.__new__(AgentDriver)
    driver._settings = SimpleNamespace(
        agent_query_feature_enabled=True, catalog_base_url="http://catalog"
    )
    assert driver._catalog_available() is True

    driver._settings = SimpleNamespace(
        agent_query_feature_enabled=False, catalog_base_url="http://catalog"
    )
    assert driver._catalog_available() is False

    driver._settings = SimpleNamespace(
        agent_query_feature_enabled=True, catalog_base_url=""
    )
    assert driver._catalog_available() is False

    driver._settings = SimpleNamespace(
        agent_query_feature_enabled=False, catalog_base_url=None
    )
    tool = SimpleNamespace(spec=SimpleNamespace(enabled=True))
    driver._tools = SimpleNamespace(
        get=lambda name: tool if name == "query_feature" else None
    )
    assert driver._catalog_available() is True
