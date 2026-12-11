"""SOP 场景映射：理解层枚举 → 手册场景与模板查询词。

设计依据：``docs/agent-runtime-selection.md`` §6 / §7。

- 理解层 ``SopScenario`` 与手册 ``scenario`` 命名不同，必须显式映射，不靠相似度；
- ``ONCALL`` / ``OTHER`` 无手册记录，返回 ``None``，由执行层按
  ``EMPTY`` → ``DEGRADED(SOP_NOT_FOUND)`` 处理；
- SOP 仍受 principal ``allowed_source_types`` 约束；Session 默认来源已包含 SOP。
"""

from ai_service.contracts.understanding import SopScenario

SOP_QUERY_BY_SCENARIO: dict[SopScenario, str] = {
    SopScenario.REGISTER_FEATURE: "注册特征SOP",
    SopScenario.CHANGE_DEFINITION: "修改特征定义SOP",
    SopScenario.REQUEST_PERMISSION: "申请特征权限SOP",
    SopScenario.ONCALL: "值班SOP",
    SopScenario.OTHER: "特征流程SOP",
}

# 理解层场景 → datasets/sop/feature_platform_sop.jsonl 的 scenario。
SOP_HANDBOOK_SCENARIO_BY_SOP: dict[SopScenario, str | None] = {
    SopScenario.REGISTER_FEATURE: "REGISTER_EXISTING",
    SopScenario.CHANGE_DEFINITION: "SPEC_CHANGE",
    SopScenario.REQUEST_PERMISSION: "ACCESS_APPLY",
    SopScenario.ONCALL: None,
    SopScenario.OTHER: None,
}

# 执行层按计划里的模板查询词反查场景；值必须与 SOP_QUERY_BY_SCENARIO 一致。
SOP_SCENARIO_BY_QUERY: dict[str, SopScenario] = {
    query: scenario for scenario, query in SOP_QUERY_BY_SCENARIO.items()
}
