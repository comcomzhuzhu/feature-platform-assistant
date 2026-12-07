"""Phase 枚举与合法转移表。

终止分支（CLARIFY/HANDOFF/DEGRADED/DECLINE）不作为 Phase，统一由
DECIDE / VERIFY 产出 AgentOutcome 后进入 FINALIZE，再进入 DONE。
"""

from __future__ import annotations

from enum import StrEnum


class Phase(StrEnum):
    RECEIVED = "RECEIVED"
    UNDERSTAND = "UNDERSTAND"
    ROUTE = "ROUTE"
    GATHER = "GATHER"
    DECIDE = "DECIDE"
    VERIFY = "VERIFY"
    REPAIR = "REPAIR"
    FINALIZE = "FINALIZE"
    DONE = "DONE"


# 任意非 DONE Phase 可进入 FINALIZE，用于可安全构造 DEGRADED/DECLINE 的受控错误分支。
ALLOWED_TRANSITIONS: dict[Phase, frozenset[Phase]] = {
    Phase.RECEIVED: frozenset({Phase.UNDERSTAND}),
    Phase.UNDERSTAND: frozenset({Phase.ROUTE}),
    Phase.ROUTE: frozenset({Phase.GATHER, Phase.FINALIZE}),
    Phase.GATHER: frozenset({Phase.GATHER, Phase.DECIDE}),
    Phase.DECIDE: frozenset({Phase.VERIFY}),
    Phase.VERIFY: frozenset({Phase.REPAIR, Phase.FINALIZE}),
    Phase.REPAIR: frozenset({Phase.VERIFY}),
    Phase.FINALIZE: frozenset({Phase.DONE}),
    Phase.DONE: frozenset(),
}


class InvalidPhaseTransition(RuntimeError):
    """违反冻结的 Phase 转移表。"""


def assert_transition(current: Phase, target: Phase) -> None:
    # 契约允许任意非 DONE Phase 进入 FINALIZE，用于安全构造 DEGRADED / DECLINE。
    if target is Phase.FINALIZE and current is not Phase.DONE:
        return
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidPhaseTransition(f"非法 Phase 转移：{current} -> {target}")


def validate_phase_graph() -> None:
    """启动/测试时校验：无非法边、所有 Phase 从 RECEIVED 可达且可到 DONE。"""
    phases = set(Phase)
    for current, targets in ALLOWED_TRANSITIONS.items():
        unknown = targets - phases
        if unknown:
            raise InvalidPhaseTransition(f"{current} 指向未知 Phase：{unknown}")
        if current is Phase.DONE and targets:
            raise InvalidPhaseTransition("DONE 不允许任何出边")

    reachable = {Phase.RECEIVED}
    frontier = [Phase.RECEIVED]
    while frontier:
        current = frontier.pop()
        for target in ALLOWED_TRANSITIONS[current]:
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    if reachable != phases:
        raise InvalidPhaseTransition(f"存在不可达 Phase：{phases - reachable}")

    for phase in phases:
        if phase is Phase.DONE:
            continue
        if not _can_reach(phase, Phase.DONE, set()):
            raise InvalidPhaseTransition(f"{phase} 没有到达 DONE 的路径")

    # 有限回路：GATHER 自环最多一次、REPAIR 最多一次由 Driver 计数保证。
    if Phase.GATHER not in ALLOWED_TRANSITIONS[Phase.GATHER]:
        raise InvalidPhaseTransition("GATHER 自环缺失")
    if Phase.VERIFY not in ALLOWED_TRANSITIONS[Phase.REPAIR]:
        raise InvalidPhaseTransition("REPAIR -> VERIFY 缺失")


def _can_reach(start: Phase, target: Phase, seen: set[Phase]) -> bool:
    if start is target:
        return True
    if start in seen:
        return False
    seen.add(start)
    return any(_can_reach(item, target, seen) for item in ALLOWED_TRANSITIONS[start])
