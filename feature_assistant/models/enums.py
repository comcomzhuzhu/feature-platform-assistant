"""领域枚举。

数据库统一存字符串值，避免依赖数据库原生枚举类型，便于 SQLite / PostgreSQL 迁移。
状态集合与 DESIGN.md 第 6.3 节保持一致。
"""

from enum import StrEnum


class ChannelType(StrEnum):
    FEISHU_GROUP = "feishu_group"
    FEISHU_P2P = "feishu_p2p"
    WEB = "web"


class ConversationStatus(StrEnum):
    ACTIVE = "ACTIVE"        # 可继续提问 / 可转人工
    RESOLVED = "RESOLVED"    # 本轮问题已解决
    CLOSED = "CLOSED"        # 归档，终态


class ResolutionMode(StrEnum):
    """解决归属：谁确认了这次会话已解决。"""

    USER_CONFIRMED = "USER_CONFIRMED"      # 发起人点击已解决 / 网页确认
    AGENT_CONFIRMED = "AGENT_CONFIRMED"    # 值班同学解决工单
    ASSUMED_TIMEOUT = "ASSUMED_TIMEOUT"    # 超时无响应，系统假定解决


class MessageDirection(StrEnum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class SenderType(StrEnum):
    USER = "USER"
    BOT = "BOT"
    HUMAN = "HUMAN"
    SYSTEM = "SYSTEM"


class MessageContentType(StrEnum):
    TEXT = "TEXT"
    CARD = "CARD"


class MessageStatus(StrEnum):
    RECEIVED = "RECEIVED"    # 入站已收到
    RECALLED = "RECALLED"    # 入站消息已被发送者撤回
    PENDING = "PENDING"      # 出站已落库，待发送
    SENDING = "SENDING"      # 出站已领取，发送中（带租约，超时可重试）
    SENT = "SENT"            # 出站已发送
    FAILED = "FAILED"        # 出站发送失败
    CANCELLED = "CANCELLED"  # 轮次已作废，出站消息不再发送


class TurnStatus(StrEnum):
    COLLECTING = "COLLECTING"  # 群聊静默合并窗口内
    QUEUED = "QUEUED"          # 已提交，等待执行
    RUNNING = "RUNNING"        # 正在生成
    COMPLETED = "COMPLETED"    # 回答已落库
    FAILED = "FAILED"          # 重试耗尽
    SUPERSEDED = "SUPERSEDED"  # 被同一会话的新提问取代（web latest-wins）
    CANCELLED = "CANCELLED"    # 主动取消 / 无有效内容


class RunStatus(StrEnum):
    QUEUED = "QUEUED"          # 等待领取 / 等待退避
    RUNNING = "RUNNING"        # 已领取，持有租约
    SUCCEEDED = "SUCCEEDED"    # 成功
    FAILED = "FAILED"          # 本次尝试失败
    CANCELLED = "CANCELLED"    # 轮次作废 / 取消
    EXPIRED = "EXPIRED"        # 租约过期（worker 崩溃）


class FailureCode(StrEnum):
    """``Run.diagnostics.error_code`` 的稳定取值；只增不改既有语义。"""

    LEASE_EXPIRED = "LEASE_EXPIRED"
    LEASE_EXPIRED_RETRYING = "LEASE_EXPIRED_RETRYING"
    RUN_CANCELLED = "RUN_CANCELLED"


class TicketStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_USER = "WAITING_USER"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class TicketBindStatus(StrEnum):
    """工单群绑定状态：PENDING 只有 chat_id，BOUND 才有 owner 与会话。"""

    PENDING = "PENDING"
    BOUND = "BOUND"


class TicketBindSource(StrEnum):
    """工单群绑定来源，用于排查三路信号（回调 / 群事件 / 首条消息）。"""

    CALLBACK = "CALLBACK"
    GROUP_EVENT = "GROUP_EVENT"
    FIRST_MESSAGE = "FIRST_MESSAGE"
    WEB_CREATE = "WEB_CREATE"


class TicketPriority(StrEnum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    URGENT = "URGENT"


class TicketCategory(StrEnum):
    FEATURE_DEFINITION = "FEATURE_DEFINITION"  # 特征口径：定义、单位、来源、版本
    FEATURE_LOOKUP = "FEATURE_LOOKUP"          # 特征查询：能不能查、在哪个表、怎么查
    USAGE = "USAGE"                            # 怎么用：接入方式、依赖、样例
    DEV_REQUEST = "DEV_REQUEST"                # 新特征开发
    ONBOARDING = "ONBOARDING"                  # 特征接入
    ACCESS_REQUEST = "ACCESS_REQUEST"          # 权限申请
    DATA_ISSUE = "DATA_ISSUE"                  # 故障 / 数据质量
    OTHER = "OTHER"


class KnowledgeSourceType(StrEnum):
    """引用来源类型；知识源登记表在接入真实检索时再迁移新增。"""

    FEISHU_DOC = "FEISHU_DOC"
    TICKET = "TICKET"
    CODE = "CODE"
    SQL = "SQL"
    MANUAL = "MANUAL"
    # 流程/权限类知识（SOP）；字符串列无需数据库迁移。
    SOP = "SOP"
    # 权威特征平台只读接口；字符串列无需数据库迁移。
    PLATFORM_API = "PLATFORM_API"
